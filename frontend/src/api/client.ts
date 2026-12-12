import {
  ApiError,
  type BackendConfig,
  type Batch,
  type BatchEvent,
  type BatchSummary,
  type Book,
  type Capture,
  type CapturePatch,
  type BookKind,
  type ExtractorKind,
  type Health,
  type KindleInput,
  type NewBook,
  type PushResult,
  type RepoHealth,
  type SelectableNote,
  type Settings,
  type SummarizableBook,
  type SummaryDraft,
  type SummaryPushOptions,
  type SummaryPushResult,
  type SummaryStatus,
  type UploadResult
} from './types'

// Every SSE `event:` name the backend emits; EventSource only delivers named events
// to listeners registered for that exact name.
const EVENT_TYPES: BatchEvent['type'][] = [
  'capture.status_changed',
  'capture.extracted',
  'batch.push_progress'
]

export type SubscriptionState = 'live' | 'reconnecting' | 'closed'

export type ApiClient = ReturnType<typeof createClient>

export function createClient(cfg: BackendConfig) {
  const { baseUrl, token } = cfg

  function readDetails(raw: unknown): Record<string, string | null> | null {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
    const details: Record<string, string | null> = {}
    for (const [key, value] of Object.entries(raw)) {
      if (typeof value === 'string' || value === null) details[key] = value
    }
    return Object.keys(details).length > 0 ? details : null
  }

  async function parseError(res: Response): Promise<ApiError> {
    let code = 'http_error'
    let message = res.statusText || `HTTP ${res.status}`
    let fields: string[] = []
    let details: Record<string, string | null> | null = null
    try {
      const body = await res.json()
      if (typeof body?.error?.code === 'string') code = body.error.code
      if (typeof body?.error?.message === 'string') message = body.error.message
      const f = body?.error?.fields
      if (Array.isArray(f)) fields = f.filter((x): x is string => typeof x === 'string')
      details = readDetails(body?.error?.details)
    } catch {
      // Not the standard error body (proxy page, empty reply): keep the fallback.
    }
    // The backend redacts its own messages; this is a second line of defence.
    return new ApiError(res.status, code, message.split(token).join('[redacted]'), fields, details)
  }

  async function request<T>(
    method: string,
    path: string,
    opts: { json?: unknown; form?: FormData } = {}
  ): Promise<T> {
    const headers = new Headers({ 'X-Session-Token': token })
    let body: BodyInit | undefined
    if (opts.form) {
      body = opts.form // no Content-Type: fetch must add the multipart boundary
    } else if (opts.json !== undefined) {
      headers.set('Content-Type', 'application/json')
      body = JSON.stringify(opts.json)
    }

    let res: Response
    try {
      res = await fetch(`${baseUrl}${path}`, { method, headers, body })
    } catch {
      // The underlying message can echo the request URL; keep ours fixed.
      throw new ApiError(0, 'network_error', 'could not reach the Note Taker backend')
    }
    if (!res.ok) throw await parseError(res)
    if (res.status === 204) return undefined as T
    return (await res.json()) as T
  }

  // <img> and EventSource cannot send headers, so these two (and only these two)
  // put the token in the query string, which the backend accepts only on those routes.
  const withToken = (path: string) => `${baseUrl}${path}?token=${encodeURIComponent(token)}`
  const enc = encodeURIComponent

  return {
    // Readiness only (no git/extractor I/O); getHealth is the slow diagnostic view.
    ping: () => request<{ ok: boolean }>('GET', '/ping'),
    getHealth: () => request<Health>('GET', '/health'),
    getSettings: () => request<Settings>('GET', '/settings'),
    putSettings: (s: Settings) => request<Settings>('PUT', '/settings', { json: s }),
    connectRepo: () => request<RepoHealth>('POST', '/repo/connect'),

    listBooks: () => request<Book[]>('GET', '/books'),
    createBook: (b: NewBook) => request<Book>('POST', '/books', { json: b }),

    listBatches: () => request<BatchSummary[]>('GET', '/batches'),
    createBatch: (defaultBookSlug: string | null = null) =>
      request<Batch>('POST', '/batches', { json: { default_book_slug: defaultBookSlug } }),
    getBatch: (batchId: string) => request<Batch>('GET', `/batches/${enc(batchId)}`),
    patchBatch: (batchId: string, body: { default_book_slug: string | null }) =>
      request<Batch>('PATCH', `/batches/${enc(batchId)}`, { json: body }),
    // onlyIfEmpty: the backend ignores the call unless the batch is open with no captures,
    // so a caller cleaning up after the user backs out can't delete real work.
    deleteBatch: (batchId: string, opts: { onlyIfEmpty?: boolean } = {}) =>
      request<void>('DELETE', `/batches/${enc(batchId)}${opts.onlyIfEmpty ? '?only_if_empty=true' : ''}`),

    // `kind` is sent only for a Kindle notebook retry after the server asked which
    // fiction / non-fiction book to create. Photos omit it.
    uploadPhotos: (batchId: string, files: File[], kind?: BookKind) => {
      const form = new FormData()
      for (const f of files) form.append('files', f, f.name)
      if (kind) form.append('kind', kind)
      return request<UploadResult>('POST', `/batches/${enc(batchId)}/captures`, { form })
    },
    addKindle: (batchId: string, body: KindleInput) =>
      request<Capture>('POST', `/batches/${enc(batchId)}/captures`, { json: body }),

    patchCapture: (captureId: string, body: CapturePatch) =>
      request<Capture>('PATCH', `/captures/${enc(captureId)}`, { json: body }),
    retryCapture: (captureId: string, extractor?: ExtractorKind) =>
      request<Capture>('POST', `/captures/${enc(captureId)}/retry`, {
        json: extractor ? { extractor } : {}
      }),
    deleteCapture: (captureId: string) => request<void>('DELETE', `/captures/${enc(captureId)}`),

    imageUrl: (captureId: string) => withToken(`/captures/${enc(captureId)}/image`),

    // `onState` lets callers tell "the stream is down" from "nothing is happening": the
    // browser retries on its own after a drop ('reconnecting') and only gives up for good
    // ('closed', e.g. the server answered with a non-event-stream status).
    subscribe: (
      batchId: string,
      onEvent: (e: BatchEvent) => void,
      onState?: (s: SubscriptionState) => void
    ): (() => void) => {
      const es = new EventSource(withToken(`/batches/${enc(batchId)}/events`))
      es.onopen = () => onState?.('live')
      es.onerror = () => onState?.(es.readyState === EventSource.CLOSED ? 'closed' : 'reconnecting')
      for (const type of EVENT_TYPES) {
        es.addEventListener(type, (e) => {
          let data: unknown
          try {
            data = JSON.parse((e as MessageEvent).data)
          } catch {
            // One bad frame must not kill the listener or flip the connection state; the
            // next event (or a refetch) repairs the view. Never log the payload: it may
            // hold highlight text.
            console.warn(`dropped malformed ${type} event`)
            return
          }
          onEvent({ type, data } as BatchEvent)
        })
      }
      return () => es.close()
    },

    push: (batchId: string) => request<PushResult>('POST', `/batches/${enc(batchId)}/push`),

    getSummaryStatus: () => request<SummaryStatus>('GET', '/summaries/status'),
    listSummarizableBooks: () => request<SummarizableBook[]>('GET', '/summaries/books'),
    listSummaryNotes: (slug: string) =>
      request<SelectableNote[]>('GET', `/summaries/books/${enc(slug)}/notes`),
    getSummaryDraft: (slug: string) =>
      request<SummaryDraft>('GET', `/summaries/books/${enc(slug)}/draft`),
    generateSummary: (slug: string, noteIds: string[]) =>
      request<SummaryDraft>('POST', `/summaries/books/${enc(slug)}/generate`, {
        json: { note_ids: noteIds }
      }),
    updateSummaryDraft: (slug: string, body: string) =>
      request<SummaryDraft>('PUT', `/summaries/books/${enc(slug)}/draft`, { json: { body } }),
    regenerateSummary: (slug: string) =>
      request<SummaryDraft>('POST', `/summaries/books/${enc(slug)}/regenerate`),
    pushSummary: (slug: string, opts: SummaryPushOptions = {}) =>
      request<SummaryPushResult>('POST', `/summaries/books/${enc(slug)}/push`, {
        json: { replace: !!opts.replace, push_sources: !!opts.push_sources }
      })
  }
}
