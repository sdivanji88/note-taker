import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import BatchGrid from '../src/screens/BatchGrid'
import { ApiError } from '../src/api/types'
import { batch, capture, fakeClient, renderWith } from './helpers'

const grid = (client: ReturnType<typeof fakeClient>['client'], over = {}) =>
  renderWith(client, <BatchGrid batchId="b1" onOpenReview={() => {}} onBack={() => {}} {...over} />)

const png = (name = 'a.png', type = 'image/png') => new File(['x'], name, { type })
const pickFiles = (files: File[]) =>
  fireEvent.change(screen.getByLabelText(/photo files/i), { target: { files } })

describe('BatchGrid Kindle notebook import', () => {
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
      notebook_import: true,
      highlights: [{ id: 'h1', text: 'A quote from the section', note: null }]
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

})
