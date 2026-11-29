import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import App from '../src/App'
import Summarize from '../src/screens/Summarize'
import { ApiError } from '../src/api/types'
import { fakeClient, renderWith } from './helpers'

const books = [
  { slug: 'dune', title: 'Dune', note_count: 2, batch_note_count: 1 }
]

const notes = [
  {
    id: 'n1',
    book_slug: 'dune',
    title: 'Fear',
    text: 'Fear is the mind-killer.',
    page: 12,
    source: 'repo' as const,
    batch_id: null,
    capture_id: null
  },
  {
    id: 'n2',
    book_slug: 'dune',
    title: 'Spice',
    text: 'The spice must flow.',
    page: null,
    source: 'batch' as const,
    batch_id: 'b1',
    capture_id: 'c1'
  }
]

const draft = {
  book_slug: 'dune',
  selected_note_ids: ['n1', 'n2'],
  body: '## Themes\nFear and spice.',
  model: 'llama3.2',
  created_at: '2026-11-28T10:00:00Z',
  updated_at: '2026-11-28T10:00:00Z'
}

describe('Summarize', () => {
  it('disables Summarize entry when status.disabled_reason set', async () => {
    const reason = 'Summaries are off. Enable them in Settings.'
    const { client } = fakeClient({
      getSummaryStatus: vi.fn().mockResolvedValue({
        enabled: false,
        model: '',
        disabled_reason: reason
      })
    })
    renderWith(client, <App />)
    const btn = await screen.findByRole('button', { name: /^summarize$/i })
    expect(btn).toBeDisabled()
    expect(btn).toHaveAttribute('title', reason)
  })

  it('walks book → notes → draft', async () => {
    const { client } = fakeClient({
      getSummaryStatus: vi.fn().mockResolvedValue({
        enabled: true,
        model: 'llama3.2',
        disabled_reason: null
      }),
      listSummarizableBooks: vi.fn().mockResolvedValue(books),
      listSummaryNotes: vi.fn().mockResolvedValue(notes),
      generateSummary: vi.fn().mockResolvedValue(draft)
    })
    renderWith(client, <Summarize onBack={() => {}} />)

    fireEvent.click(await screen.findByRole('button', { name: /dune/i }))
    await waitFor(() => expect(client.listSummaryNotes).toHaveBeenCalledWith('dune'))
    expect(await screen.findByText('In repo')).toBeInTheDocument()
    expect(screen.getByText('In batch')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /select all/i }))
    fireEvent.click(screen.getByRole('button', { name: /generate/i }))
    await waitFor(() =>
      expect(client.generateSummary).toHaveBeenCalledWith('dune', expect.arrayContaining(['n1', 'n2']))
    )
    expect(await screen.findByDisplayValue(/## Themes/)).toBeInTheDocument()
  })

  it('offers push_sources confirm on 409 needs_source_push', async () => {
    const pushSummary = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiError(409, 'needs_source_push', '1 selected note(s) are still in a batch')
      )
      .mockResolvedValueOnce({
        commit_sha: 'abc1234',
        files_changed: ['books/dune.md'],
        highlights_written: 1,
        summary: 'created'
      })
    const { client } = fakeClient({
      getSummaryStatus: vi.fn().mockResolvedValue({
        enabled: true,
        model: 'llama3.2',
        disabled_reason: null
      }),
      listSummarizableBooks: vi.fn().mockResolvedValue(books),
      listSummaryNotes: vi.fn().mockResolvedValue(notes),
      generateSummary: vi.fn().mockResolvedValue(draft),
      getSummaryDraft: vi.fn().mockResolvedValue(draft),
      pushSummary
    })
    renderWith(client, <Summarize onBack={() => {}} />)

    fireEvent.click(await screen.findByRole('button', { name: /dune/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select all/i }))
    fireEvent.click(screen.getByRole('button', { name: /generate/i }))
    await screen.findByDisplayValue(/## Themes/)

    fireEvent.click(screen.getByRole('button', { name: /^push$/i }))
    await waitFor(() => expect(pushSummary).toHaveBeenCalledWith('dune', expect.anything()))

    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent(/batch|push.*first|source/i)
    fireEvent.click(within(dialog).getByRole('button', { name: /push/i }))

    await waitFor(() =>
      expect(pushSummary).toHaveBeenLastCalledWith('dune', expect.objectContaining({ push_sources: true }))
    )
  })

  it('offers replace confirm on 409 needs_replace then retries with replace: true', async () => {
    const pushSummary = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiError(409, 'needs_replace', 'This book already has a summary')
      )
      .mockResolvedValueOnce({
        commit_sha: 'def5678',
        files_changed: ['books/dune.md'],
        highlights_written: 0,
        summary: 'replaced'
      })
    const { client } = fakeClient({
      getSummaryStatus: vi.fn().mockResolvedValue({
        enabled: true,
        model: 'llama3.2',
        disabled_reason: null
      }),
      listSummarizableBooks: vi.fn().mockResolvedValue(books),
      listSummaryNotes: vi.fn().mockResolvedValue(notes),
      generateSummary: vi.fn().mockResolvedValue(draft),
      getSummaryDraft: vi.fn().mockResolvedValue(draft),
      pushSummary
    })
    const onBack = vi.fn()
    renderWith(client, <Summarize onBack={onBack} />)

    fireEvent.click(await screen.findByRole('button', { name: /dune/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select all/i }))
    fireEvent.click(screen.getByRole('button', { name: /generate/i }))
    await screen.findByDisplayValue(/## Themes/)

    fireEvent.click(screen.getByRole('button', { name: /^push$/i }))
    await waitFor(() => expect(pushSummary).toHaveBeenCalledWith('dune', expect.anything()))

    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent(/already has a summary|overwrite|replace/i)
    fireEvent.click(within(dialog).getByRole('button', { name: /replace/i }))

    await waitFor(() =>
      expect(pushSummary).toHaveBeenLastCalledWith('dune', expect.objectContaining({ replace: true }))
    )
    await waitFor(() => expect(onBack).toHaveBeenCalled())
  })

  it('disables Summarize entry when getSummaryStatus fails', async () => {
    const { client } = fakeClient({
      getSummaryStatus: vi.fn().mockRejectedValue(new Error('network'))
    })
    renderWith(client, <App />)
    const btn = await screen.findByRole('button', { name: /^summarize$/i })
    expect(btn).toBeDisabled()
    expect(btn).toHaveAttribute('title', expect.stringMatching(/could not check/i))
  })
})
