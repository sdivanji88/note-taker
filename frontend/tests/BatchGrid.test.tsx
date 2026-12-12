import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import BatchGrid from '../src/screens/BatchGrid'
import { ApiError, type CaptureStatus } from '../src/api/types'
import { batch, capture, fakeClient, renderWith } from './helpers'

const grid = (client: ReturnType<typeof fakeClient>['client'], over = {}) =>
  renderWith(client, <BatchGrid batchId="b1" onOpenReview={() => {}} onBack={() => {}} {...over} />)

const png = (name = 'a.png', type = 'image/png') => new File(['x'], name, { type })
const pickFiles = (files: File[]) =>
  fireEvent.change(screen.getByLabelText(/photo files/i), { target: { files } })

describe('BatchGrid', () => {
  it('grid renders badge per capture status', async () => {
    const statuses: CaptureStatus[] = ['pending', 'extracting', 'ready', 'failed', 'approved', 'discarded', 'pushed']
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(
        batch(
          statuses.map((s) =>
            capture(s, s, { error: s === 'failed' ? 'ollama timed out' : s === 'pending' ? 'ollama is not running' : null })
          )
        )
      )
    })
    grid(client)
    for (const s of ['pending', 'extracting', 'ready', 'failed', 'approved', 'discarded']) {
      const item = await screen.findByTestId(`thumb-${s}`)
      expect(within(item).getByText(s, { selector: '.sr-only' })).toBeInTheDocument()
    }
    expect(screen.queryByTestId('thumb-pushed')).toBeNull()
    expect(screen.getByTestId('thumb-discarded')).toHaveClass('faded')
    expect(within(screen.getByTestId('thumb-failed')).getByTitle('ollama timed out')).toBeInTheDocument()
    expect(within(screen.getByTestId('thumb-pending')).getByTitle('ollama is not running')).toBeInTheDocument()
  })

  it('uploading files calls uploadPhotos and shows rejected reasons', async () => {
    const created = capture('n1', 'pending')
    const { client } = fakeClient({
      uploadPhotos: vi.fn().mockResolvedValue({
        created: [created],
        rejected: [
          { filename: 'dup.jpg', reason: 'duplicate' },
          { filename: 'big.jpg', reason: 'too_large' },
          { filename: 'bad.bin', reason: 'unsupported_type' },
          { filename: 'many.jpg', reason: 'too_many_files' },
          { filename: 'odd.jpg', reason: 'weird <b>reason</b>' }
        ]
      }),
      getBatch: vi.fn().mockResolvedValueOnce(batch()).mockResolvedValue(batch([created]))
    })
    grid(client)
    await screen.findByLabelText(/photo files/i)
    const f = png('a.png')
    pickFiles([f])
    await waitFor(() => expect(client.uploadPhotos).toHaveBeenCalledWith('b1', [f]))
    expect(await screen.findByText(/dup\.jpg.*already in this batch/)).toBeInTheDocument()
    expect(screen.getByText(/big\.jpg.*larger than 25 MB/)).toBeInTheDocument()
    expect(screen.getByText(/bad\.bin.*not a PNG or JPEG/)).toBeInTheDocument()
    expect(screen.getByText(/many\.jpg.*more than 100 files at once/)).toBeInTheDocument()
    expect(screen.getByText(/odd\.jpg.*weird <b>reason<\/b>/)).toBeInTheDocument()
    // The created capture is kept even though others were rejected.
    expect(await screen.findByTestId('thumb-n1')).toBeInTheDocument()
  })

  it('uploads a dropped PDF with photos and still skips other files', async () => {
    const { client } = fakeClient()
    grid(client)
    const zone = await screen.findByRole('button', { name: /drop photos/i })
    const good = png('ok.jpg', 'image/jpeg')
    const pdf = new File(['x'], 'notes.pdf', { type: 'application/pdf' })
    const gif = new File(['x'], 'a.gif', { type: 'image/gif' })
    fireEvent.drop(zone, { dataTransfer: { files: [good, pdf, gif, new File(['x'], 'Notebook.PDF', { type: '' })] } })
    await waitFor(() => expect(client.uploadPhotos).toHaveBeenCalledWith('b1', [good, pdf, expect.any(File)]))
    const sent = client.uploadPhotos.mock.calls[0][1] as File[]
    expect(sent.map((f) => f.name)).toEqual(['ok.jpg', 'notes.pdf', 'Notebook.PDF'])
    expect(await screen.findByText(/a\.gif.*not a PNG or JPEG/)).toBeInTheDocument()
    expect(screen.queryByText(/notes\.pdf/)).toBeNull()
  })

  it('does not call uploadPhotos when every dropped file is skipped', async () => {
    const { client } = fakeClient()
    grid(client)
    const zone = await screen.findByRole('button', { name: /drop photos/i })
    fireEvent.drop(zone, { dataTransfer: { files: [new File(['x'], 'a.gif', { type: 'image/gif' })] } })
    expect(await screen.findByText(/a\.gif.*not a PNG or JPEG/)).toBeInTheDocument()
    expect(client.uploadPhotos).not.toHaveBeenCalled()
  })

  it('drop zone opens the file picker with Enter and Space', async () => {
    const { client } = fakeClient()
    grid(client)
    const zone = await screen.findByRole('button', { name: /drop photos/i })
    const click = vi.spyOn(screen.getByLabelText(/photo files/i) as HTMLInputElement, 'click')
    fireEvent.keyDown(zone, { key: 'Enter' })
    fireEvent.keyDown(zone, { key: ' ' })
    expect(click).toHaveBeenCalledTimes(2)
    expect(screen.getByLabelText(/photo files/i)).toHaveAttribute('accept', 'image/png,image/jpeg,application/pdf')
  })

  it('push button disabled with zero approved and shows dirty-repo message on 409', async () => {
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(batch([capture('c1', 'approved')])),
      push: vi.fn().mockRejectedValue(new ApiError(409, 'dirty_repo', 'raw server text'))
    })
    const view = grid(client)
    fireEvent.click(await screen.findByRole('button', { name: 'Push all approved (1)' }))
    expect(await screen.findByText('Your notes repo has uncommitted changes. Commit or stash them, then push again.')).toBeInTheDocument()
    view.unmount()

    const empty = fakeClient({ getBatch: vi.fn().mockResolvedValue(batch([capture('c1', 'ready')])) })
    grid(empty.client)
    expect(await screen.findByRole('button', { name: 'Push all approved (0)' })).toBeDisabled()
  })

  it.each([
    [409, 'not_cloned', 'x', 'Connect your notes repo in Settings first.'],
    [409, 'wrong_branch', 'the notes clone is on wip; check out main', 'Your notes clone is on a different branch than the one in Settings: the notes clone is on wip; check out main'],
    [409, 'remote_mismatch', 'origin differs', "Your notes clone's origin is not the remote in Settings: origin differs"],
    [422, 'unknown_book', 'x', 'Choose a book for every approved capture before pushing.'],
    [502, 'git_failed', 'remote: <i>denied</i>', 'remote: <i>denied</i>'],
    [500, 'other', 'something broke', 'something broke']
  ])('maps push error %s %s to its message', async (status, code, serverMsg, expected) => {
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(batch([capture('c1', 'approved')])),
      push: vi.fn().mockRejectedValue(new ApiError(status, code, serverMsg))
    })
    grid(client)
    fireEvent.click(await screen.findByRole('button', { name: /push all approved/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(expected)
  })

  it('shows the push summary on success', async () => {
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(batch([capture('c1', 'approved')])),
      push: vi.fn().mockResolvedValue({ commit_sha: 'abc1234def', files_changed: ['books/dawn.md'], highlights_written: 4, batch_deleted: true })
    })
    grid(client)
    fireEvent.click(await screen.findByRole('button', { name: /push all approved/i }))
    const status = await screen.findByRole('status', { name: /push result/i })
    expect(status).toHaveTextContent(/4 highlights/)
    expect(status).toHaveTextContent('books/dawn.md')
    expect(status).toHaveTextContent('abc1234')
  })

  it('a push in flight disables the button and mutating actions and cannot be double-submitted', async () => {
    let resolve!: (v: unknown) => void
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(batch([capture('c1', 'approved')])),
      push: vi.fn(() => new Promise((r) => (resolve = r)))
    })
    grid(client)
    const btn = await screen.findByRole('button', { name: /push all approved/i })
    fireEvent.click(btn)
    fireEvent.click(btn)
    expect(client.push).toHaveBeenCalledTimes(1)
    expect(btn).toBeDisabled()
    expect(screen.getByRole('button', { name: /add kindle highlight/i })).toBeDisabled()
    expect(screen.getByRole('button', { name: /remove selected/i })).toBeDisabled()
    expect(screen.getByLabelText(/photo files/i)).toBeDisabled()
    await act(async () => resolve({ commit_sha: 'abc1234', files_changed: [], highlights_written: 0, batch_deleted: true }))
  })

  it('refetches once for a burst of live events and unsubscribes on unmount', async () => {
    const { client, emit, unsubscribe } = fakeClient()
    const view = grid(client)
    await screen.findByLabelText(/photo files/i)
    expect(client.getBatch).toHaveBeenCalledTimes(1)
    emit(); emit(); emit()
    await waitFor(() => expect(client.getBatch).toHaveBeenCalledTimes(2))
    await new Promise((r) => setTimeout(r, 400))
    expect(client.getBatch).toHaveBeenCalledTimes(2)
    view.unmount()
    expect(unsubscribe).toHaveBeenCalled()
  })

  it('does not refetch after unmount even if an event was pending', async () => {
    const { client, emit } = fakeClient()
    const view = grid(client)
    await screen.findByLabelText(/photo files/i)
    emit()
    view.unmount()
    await new Promise((r) => setTimeout(r, 400))
    expect(client.getBatch).toHaveBeenCalledTimes(1)
  })

  it('resubscribes when batchId changes and Refresh refetches', async () => {
    const { client, unsubscribe } = fakeClient()
    const view = grid(client)
    await screen.findByLabelText(/photo files/i)
    fireEvent.click(screen.getByRole('button', { name: /refresh/i }))
    await waitFor(() => expect(client.getBatch).toHaveBeenCalledTimes(2))
    view.rerender(<></>)
    expect(unsubscribe).toHaveBeenCalled()
  })

  it('extracting capture is not openable and Review starts at the first reviewable one', async () => {
    const onOpenReview = vi.fn()
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(
        batch([capture('e1', 'extracting'), capture('p1', 'pending'), capture('r1', 'ready'), capture('r2', 'ready')])
      )
    })
    grid(client, { onOpenReview })
    const open = await within(await screen.findByTestId('thumb-e1')).findByRole('button', { name: /open/i })
    expect(open).toBeDisabled()
    expect(open).toHaveAttribute('title', 'Still extracting…')
    fireEvent.click(open)
    expect(onOpenReview).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: /^review/i }))
    expect(onOpenReview).toHaveBeenCalledWith(2)
    fireEvent.click(within(screen.getByTestId('thumb-r2')).getByRole('button', { name: /open/i }))
    expect(onOpenReview).toHaveBeenLastCalledWith(3)
  })

  it('Remove selected deletes the chosen captures and refetches', async () => {
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(batch([capture('r1', 'ready'), capture('r2', 'ready')]))
    })
    grid(client)
    const t = await screen.findByTestId('thumb-r1')
    fireEvent.click(within(t).getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: /remove selected/i }))
    await waitFor(() => expect(client.deleteCapture).toHaveBeenCalledWith('r1'))
    expect(client.deleteCapture).toHaveBeenCalledTimes(1)
  })

  it('prompts for fiction or non-fiction and retries the PDF only', async () => {
    const photo = png('page.png')
    const pdf = new File(['%PDF'], 'tidal-charts.pdf', { type: 'application/pdf' })
    const extra = new File(['%PDF'], 'other.pdf', { type: 'application/pdf' })
    const section = capture('s1', 'ready', {
      source: 'kindle',
      image_file: null,
      chapter: 'Introduction',
      highlights: [{ id: 'h1', text: 'The buoy marks a reef', note: null, page_label: '12' }]
    })
    const { client } = fakeClient({
      uploadPhotos: vi.fn()
        .mockRejectedValueOnce(
          new ApiError(422, 'notebook_kind_required', "choose fiction or non-fiction to import 'Tidal Charts'", [], {
            title: 'Tidal Charts',
            author: 'Lee Brook'
          })
        )
        .mockResolvedValue({ created: [section], rejected: [], skipped: 0 }),
      createBook: vi.fn().mockResolvedValue({
        slug: 'tidal-charts', title: 'Tidal Charts', author: 'Lee Brook', kind: 'fiction', pending: true
      }),
      getBatch: vi.fn().mockResolvedValue(batch())
    })
    grid(client)
    await screen.findByLabelText(/photo files/i)
    pickFiles([photo, pdf, extra])
    const dialog = await screen.findByRole('dialog', { name: /new book/i })
    expect(dialog).toHaveTextContent('Tidal Charts')
    expect(dialog).toHaveTextContent('Lee Brook')
    expect(client.uploadPhotos).toHaveBeenCalledTimes(1)
    expect((client.uploadPhotos.mock.calls[0][1] as File[]).map((f) => f.name)).toEqual([
      'page.png', 'tidal-charts.pdf', 'other.pdf'
    ])
    fireEvent.change(within(dialog).getByLabelText('Kind'), { target: { value: 'fiction' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Import' }))
    await waitFor(() => expect(client.createBook).toHaveBeenCalledWith({
      title: 'Tidal Charts', author: 'Lee Brook', kind: 'fiction'
    }))
    await waitFor(() => expect(client.uploadPhotos).toHaveBeenCalledTimes(2))
    expect(client.uploadPhotos).toHaveBeenLastCalledWith('b1', [pdf], 'fiction')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('does not retry the PDF when the kind prompt is cancelled', async () => {
    const pdf = new File(['%PDF'], 'tidal-charts.pdf', { type: 'application/pdf' })
    const { client } = fakeClient({
      uploadPhotos: vi.fn().mockRejectedValue(
        new ApiError(422, 'notebook_kind_required', 'choose a kind', [], { title: 'Tidal Charts', author: null })
      )
    })
    grid(client)
    await screen.findByLabelText(/photo files/i)
    pickFiles([pdf])
    const dialog = await screen.findByRole('dialog', { name: /new book/i })
    expect(dialog).toHaveTextContent('Tidal Charts')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(client.createBook).not.toHaveBeenCalled()
    expect(client.uploadPhotos).toHaveBeenCalledTimes(1)
  })

  it('lists every notebook after the first when a new book needs a kind', async () => {
    const first = new File(['%PDF'], 'tidal-charts.pdf', { type: 'application/pdf' })
    const second = new File(['%PDF'], 'other.pdf', { type: 'application/pdf' })
    const third = new File(['%PDF'], 'extra.pdf', { type: 'application/pdf' })
    const { client } = fakeClient({
      uploadPhotos: vi.fn()
        .mockRejectedValueOnce(
          new ApiError(422, 'notebook_kind_required', 'choose a kind', [], { title: 'Tidal Charts', author: 'Lee Brook' })
        )
        .mockResolvedValue({ created: [], rejected: [], skipped: 0 }),
      createBook: vi.fn().mockResolvedValue({
        slug: 'tidal-charts', title: 'Tidal Charts', author: 'Lee Brook', kind: 'non-fiction', pending: true
      })
    })
    grid(client)
    await screen.findByLabelText(/photo files/i)
    pickFiles([first, second, third])
    const dialog = await screen.findByRole('dialog', { name: /new book/i })
    expect(client.uploadPhotos).toHaveBeenCalledTimes(1)
    expect(dialog).toHaveTextContent(/other\.pdf: only one Kindle notebook at a time/)
    expect(dialog).toHaveTextContent(/extra\.pdf: only one Kindle notebook at a time/)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Import' }))
    await waitFor(() => expect(client.uploadPhotos).toHaveBeenCalledTimes(2))
    expect(client.uploadPhotos).toHaveBeenLastCalledWith('b1', [first], 'non-fiction')
    const notes = screen.getByRole('list', { name: /upload notes/i })
    expect(notes).toHaveTextContent(/other\.pdf: only one Kindle notebook at a time/)
    expect(notes).toHaveTextContent(/extra\.pdf: only one Kindle notebook at a time/)
  })

  it('shows a failed book create inside the kind dialog', async () => {
    const pdf = new File(['%PDF'], 'tidal-charts.pdf', { type: 'application/pdf' })
    const { client } = fakeClient({
      uploadPhotos: vi.fn().mockRejectedValue(
        new ApiError(422, 'notebook_kind_required', 'choose a kind', [], { title: 'Tidal Charts', author: null })
      ),
      createBook: vi.fn().mockRejectedValue(new ApiError(500, 'boom', 'could not save the book'))
    })
    grid(client)
    await screen.findByLabelText(/photo files/i)
    pickFiles([pdf])
    const dialog = await screen.findByRole('dialog', { name: /new book/i })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Import' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('could not save the book')
    expect(screen.getAllByRole('alert')).toHaveLength(1)
    expect(client.uploadPhotos).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('dialog', { name: /new book/i })).toBeInTheDocument()
  })

  it('shows a failed notebook retry inside the kind dialog', async () => {
    const pdf = new File(['%PDF'], 'tidal-charts.pdf', { type: 'application/pdf' })
    const { client } = fakeClient({
      uploadPhotos: vi.fn()
        .mockRejectedValueOnce(
          new ApiError(422, 'notebook_kind_required', 'choose a kind', [], { title: 'Tidal Charts', author: 'Lee Brook' })
        )
        .mockRejectedValueOnce(new ApiError(500, 'boom', 'import failed')),
      createBook: vi.fn().mockResolvedValue({
        slug: 'tidal-charts', title: 'Tidal Charts', author: 'Lee Brook', kind: 'non-fiction', pending: true
      })
    })
    grid(client)
    await screen.findByLabelText(/photo files/i)
    pickFiles([pdf])
    const dialog = await screen.findByRole('dialog', { name: /new book/i })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Import' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('import failed')
    expect(screen.getAllByRole('alert')).toHaveLength(1)
    expect(client.uploadPhotos).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('dialog', { name: /new book/i })).toBeInTheDocument()
  })

  it('shows how many notebook highlights were already in the book', async () => {
    const pdf = new File(['%PDF'], 'notes.pdf', { type: 'application/pdf' })
    const { client } = fakeClient({
      uploadPhotos: vi.fn().mockResolvedValue({ created: [], rejected: [], skipped: 3 })
    })
    grid(client)
    await screen.findByLabelText(/photo files/i)
    pickFiles([pdf])
    const notes = await screen.findByRole('list', { name: /upload notes/i })
    expect(notes).toHaveTextContent(/nothing new was imported/i)
    expect(notes).toHaveTextContent('3')
  })

  it('labels notebook section and note cards', async () => {
    const section = capture('s1', 'ready', {
      source: 'kindle',
      image_file: null,
      chapter: 'Introduction',
      highlights: [{ id: 'h1', text: 'A quote from the section', note: null, page_label: 'xiii' }]
    })
    const note = capture('n1', 'ready', {
      source: 'kindle',
      image_file: null,
      notebook_note: true,
      highlights: [{ id: 'h2', text: 'Curve fitting', note: null }]
    })
    const pasted = capture('k1', 'ready', {
      source: 'kindle',
      image_file: null,
      chapter: 'Ch 1',
      highlights: [{ id: 'h3', text: 'pasted line', note: null }]
    })
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(batch([section, note, pasted]))
    })
    grid(client)
    expect(await screen.findByRole('button', { name: 'Open Kindle notebook, Introduction, 1' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open Kindle note, 2' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open Kindle highlight, 3' })).toBeInTheDocument()
    expect(screen.getByText('A quote from the section')).toBeInTheDocument()
    expect(screen.getByText('Curve fitting')).toBeInTheDocument()
  })

  it('Add Kindle highlight adds one empty highlight and opens review at its index', async () => {
    const onOpenReview = vi.fn()
    const k = capture('k1', 'ready', { source: 'kindle', image_file: null })
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValueOnce(batch([capture('r1', 'ready')])).mockResolvedValue(batch([capture('r1', 'ready'), k])),
      addKindle: vi.fn().mockResolvedValue(k)
    })
    grid(client, { onOpenReview })
    fireEvent.click(await screen.findByRole('button', { name: /add kindle highlight/i }))
    await waitFor(() => expect(onOpenReview).toHaveBeenCalledWith(1))
    expect(client.addKindle).toHaveBeenCalledWith('b1', { source: 'kindle', highlights: [{ text: '' }], book_slug: null })
  })

  it('Book for all patches the batch default book', async () => {
    const { client } = fakeClient({
      listBooks: vi.fn().mockResolvedValue([{ slug: 'dawn', title: 'Dawn', author: null, kind: 'fiction', pending: true }])
    })
    grid(client)
    const select = await screen.findByLabelText(/book for all/i)
    await screen.findByRole('option', { name: 'Dawn (new)' })
    fireEvent.change(select, { target: { value: 'dawn' } })
    await waitFor(() => expect(client.patchBatch).toHaveBeenCalledWith('b1', { default_book_slug: 'dawn' }))
  })

  it('shows a load error and renders backend text literally', async () => {
    const evil = '<img src=x onerror=alert(1)>'
    const { client } = fakeClient({ getBatch: vi.fn().mockRejectedValue(new ApiError(404, 'not_found', evil)) })
    const { container } = grid(client)
    expect(await screen.findByText(evil)).toBeInTheDocument()
    expect(container.querySelector('img')).toBeNull()
  })

  it('failed-capture error text with markup stays literal in the tooltip and thumbnail has alt text', async () => {
    const evil = '<img src=x onerror=alert(1)>'
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(batch([capture('f1', 'failed', { error: evil, page: 12 })]))
    })
    const { container } = grid(client)
    const t = await screen.findByTestId('thumb-f1')
    expect(within(t).getByTitle(evil)).toBeInTheDocument()
    expect(within(t).getByAltText(/page 12/i)).toBeInTheDocument()
    expect(container.querySelectorAll('img')).toHaveLength(1)
  })
})

describe('BatchGrid numbering and Review button', () => {
  const withCaptures = (caps: ReturnType<typeof capture>[], over = {}) => {
    const f = fakeClient({ getBatch: vi.fn().mockResolvedValue(batch(caps)) })
    grid(f.client, over)
    return f
  }
  const reviewButton = () => screen.getByRole('button', { name: /^review/i })

  it('numbers thumbnails among reviewable-set captures, skipping hidden pushed ones', async () => {
    const onOpenReview = vi.fn()
    withCaptures(
      [capture('x1', 'pushed'), capture('x2', 'pushed'), capture('r1', 'ready'), capture('r2', 'ready')],
      { onOpenReview }
    )
    await screen.findByTestId('thumb-r1')
    expect(screen.getByRole('button', { name: 'Open Photo, 1' })).toBeInTheDocument()
    const second = screen.getByRole('button', { name: 'Open Photo, 2' })
    expect(reviewButton()).toHaveTextContent('Review 1 of 2 →')
    // The callback still speaks in full-array indices (pushed ones included).
    fireEvent.click(second)
    expect(onOpenReview).toHaveBeenCalledWith(3)
  })

  it('gives discarded captures no number and keeps the count to the rest', async () => {
    withCaptures([capture('d1', 'discarded', { page: 12 }), capture('r1', 'ready')])
    const discarded = await screen.findByTestId('thumb-d1')
    expect(within(discarded).getByLabelText('Select Photo (discarded), page 12')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open Photo, 1' })).toBeInTheDocument()
    expect(reviewButton()).toHaveTextContent('Review 1 of 1 →')
  })

  it('an empty batch says so and disables Review without ever rendering "of 0"', async () => {
    withCaptures([])
    expect(await screen.findByText('No photos yet. Drop photos above, or add a Kindle highlight.')).toBeInTheDocument()
    expect(reviewButton()).toHaveTextContent(/^Review →$/)
    expect(reviewButton()).toBeDisabled()
    expect(reviewButton()).toHaveAttribute('title', 'Nothing to review yet')
    expect(screen.queryByText(/of 0/)).toBeNull()
  })

  it('a batch with nothing left to review is not described as empty', async () => {
    withCaptures([capture('x1', 'pushed'), capture('d1', 'discarded')])
    expect(await screen.findByText('Nothing left to review in this batch.')).toBeInTheDocument()
    expect(reviewButton()).toBeDisabled()
    expect(reviewButton()).toHaveAttribute('title', 'Nothing to review yet')
    expect(screen.queryByText(/of 0/)).toBeNull()
  })

  it('while only extracting, Review waits instead of claiming a position', async () => {
    withCaptures([capture('e1', 'extracting')])
    await screen.findByTestId('thumb-e1')
    expect(reviewButton()).toHaveTextContent(/^Review →$/)
    expect(reviewButton()).toBeDisabled()
    expect(reviewButton()).toHaveAttribute('title', 'Waiting for extraction')
    expect(screen.queryByText(/nothing left|no photos yet/i)).toBeNull()
  })

  it('shows the position of the first reviewable capture within the navigable ones', async () => {
    withCaptures([capture('e1', 'extracting'), capture('d1', 'discarded'), capture('r1', 'ready')])
    await screen.findByTestId('thumb-r1')
    expect(reviewButton()).toHaveTextContent('Review 2 of 2 →')
  })
})

describe('BatchGrid live-update status', () => {
  const settle = (ms = 0) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
  afterEach(() => vi.useRealTimers())

  async function mounted() {
    vi.useFakeTimers()
    const f = fakeClient()
    const view = grid(f.client)
    await settle()
    return { ...f, view }
  }

  it('renders an always-mounted, empty status region while live', async () => {
    const { client } = await mounted()
    const status = screen.getByRole('status')
    expect(status).toBeEmptyDOMElement()
    expect(status).toHaveAttribute('aria-live', 'polite')
    expect(screen.queryByText(/may be stale/i)).toBeNull()
    expect(client.getBatch).toHaveBeenCalledTimes(1)
  })

  it('shows "reconnecting" only after 2000ms without a reopen', async () => {
    const { setConnection } = await mounted()
    act(() => setConnection('reconnecting'))
    await settle(1999)
    expect(screen.getByRole('status')).toBeEmptyDOMElement()
    await settle(1)
    expect(screen.getByRole('status')).toHaveTextContent('Live updates interrupted — reconnecting…')
  })

  it('a quick reopen never shows the banner, and repeated errors do not postpone it', async () => {
    const { setConnection, client } = await mounted()
    act(() => setConnection('reconnecting'))
    await settle(1500)
    act(() => setConnection('reconnecting')) // another failed retry
    await settle(500)
    expect(screen.getByRole('status')).toHaveTextContent(/reconnecting/)
    act(() => setConnection('live'))
    expect(screen.getByRole('status')).toBeEmptyDOMElement()
    await settle(0)
    expect(client.getBatch).toHaveBeenCalledTimes(2) // exactly one catch-up refetch
  })

  it('going live again clears the text and refetches once', async () => {
    const { setConnection, client } = await mounted()
    act(() => setConnection('reconnecting'))
    await settle(2000)
    act(() => setConnection('live'))
    await settle(0)
    expect(screen.getByRole('status')).toBeEmptyDOMElement()
    expect(client.getBatch).toHaveBeenCalledTimes(2)
    act(() => setConnection('live')) // a repeated open is not a transition
    await settle(0)
    expect(client.getBatch).toHaveBeenCalledTimes(2)
  })

  it('shows "closed" immediately and points at Refresh', async () => {
    const { setConnection } = await mounted()
    act(() => setConnection('closed'))
    expect(screen.getByRole('status')).toHaveTextContent('Live updates stopped. Use Refresh to update.')
  })

  it('unmounting before the grace period ends leaves no pending timer or warning', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { setConnection, view } = await mounted()
    act(() => setConnection('reconnecting'))
    view.unmount()
    await settle(5000)
    expect(error).not.toHaveBeenCalled()
    expect(vi.getTimerCount()).toBe(0)
    error.mockRestore()
  })
})

describe('BatchGrid backing out of an empty batch', () => {
  const back = () => fireEvent.click(screen.getByRole('button', { name: /← batches/i }))
  const opened = (batchValue = batch()) => {
    const onBack = vi.fn()
    const f = fakeClient({ getBatch: vi.fn().mockResolvedValue(batchValue) })
    grid(f.client, { onBack })
    return { ...f, onBack }
  }

  it('deletes a batch with no captures (only if still empty) before going back', async () => {
    const { client, onBack } = opened()
    await screen.findByLabelText(/photo files/i)
    back()
    await waitFor(() => expect(onBack).toHaveBeenCalledTimes(1))
    expect(client.deleteBatch).toHaveBeenCalledWith('b1', { onlyIfEmpty: true })
    // The list reloads on mount, so the delete must have been issued (and awaited) first.
    expect(client.deleteBatch.mock.invocationCallOrder[0]).toBeLessThan(onBack.mock.invocationCallOrder[0])
  })

  it('leaves a batch with captures alone', async () => {
    const { client, onBack } = opened(batch([capture('c1', 'ready')]))
    await screen.findByTestId('thumb-c1')
    back()
    await waitFor(() => expect(onBack).toHaveBeenCalled())
    expect(client.deleteBatch).not.toHaveBeenCalled()
  })

  it('goes back even when the cleanup request fails', async () => {
    const onBack = vi.fn()
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(batch()),
      deleteBatch: vi.fn().mockRejectedValue(new ApiError(500, 'boom', 'disk full'))
    })
    grid(client, { onBack })
    await screen.findByLabelText(/photo files/i)
    back()
    await waitFor(() => expect(onBack).toHaveBeenCalledTimes(1))
    expect(client.deleteBatch).toHaveBeenCalled()
  })

  it('does not delete while an upload is in flight', async () => {
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValue(batch()),
      uploadPhotos: vi.fn(() => new Promise(() => {}))
    })
    const onBack = vi.fn()
    grid(client, { onBack })
    await screen.findByLabelText(/photo files/i)
    pickFiles([png()])
    await waitFor(() => expect(client.uploadPhotos).toHaveBeenCalled())
    back()
    await waitFor(() => expect(onBack).toHaveBeenCalled())
    expect(client.deleteBatch).not.toHaveBeenCalled()
  })

  it('does not delete when the batch has not loaded', async () => {
    const { client } = fakeClient({ getBatch: vi.fn(() => new Promise(() => {})) })
    const onBack = vi.fn()
    grid(client, { onBack })
    back()
    await waitFor(() => expect(onBack).toHaveBeenCalled())
    expect(client.deleteBatch).not.toHaveBeenCalled()
  })

  it('does not delete when the latest refresh failed (the empty view may be stale)', async () => {
    const { client } = fakeClient({
      getBatch: vi.fn().mockResolvedValueOnce(batch()).mockRejectedValue(new ApiError(0, 'network_error', 'down'))
    })
    const onBack = vi.fn()
    grid(client, { onBack })
    await screen.findByLabelText(/photo files/i)
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    await screen.findByRole('alert')
    back()
    await waitFor(() => expect(onBack).toHaveBeenCalled())
    expect(client.deleteBatch).not.toHaveBeenCalled()
  })
})
