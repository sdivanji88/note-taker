import { useCallback, useEffect, useState } from 'react'
import { useApi } from '../api/context'
import {
  ApiError,
  type SelectableNote,
  type SummarizableBook,
  type SummaryDraft,
  type SummaryPushOptions
} from '../api/types'
import ConfirmDialog from '../components/ConfirmDialog'
import { friendlyError } from '../format'

interface Props {
  onBack: () => void
}

type Step = 'books' | 'notes' | 'draft'
type ConfirmKind = 'regenerate' | 'push_sources' | 'replace' | null

export default function Summarize({ onBack }: Props) {
  const api = useApi()
  const [step, setStep] = useState<Step>('books')
  const [books, setBooks] = useState<SummarizableBook[] | null>(null)
  const [slug, setSlug] = useState<string | null>(null)
  const [title, setTitle] = useState('')
  const [notes, setNotes] = useState<SelectableNote[]>([])
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [draft, setDraft] = useState<SummaryDraft | null>(null)
  const [body, setBody] = useState('')
  const [savedBody, setSavedBody] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState<ConfirmKind>(null)
  const [pushOpts, setPushOpts] = useState<SummaryPushOptions>({})

  const loadBooks = useCallback(async () => {
    try {
      setBooks(await api.listSummarizableBooks())
      setError(null)
    } catch (e) {
      setError(friendlyError(e))
    }
  }, [api])

  useEffect(() => {
    void loadBooks()
  }, [loadBooks])

  async function pickBook(b: SummarizableBook) {
    setSlug(b.slug)
    setTitle(b.title)
    setError(null)
    setBusy(true)
    try {
      const list = await api.listSummaryNotes(b.slug)
      setNotes(list)
      setSelected(new Set(list.map((n) => n.id)))
      setStep('notes')
    } catch (e) {
      setError(friendlyError(e))
    } finally {
      setBusy(false)
    }
  }

  function toggleNote(id: string) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  async function generate() {
    if (!slug || selected.size === 0) return
    setBusy(true)
    setError(null)
    try {
      const d = await api.generateSummary(slug, [...selected])
      adoptDraft(d)
      setStep('draft')
    } catch (e) {
      setError(friendlyError(e))
    } finally {
      setBusy(false)
    }
  }

  function adoptDraft(d: SummaryDraft) {
    setDraft(d)
    setBody(d.body)
    setSavedBody(d.body)
  }

  const dirty = body !== savedBody

  async function persistBodyIfDirty() {
    if (!slug || !dirty) return
    const d = await api.updateSummaryDraft(slug, body)
    adoptDraft(d)
  }

  async function doRegenerate() {
    if (!slug) return
    setConfirm(null)
    setBusy(true)
    setError(null)
    try {
      await persistBodyIfDirty()
      const d = await api.regenerateSummary(slug)
      adoptDraft(d)
    } catch (e) {
      setError(friendlyError(e))
    } finally {
      setBusy(false)
    }
  }

  function onRegenerate() {
    if (dirty) setConfirm('regenerate')
    else void doRegenerate()
  }

  async function doPush(opts: SummaryPushOptions) {
    if (!slug) return
    setConfirm(null)
    setBusy(true)
    setError(null)
    try {
      await persistBodyIfDirty()
      await api.pushSummary(slug, opts)
      onBack()
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.code === 'needs_source_push') {
        setPushOpts(opts)
        setConfirm('push_sources')
      } else if (e instanceof ApiError && e.status === 409 && e.code === 'needs_replace') {
        setPushOpts(opts)
        setConfirm('replace')
      } else {
        setError(friendlyError(e))
      }
    } finally {
      setBusy(false)
    }
  }

  function onPush() {
    void doPush({})
  }

  const bookLabel = title || slug || ''

  return (
    <main className="screen">
      <header className="row between">
        <div className="row">
          {step === 'books' ? (
            <button onClick={onBack}>← Batches</button>
          ) : step === 'notes' ? (
            <button
              onClick={() => {
                setStep('books')
                setSlug(null)
                setNotes([])
              }}
            >
              ← Change book
            </button>
          ) : (
            <button onClick={() => setStep('notes')}>← Change selection</button>
          )}
        </div>
        <h1>Summarize</h1>
      </header>

      {error && <p role="alert" className="error">{error}</p>}

      {step === 'books' && (
        <section>
          <p className="muted">Step 1 of 3</p>
          <h2>Which book?</h2>
          {books === null && <p>Loading…</p>}
          {books?.length === 0 && (
            <p>No books with notes yet. Push highlights or approve captures first.</p>
          )}
          <ul className="batches">
            {books?.map((b) => (
              <li key={b.slug} className="batch">
                <button
                  disabled={busy}
                  onClick={() => void pickBook(b)}
                  aria-label={b.title}
                >
                  <strong>{b.title}</strong>
                  <div>
                    {b.note_count} notes
                    {b.batch_note_count > 0
                      ? ` · ${b.batch_note_count} still in a batch`
                      : ' · all in repo'}
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {step === 'notes' && (
        <section>
          <p className="muted">Step 2 of 3 · {bookLabel}</p>
          <h2>Select notes</h2>
          <div className="row">
            <button type="button" onClick={() => setSelected(new Set(notes.map((n) => n.id)))}>
              Select all
            </button>
            <button type="button" onClick={() => setSelected(new Set())}>
              Clear
            </button>
          </div>
          <ul className="batches">
            {notes.map((n) => (
              <li key={n.id} className="batch row between">
                <label className="row">
                  <input
                    type="checkbox"
                    checked={selected.has(n.id)}
                    onChange={() => toggleNote(n.id)}
                  />
                  <span>
                    <strong>{n.title}</strong>
                    {n.page != null && <span> · p.{n.page}</span>}
                  </span>
                </label>
                <span className="pill">{n.source === 'repo' ? 'In repo' : 'In batch'}</span>
              </li>
            ))}
          </ul>
          <button
            disabled={busy || selected.size === 0}
            onClick={() => void generate()}
          >
            Generate
          </button>
        </section>
      )}

      {step === 'draft' && draft && (
        <section>
          <p className="muted">
            Step 3 of 3 · {bookLabel} · model: {draft.model}
          </p>
          <h2>Review draft</h2>
          <textarea
            value={body}
            onChange={(e) => setBody(e.target.value)}
            rows={16}
            style={{ width: '100%', fontFamily: 'ui-monospace, monospace' }}
            aria-label="Summary draft"
          />
          <div className="row">
            <button disabled={busy} onClick={onRegenerate}>
              Regenerate
            </button>
            <button disabled={busy} onClick={onPush}>
              Push
            </button>
          </div>
        </section>
      )}

      {confirm === 'regenerate' && (
        <ConfirmDialog
          title="Replace draft?"
          message="Regenerating discards your edits to this draft."
          confirmLabel="Regenerate"
          onConfirm={() => void doRegenerate()}
          onCancel={() => setConfirm(null)}
        />
      )}
      {confirm === 'push_sources' && (
        <ConfirmDialog
          title="Push batch highlights first?"
          message={
            error ??
            'Some selected notes are still in a batch. Push those highlights with the summary?'
          }
          confirmLabel="Push with sources"
          onConfirm={() => void doPush({ ...pushOpts, push_sources: true })}
          onCancel={() => setConfirm(null)}
        />
      )}
      {confirm === 'replace' && (
        <ConfirmDialog
          title="Replace existing summary?"
          message="This book already has a summary. Overwrite it with this draft?"
          confirmLabel="Replace"
          onConfirm={() => void doPush({ ...pushOpts, replace: true })}
          onCancel={() => setConfirm(null)}
        />
      )}
    </main>
  )
}
