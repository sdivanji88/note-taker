import type { Capture } from '../api/types'

export type KindleCardKind = 'photo' | 'notebook' | 'note' | 'kindle'

// Import sets notebook_import / notebook_note. A page label is only a heading, so
// clearing it (or typing one on a paste) must not change which card this is.
export function kindleCardKind(capture: Capture): KindleCardKind {
  if (capture.source !== 'kindle') return 'photo'
  if (capture.notebook_note) return 'note'
  if (capture.notebook_import) return 'notebook'
  return 'kindle'
}
