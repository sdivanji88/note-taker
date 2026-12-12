import type { Capture, CaptureStatus } from '../api/types'

const BADGE: Record<CaptureStatus, string> = {
  pending: '…',
  extracting: '⟳',
  ready: '✓',
  failed: '✗',
  approved: '✓✓',
  pushed: '',
  discarded: '–'
}

// The ones the backend lets a user edit; pending/extracting would get 409 invalid_transition.
export const REVIEWABLE: CaptureStatus[] = ['ready', 'failed', 'approved']

interface Props {
  capture: Capture
  imageUrl: string | null
  // 1-based place among the captures the user can step through; null for discarded ones.
  position: number | null
  selected: boolean
  disabled: boolean
  onToggle: () => void
  onOpen: () => void
}

function thumbKind(capture: Capture): 'photo' | 'notebook' | 'note' | 'kindle' {
  if (capture.source !== 'kindle') return 'photo'
  if (capture.notebook_note) return 'note'
  // A page label is what a notebook section carries; a pasted highlight does not.
  if (capture.highlights.some((h) => h.page_label)) return 'notebook'
  return 'kindle'
}

const KIND_NAME = {
  photo: 'Photo',
  notebook: 'Kindle notebook',
  note: 'Kindle note',
  kindle: 'Kindle highlight'
} as const

export default function Thumb({ capture, imageUrl, position, selected, disabled, onToggle, onOpen }: Props) {
  const reviewable = REVIEWABLE.includes(capture.status)
  const kind = thumbKind(capture)
  const label = [
    KIND_NAME[kind] + (position === null ? ' (discarded)' : ''),
    kind === 'notebook' && capture.chapter ? capture.chapter : null,
    position === null ? null : String(position),
    capture.page != null ? `page ${capture.page}` : null,
    capture.book_slug
  ]
    .filter(Boolean)
    .join(', ')
  const firstText = capture.highlights[0]?.text

  return (
    <li
      data-testid={`thumb-${capture.id}`}
      className={`thumb${capture.status === 'discarded' ? ' faded' : ''}${selected ? ' selected' : ''}`}
    >
      <input type="checkbox" aria-label={`Select ${label}`} checked={selected} disabled={disabled} onChange={onToggle} />
      <button
        className="thumb-open"
        aria-label={`Open ${label}`}
        disabled={!reviewable}
        title={reviewable ? undefined : 'Still extracting…'}
        onClick={onOpen}
      >
        {imageUrl ? (
          <img src={imageUrl} alt={label} loading="lazy" />
        ) : (
          <span className="kindle">{firstText || 'Kindle highlight'}</span>
        )}
      </button>
      <span
        className={`badge badge-${capture.status}`}
        // A pending capture carries an error when its extractor is unavailable (it waits
        // rather than fails), and the user needs to know why nothing is happening.
        title={(capture.status === 'failed' || capture.status === 'pending') && capture.error ? capture.error : undefined}
      >
        <span aria-hidden="true" className={capture.status === 'extracting' ? 'spin' : undefined}>
          {BADGE[capture.status]}
        </span>
        <span className="sr-only">{capture.status}</span>
      </span>
    </li>
  )
}
