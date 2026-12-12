import type { Capture } from '../api/types'
import { kindleCardKind } from './kindleCard'

interface Props {
  capture: Capture
  src: string
  rotateDisabled: boolean
  // Rotation of a ready capture changes only the picture: re-extracting would overwrite edits.
  rotatedReady: boolean
  rerunVisible: boolean
  rerunDisabled: boolean
  onRotate: () => void
  onRerun: () => void
}

function kindlePanel(capture: Capture): { title: string; blurb: string } {
  const imported = 'Imported from a Kindle notebook; there is no photo.'
  const kind = kindleCardKind(capture)
  if (kind === 'note') return { title: 'Kindle notebook · Note', blurb: imported }
  if (kind === 'notebook') {
    const chapter = capture.chapter?.trim()
    return { title: chapter ? `Kindle notebook · ${chapter}` : 'Kindle notebook', blurb: imported }
  }
  return { title: 'Kindle highlight', blurb: 'Pasted from Kindle; there is no photo.' }
}

export default function CapturePhoto({
  capture, src, rotateDisabled, rotatedReady, rerunVisible, rerunDisabled, onRotate, onRerun
}: Props) {
  if (capture.source === 'kindle' || !capture.image_file) {
    const panel = kindlePanel(capture)
    return (
      <div className="review-photo kindle-panel">
        <strong>{panel.title}</strong>
        <p className="muted">{panel.blurb}</p>
      </div>
    )
  }
  const alt = `Photo of ${capture.book_slug ?? 'book'} page ${capture.page ?? 'unknown'}`
  return (
    <div className="review-photo">
      <div className="row">
        <button type="button" disabled={rotateDisabled} onClick={onRotate}>Rotate ↻</button>
        {rerunVisible && (
          <button type="button" disabled={rerunDisabled} onClick={onRerun}>Re-run extraction</button>
        )}
      </div>
      {rotatedReady && (
        <p className="muted">Rotation changes the photo view only; highlights already extracted are unchanged.</p>
      )}
      <img src={src} alt={alt} />
    </div>
  )
}
