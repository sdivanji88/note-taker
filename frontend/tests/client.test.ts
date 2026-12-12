import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createClient } from '../src/api/client'
import { ApiError } from '../src/api/types'

const cfg = { baseUrl: 'http://127.0.0.1:9999', token: 'sekrit-token' }

function reply(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' }
  })
}

let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => vi.unstubAllGlobals())

describe('createClient', () => {
  it('sends token header', async () => {
    fetchMock.mockResolvedValue(reply(200, []))
    await createClient(cfg).listBooks()
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('http://127.0.0.1:9999/books')
    expect(new Headers(init.headers).get('X-Session-Token')).toBe('sekrit-token')
    expect(url).not.toContain('token')
  })

  it('throws ApiError with backend code on 409', async () => {
    fetchMock.mockResolvedValue(
      reply(409, { error: { code: 'dirty_repo', message: 'repo has local changes' } })
    )
    const err = await createClient(cfg).push('b1').catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({ status: 409, code: 'dirty_repo', message: 'repo has local changes' })
  })

  it('ping probes the cheap readiness route with the token', async () => {
    fetchMock.mockResolvedValue(reply(200, { ok: true }))
    expect(await createClient(cfg).ping()).toEqual({ ok: true })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('http://127.0.0.1:9999/ping')
    expect(new Headers(init.headers).get('X-Session-Token')).toBe('sekrit-token')
  })

  it('imageUrl includes token query', () => {
    const url = new URL(createClient(cfg).imageUrl('c1'))
    expect(url.pathname).toBe('/captures/c1/image')
    expect(url.searchParams.get('token')).toBe('sekrit-token')
  })

  it('exposes notebook_kind_required details on ApiError', async () => {
    fetchMock.mockResolvedValue(
      reply(422, {
        error: {
          code: 'notebook_kind_required',
          message: "choose fiction or non-fiction to import 'Tidal Charts'",
          details: { title: 'Tidal Charts', author: 'Lee Brook' }
        }
      })
    )
    const err = await createClient(cfg).uploadPhotos('b1', [new File(['%PDF'], 'n.pdf', { type: 'application/pdf' })]).catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err.details).toEqual({ title: 'Tidal Charts', author: 'Lee Brook' })
  })

  it('uploadPhotos posts multipart with files and an optional kind field', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(reply(200, { created: [], rejected: [] })))
    const a = new File(['a'], 'a.jpg', { type: 'image/jpeg' })
    const b = new File(['b'], 'b.jpg', { type: 'image/jpeg' })
    await createClient(cfg).uploadPhotos('b1', [a, b])
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('http://127.0.0.1:9999/batches/b1/captures')
    expect(init.method).toBe('POST')
    expect(init.body).toBeInstanceOf(FormData)
    expect((init.body as FormData).getAll('files').map((f) => (f as File).name)).toEqual([
      'a.jpg',
      'b.jpg'
    ])
    expect((init.body as FormData).get('kind')).toBeNull()
    // fetch must set the multipart boundary itself.
    expect(new Headers(init.headers).has('Content-Type')).toBe(false)

    const pdf = new File(['%PDF'], 'n.pdf', { type: 'application/pdf' })
    await createClient(cfg).uploadPhotos('b1', [pdf], 'non-fiction')
    const retry = fetchMock.mock.calls[1][1].body as FormData
    expect(retry.getAll('files').map((f) => (f as File).name)).toEqual(['n.pdf'])
    expect(retry.get('kind')).toBe('non-fiction')
  })

  it('turns a network failure into ApiError status 0', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    const err = await createClient(cfg).getHealth().catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({ status: 0, code: 'network_error' })
  })

  it('falls back to the status text when the error body is not JSON', async () => {
    fetchMock.mockResolvedValue(new Response('<html>boom</html>', { status: 502, statusText: 'Bad Gateway' }))
    const err = await createClient(cfg).getSettings().catch((e) => e)
    expect(err).toMatchObject({ status: 502, code: 'http_error', message: 'Bad Gateway' })
  })

  it('never puts the token in an ApiError message', async () => {
    fetchMock.mockRejectedValue(new TypeError(`connect failed ${cfg.baseUrl}?token=${cfg.token}`))
    const net = await createClient(cfg).getHealth().catch((e) => e)
    expect(net.message).not.toContain(cfg.token)
    fetchMock.mockResolvedValue(reply(401, { error: { code: 'unauthorized', message: `bad ${cfg.token}` } }))
    const http = await createClient(cfg).getHealth().catch((e) => e)
    expect(http.message).not.toContain(cfg.token)
  })

  it('exposes the 422 body\'s field paths on ApiError.fields, [] when absent or malformed', async () => {
    fetchMock.mockResolvedValue(
      reply(422, { error: { code: 'invalid_settings', message: 'bad', fields: ['notes_repo.branch', 'extractor.timeout_s'] } })
    )
    const withFields = await createClient(cfg).putSettings({} as never).catch((e) => e)
    expect(withFields.fields).toEqual(['notes_repo.branch', 'extractor.timeout_s'])

    fetchMock.mockResolvedValue(reply(409, { error: { code: 'dirty_repo', message: 'x' } }))
    expect((await createClient(cfg).push('b1').catch((e) => e)).fields).toEqual([])

    fetchMock.mockResolvedValue(reply(422, { error: { code: 'invalid_request', message: 'x', fields: 'page' } }))
    expect((await createClient(cfg).push('b1').catch((e) => e)).fields).toEqual([])

    fetchMock.mockRejectedValue(new TypeError('down'))
    expect((await createClient(cfg).push('b1').catch((e) => e)).fields).toEqual([])
  })

  it('deleteBatch with onlyIfEmpty adds the query flag; without it the path is bare', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    await createClient(cfg).deleteBatch('b1')
    await createClient(cfg).deleteBatch('b1', { onlyIfEmpty: true })
    await createClient(cfg).deleteBatch('b1', { onlyIfEmpty: false })
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([
      'http://127.0.0.1:9999/batches/b1',
      'http://127.0.0.1:9999/batches/b1?only_if_empty=true',
      'http://127.0.0.1:9999/batches/b1'
    ])
  })

  it('sends JSON bodies and resolves 204 to undefined', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    await expect(createClient(cfg).deleteBatch('b1')).resolves.toBeUndefined()
    fetchMock.mockResolvedValue(reply(200, {}))
    await createClient(cfg).patchCapture('c1', { status: 'approved' })
    const [, init] = fetchMock.mock.calls[1]
    expect(init.method).toBe('PATCH')
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/json')
    expect(JSON.parse(init.body)).toEqual({ status: 'approved' })
  })

  it('retryCapture sends the chosen extractor', async () => {
    fetchMock.mockResolvedValue(reply(200, {}))
    await createClient(cfg).retryCapture('c1', 'tesseract')
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('http://127.0.0.1:9999/captures/c1/retry')
    expect(JSON.parse(init.body)).toEqual({ extractor: 'tesseract' })
  })

  it('hits the summaries status / books / notes / draft routes', async () => {
    const c = createClient(cfg)
    fetchMock
      .mockResolvedValueOnce(reply(200, { enabled: false, model: '', disabled_reason: 'off' }))
      .mockResolvedValueOnce(reply(200, []))
      .mockResolvedValueOnce(reply(200, []))
      .mockResolvedValueOnce(reply(200, { book_slug: 'perm-city', body: '' }))
    await c.getSummaryStatus()
    await c.listSummarizableBooks()
    await c.listSummaryNotes('perm-city')
    await c.getSummaryDraft('perm-city')
    expect(fetchMock.mock.calls.map((x) => [x[1].method, x[0]])).toEqual([
      ['GET', 'http://127.0.0.1:9999/summaries/status'],
      ['GET', 'http://127.0.0.1:9999/summaries/books'],
      ['GET', 'http://127.0.0.1:9999/summaries/books/perm-city/notes'],
      ['GET', 'http://127.0.0.1:9999/summaries/books/perm-city/draft']
    ])
  })

  it('posts generate / regenerate / push and puts draft body', async () => {
    const c = createClient(cfg)
    const draft = { book_slug: 'x', body: 'hi' }
    fetchMock
      .mockResolvedValueOnce(reply(200, draft))
      .mockResolvedValueOnce(reply(200, draft))
      .mockResolvedValueOnce(reply(200, draft))
      .mockResolvedValueOnce(
        reply(200, { commit_sha: 'abc', files_changed: [], highlights_written: 0, summary: 'created' })
      )
    await c.generateSummary('x', ['n1', 'n2'])
    await c.updateSummaryDraft('x', 'edited')
    await c.regenerateSummary('x')
    await c.pushSummary('x', { replace: true, push_sources: true })
    const calls = fetchMock.mock.calls.map((x) => ({
      method: x[1].method as string,
      url: x[0] as string,
      body: x[1].body ? JSON.parse(x[1].body as string) : undefined
    }))
    expect(calls).toEqual([
      { method: 'POST', url: 'http://127.0.0.1:9999/summaries/books/x/generate', body: { note_ids: ['n1', 'n2'] } },
      { method: 'PUT', url: 'http://127.0.0.1:9999/summaries/books/x/draft', body: { body: 'edited' } },
      { method: 'POST', url: 'http://127.0.0.1:9999/summaries/books/x/regenerate', body: undefined },
      {
        method: 'POST',
        url: 'http://127.0.0.1:9999/summaries/books/x/push',
        body: { replace: true, push_sources: true }
      }
    ])
  })
})
describe('subscribe', () => {
  class FakeEventSource {
    static last: FakeEventSource
    listeners = new Map<string, (e: MessageEvent) => void>()
    closed = false
    // EventSource.CLOSED is 2; the real constant is not available under jsdom-less stubs.
    static CLOSED = 2
    readyState = 0
    onopen: (() => void) | null = null
    onerror: (() => void) | null = null
    constructor(public url: string) {
      FakeEventSource.last = this
    }
    addEventListener(type: string, fn: (e: MessageEvent) => void) {
      this.listeners.set(type, fn)
    }
    close() {
      this.closed = true
    }
  }
  beforeEach(() => vi.stubGlobal('EventSource', FakeEventSource))

  it('uses ?token, parses typed events and closes on unsubscribe', () => {
    const onEvent = vi.fn()
    const stop = createClient(cfg).subscribe('b1', onEvent)
    const es = FakeEventSource.last
    const url = new URL(es.url)
    expect(url.pathname).toBe('/batches/b1/events')
    expect(url.searchParams.get('token')).toBe('sekrit-token')

    const data = { capture_id: 'c1', status: 'ready', error: null }
    es.listeners.get('capture.status_changed')!({ data: JSON.stringify(data) } as MessageEvent)
    expect(onEvent).toHaveBeenCalledWith({ type: 'capture.status_changed', data })

    stop()
    expect(es.closed).toBe(true)
  })

  it('reports live / reconnecting / closed through onState', () => {
    const states: string[] = []
    createClient(cfg).subscribe('b1', vi.fn(), (st) => states.push(st))
    const es = FakeEventSource.last
    es.onopen?.()
    es.readyState = 0 // browser is retrying
    es.onerror?.()
    es.onopen?.()
    es.readyState = FakeEventSource.CLOSED // browser gave up
    es.onerror?.()
    expect(states).toEqual(['live', 'reconnecting', 'live', 'closed'])
  })

  it('works without an onState callback', () => {
    createClient(cfg).subscribe('b1', vi.fn())
    const es = FakeEventSource.last
    expect(() => {
      es.onopen?.()
      es.onerror?.()
    }).not.toThrow()
  })

  it('drops a malformed frame without throwing, logging its payload, or losing later frames', () => {
    const onEvent = vi.fn()
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    createClient(cfg).subscribe('b1', onEvent)
    const handler = FakeEventSource.last.listeners.get('capture.extracted')!
    expect(() => handler({ data: '{not json: secret-payload' } as MessageEvent)).not.toThrow()
    expect(onEvent).not.toHaveBeenCalled()
    expect(warn.mock.calls.flat().join(' ')).toContain('capture.extracted')
    expect(warn.mock.calls.flat().join(' ')).not.toContain('secret-payload')

    const data = { capture_id: 'c1' }
    handler({ data: JSON.stringify(data) } as MessageEvent)
    expect(onEvent).toHaveBeenCalledWith({ type: 'capture.extracted', data })
    warn.mockRestore()
  })
})
