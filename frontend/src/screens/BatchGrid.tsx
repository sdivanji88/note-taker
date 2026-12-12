import { useCallback, useEffect, useRef, useState } from 'react'
import { useApi } from '../api/context'
import { ApiError, type Batch, type BookKind, type PushResult } from '../api/types'
import BookSelect from '../components/BookSelect'
import Thumb, { REVIEWABLE } from '../components/Thumb'
import { navigable } from '../review/navigable'
import { useBatchUpdates } from '../hooks/useBatchUpdates'
import { errorMessage } from '../format'

interface Props {
  batchId: string
  // `index` is a position in the batch's full `captures` array (pushed ones included).
  onOpenReview: (index: number) => void
  onBack: () => void
}

const ACCEPT = 'image/png,image/jpeg,application/pdf'
const IMAGE_TYPES = ['image/png', 'image/jpeg']
const REJECTION_TEXT: Record<string, string> = {
  unsupported: 'not a PNG or JPEG',
  unsupported_type: 'not a PNG or JPEG',
  duplicate: 'already in this batch',
  too_large: 'larger than 25 MB',
  too_many_files: 'more than 100 files at once',
  too_many_notebooks: 'only one Kindle notebook at a time',
  unsupported_notebook: 'not a Kindle notebook PDF'
}
const CONNECTION_TEXT = {
  reconnecting: 'Live updates interrupted — reconnecting…',
  closed: 'Live updates stopped. Use Refresh to update.'
} as const

// Cheap client-side filter only to avoid pointless uploads; the server stays the authority.
function looksLikeImage(f: File): boolean {
  if (f.type) return IMAGE_TYPES.includes(f.type)
  return /\.(png|jpe?g)$/i.test(f.name)
}

function looksLikePdf(f: File): boolean {
  if (f.type === 'application/pdf') return true
  // A missing type, or a generic octet-stream, still counts when the name says PDF.
  if (f.type && f.type !== 'application/octet-stream') return false
  return /\.pdf$/i.test(f.name)
}

function looksLikeUpload(f: File): boolean {
  return looksLikeImage(f) || looksLikePdf(f)
}

function skippedNotice(skipped: number, created: number): string | null {
  if (skipped <= 0) return null
  if (created === 0) {
    const noun = skipped === 1 ? 'highlight was' : 'highlights were'
    return `Nothing new was imported. ${skipped} ${noun} already in this book.`
  }
  return `Skipped ${skipped} ${skipped === 1 ? 'highlight' : 'highlights'} already in this book.`
}

interface KindPrompt {
  pdf: File
  title: string
  author: string | null
  // PDFs after the first. A 422 does not return `rejected`, so these are remembered here
  // and shown before the one-PDF retry.
  extraNotices: string[]
}

function pushErrorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 409 && e.code === 'dirty_repo')
      return 'Your notes repo has uncommitted changes. Commit or stash them, then push again.'
    if (e.status === 409 && e.code === 'not_cloned') return 'Connect your notes repo in Settings first.'
    // The backend's message names the actual branch/remote, so it is kept after the summary.
    if (e.status === 409 && e.code === 'wrong_branch')
      return `Your notes clone is on a different branch than the one in Settings: ${e.message}`
    if (e.status === 409 && e.code === 'remote_mismatch')
      return `Your notes clone's origin is not the remote in Settings: ${e.message}`
    if (e.status === 422 && e.code === 'unknown_book')
      return 'Choose a book for every approved capture before pushing.'
  }
  return errorMessage(e)
}

export default function BatchGrid({ batchId, onOpenReview, onBack }: Props) {
  const api = useApi()
  const [batch, setBatch] = useState<Batch | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [notices, setNotices] = useState<string[]>([])
  const [actionError, setActionError] = useState<string | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [working, setWorking] = useState(false)
  const [pushing, setPushing] = useState(false)
  const [pushError, setPushError] = useState<string | null>(null)
  const [pushResult, setPushResult] = useState<PushResult | null>(null)
  const [kindPrompt, setKindPrompt] = useState<KindPrompt | null>(null)
  const [kindError, setKindError] = useState<string | null>(null)
  const [kindChoice, setKindChoice] = useState<BookKind>('non-fiction')
  const pushingRef = useRef(false)
  const workingRef = useRef(false)
  const fileInput = useRef<HTMLInputElement>(null)

  const refresh = useCallback(async () => {
    try {
      setBatch(await api.getBatch(batchId))
      setLoadError(null)
    } catch (e) {
      setLoadError(errorMessage(e))
    }
  }, [api, batchId])

  useEffect(() => {
    setBatch(null)
    void refresh()
  }, [refresh])

  const connection = useBatchUpdates(batchId, refresh)

  const busy = working || pushing || kindPrompt !== null
  // A deleted batch (push succeeded) has nothing left to show or edit.
  const gone = pushResult?.batch_deleted === true
  const captures = batch?.captures ?? []
  const visible = captures.map((c, index) => ({ c, index })).filter(({ c }) => c.status !== 'pushed')
  // Numbering and "N" use the same set the editor steps through; hidden pushed captures
  // and unnumbered discarded ones must not leave gaps or inflate the count.
  const steps = captures.map((c, index) => ({ c, index })).filter(({ c }) => navigable(c))
  const positions = new Map(steps.map(({ c }, i) => [c.id, i + 1]))
  const firstStep = steps.findIndex(({ c }) => REVIEWABLE.includes(c.status))
  const firstReviewable = firstStep < 0 ? -1 : steps[firstStep].index
  const approved = captures.filter((c) => c.status === 'approved').length

  async function upload(all: File[], kind?: BookKind) {
    if (all.length === 0 || workingRef.current) return
    const files = all.filter(looksLikeUpload)
    const skippedLocal = all.filter((f) => !looksLikeUpload(f)).map((f) => `${f.name}: ${REJECTION_TEXT.unsupported}`)
    const pdfs = files.filter(looksLikePdf)
    // The first PDF is the one a kind retry re-sends. Photos from this drop are not
    // included: the server stores them before it asks for a kind, so sending them again
    // would only duplicate the upload. Later PDFs never come back in the 422 body.
    const pdf = pdfs[0] ?? null
    const extraNotices = pdfs.slice(1).map((f) => `${f.name}: ${REJECTION_TEXT.too_many_notebooks}`)
    // A kind retry rebuilds this list from one PDF. Extra notebooks are added only once
    // the server asks for a kind — until then it may still reject them itself.
    if (!kind) setNotices(skippedLocal)
    if (files.length === 0) return
    workingRef.current = true
    setWorking(true)
    try {
      const result = kind
        ? await api.uploadPhotos(batchId, files, kind)
        : await api.uploadPhotos(batchId, files)
      const notes = [
        ...skippedLocal,
        ...result.rejected.map((r) => `${r.filename}: ${REJECTION_TEXT[r.reason] ?? r.reason}`)
      ]
      const skippedText = skippedNotice(result.skipped ?? 0, result.created.length)
      if (skippedText) notes.push(skippedText)
      const held = kind ? kindPrompt?.extraNotices ?? [] : []
      for (const line of held) {
        if (!notes.includes(line)) notes.push(line)
      }
      setNotices(notes)
      setActionError(null)
      setKindError(null)
      setKindPrompt(null)
    } catch (e) {
      const title = e instanceof ApiError ? e.details?.title : undefined
      if (!kind && pdf && e instanceof ApiError && e.status === 422 && e.code === 'notebook_kind_required' && title?.trim()) {
        setNotices([...skippedLocal, ...extraNotices])
        setKindPrompt({ pdf, title: title.trim(), author: e.details?.author ?? null, extraNotices })
        setKindChoice('non-fiction')
        setKindError(null)
        setActionError(null)
      } else if (kind) {
        setKindError(errorMessage(e))
      } else {
        setActionError(errorMessage(e))
      }
    } finally {
      // Refetch even on failure: some files may have been stored before the error.
      await refresh()
      workingRef.current = false
      setWorking(false)
    }
  }

  async function confirmKind() {
    if (!kindPrompt || workingRef.current) return
    const pending = kindPrompt
    const chosen = kindChoice
    workingRef.current = true
    setWorking(true)
    setKindError(null)
    try {
      await api.createBook({
        title: pending.title,
        author: pending.author?.trim() ? pending.author.trim() : null,
        kind: chosen
      })
    } catch (e) {
      setKindError(errorMessage(e))
      workingRef.current = false
      setWorking(false)
      return
    }
    // upload() takes the working latch itself; release it only for that handoff,
    // still inside this turn so a second click cannot start another import.
    workingRef.current = false
    await upload([pending.pdf], chosen)
  }

  async function removeSelected() {
    setWorking(true)
    const ids = [...selected]
    const results = await Promise.allSettled(ids.map((id) => api.deleteCapture(id)))
    const failed = results.find((r): r is PromiseRejectedResult => r.status === 'rejected')
    setActionError(failed ? errorMessage(failed.reason) : null)
    setSelected(new Set())
    await refresh()
    setWorking(false)
  }

  async function addKindle() {
    setWorking(true)
    try {
      const created = await api.addKindle(batchId, {
        source: 'kindle',
        highlights: [{ text: '' }],
        book_slug: batch?.default_book_slug ?? null
      })
      const fresh = await api.getBatch(batchId)
      setBatch(fresh)
      const index = fresh.captures.findIndex((c) => c.id === created.id)
      onOpenReview(index >= 0 ? index : fresh.captures.length - 1)
    } catch (e) {
      setActionError(errorMessage(e))
    } finally {
      setWorking(false)
    }
  }

  async function setDefaultBook(slug: string | null) {
    try {
      setBatch(await api.patchBatch(batchId, { default_book_slug: slug }))
      setActionError(null)
    } catch (e) {
      setActionError(errorMessage(e))
    }
  }

  async function push() {
    if (pushingRef.current) return
    pushingRef.current = true
    setPushing(true)
    setPushError(null)
    setPushResult(null)
    try {
      const result = await api.push(batchId)
      setPushResult(result)
      if (!result.batch_deleted) await refresh()
    } catch (e) {
      setPushError(pushErrorMessage(e))
      await refresh()
    } finally {
      pushingRef.current = false
      setPushing(false)
    }
  }

  // Backing out of a batch the user never put anything into would leave an "Empty" row in
  // the list, so it is removed silently. The delete is awaited so the list's reload can't
  // race it, and only fires from a settled, successfully loaded view: a stale or busy
  // grid may not be empty any more. `onlyIfEmpty` makes the server the final judge, and
  // a failed cleanup must never trap the user on this screen.
  async function leave() {
    // A kind prompt is not an in-flight upload: the batch is already settled, so an
    // empty one can still be cleaned up when the user backs out.
    if (batch && batch.captures.length === 0 && !working && !pushing && !loadError) {
      await api.deleteBatch(batchId, { onlyIfEmpty: true }).catch(() => {})
    }
    setKindPrompt(null)
    onBack()
  }

  function toggle(id: string) {
    setSelected((s) => {
      const next = new Set(s)
      if (!next.delete(id)) next.add(id)
      return next
    })
  }

  return (
    <main className="screen">
      <header className="row between">
        <button onClick={() => void leave()}>← Batches</button>
        <h1>Batch</h1>
        <div className="row">
          {/* Always mounted: screen readers only announce changes to a region that already exists. */}
          <span role="status" aria-live="polite" className="muted">
            {connection === 'live' ? '' : CONNECTION_TEXT[connection]}
          </span>
          <button onClick={() => void refresh()}>Refresh</button>
        </div>
      </header>
      {loadError && <p role="alert" className="error">{loadError}</p>}
      {pushResult && (
        <div role="status" aria-label="Push result" className="banner ok">
          Pushed {pushResult.highlights_written} {pushResult.highlights_written === 1 ? 'highlight' : 'highlights'} (commit{' '}
          {pushResult.commit_sha.slice(0, 7)})
          {pushResult.files_changed.length > 0 && <>: {pushResult.files_changed.join(', ')}</>}
          {pushResult.batch_deleted && ' The batch was removed from this computer.'}
        </div>
      )}
      {!batch || gone ? null : (
        <>
          <section className="row">
            <div
              role="button"
              tabIndex={0}
              aria-label="Drop photos or a Kindle notebook PDF here or press Enter to choose"
              aria-disabled={busy}
              className="dropzone"
              onClick={() => !busy && fileInput.current?.click()}
              onKeyDown={(e) => {
                if (busy) return
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  fileInput.current?.click()
                }
              }}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                if (!busy) void upload(Array.from(e.dataTransfer.files))
              }}
            >
              Drop photos or a Kindle notebook PDF here, or press Enter to choose
            </div>
            <input
              ref={fileInput}
              type="file"
              multiple
              accept={ACCEPT}
              aria-label="Photo files"
              className="hidden"
              disabled={busy}
              onChange={(e) => {
                void upload(Array.from(e.target.files ?? []))
                e.target.value = ''
              }}
            />
            <BookSelect
              label="Book for all"
              value={batch.default_book_slug}
              onChange={(s) => void setDefaultBook(s)}
              allowCreate
              disabled={busy}
            />
          </section>
          {notices.length > 0 && (
            <ul aria-label="Upload notes" className="notices">
              {notices.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          )}
          {actionError && <p role="alert" className="error">{actionError}</p>}
          <section className="row">
            <button onClick={() => void removeSelected()} disabled={busy || selected.size === 0}>
              Remove selected
            </button>
            <button onClick={() => void addKindle()} disabled={busy}>Add Kindle highlight</button>
            <button
              onClick={() => onOpenReview(firstReviewable)}
              disabled={firstStep < 0}
              title={firstStep >= 0 ? undefined : steps.length > 0 ? 'Waiting for extraction' : 'Nothing to review yet'}
            >
              {/* "of 0" must be impossible: with no position to claim, show the bare label. */}
              {firstStep >= 0 ? `Review ${firstStep + 1} of ${steps.length} →` : 'Review →'}
            </button>
            <button onClick={() => void push()} disabled={approved === 0 || busy}>
              Push all approved ({approved})
            </button>
          </section>
          {pushError && <p role="alert" className="error">{pushError}</p>}
          {steps.length === 0 && (
            <p className="muted">
              {captures.length === 0
                ? 'No photos yet. Drop photos above, or add a Kindle highlight.'
                : 'Nothing left to review in this batch.'}
            </p>
          )}
          <ul className="grid">
            {visible.map(({ c, index }) => (
              <Thumb
                key={c.id}
                capture={c}
                position={positions.get(c.id) ?? null}
                imageUrl={c.image_file ? api.imageUrl(c.id) : null}
                selected={selected.has(c.id)}
                disabled={busy}
                onToggle={() => toggle(c.id)}
                onOpen={() => onOpenReview(index)}
              />
            ))}
          </ul>
          {kindPrompt && (
            <div className="overlay">
              <div
                role="dialog"
                aria-modal="true"
                aria-labelledby="kind-title"
                className="dialog"
                onKeyDown={(e) => {
                  if (e.key === 'Escape') {
                    e.stopPropagation()
                    setKindPrompt(null)
                    setKindError(null)
                  }
                }}
              >
                <h2 id="kind-title">New book from Kindle notebook</h2>
                <p>
                  {kindPrompt.title}
                  {kindPrompt.author ? ` by ${kindPrompt.author}` : ''} is not in your notes yet. Choose fiction or
                  non-fiction to import it.
                </p>
                {kindPrompt.extraNotices.length > 0 && (
                  <ul>
                    {kindPrompt.extraNotices.map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                )}
                {kindError && <p role="alert" className="error">{kindError}</p>}
                <label>
                  Kind
                  <select value={kindChoice} onChange={(e) => setKindChoice(e.target.value as BookKind)}>
                    <option value="non-fiction">non-fiction</option>
                    <option value="fiction">fiction</option>
                  </select>
                </label>
                <div className="row">
                  <button type="button" onClick={() => { setKindPrompt(null); setKindError(null) }}>Cancel</button>
                  <button type="button" onClick={() => void confirmKind()} disabled={working}>Import</button>
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </main>
  )
}
