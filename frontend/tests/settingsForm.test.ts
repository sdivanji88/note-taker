import { describe, expect, it } from 'vitest'
import type { Settings } from '../src/api/types'
import {
  fieldsFromServer, SERVER_FIELD_TEXT, toForm, toSettings, validate
} from '../src/screens/settingsForm'

const server: Settings = {
  notes_repo: { remote_url: 'git@github.com:me/notes.git', branch: 'main', local_path: null, books_dir: 'books' },
  extractor: {
    kind: 'ollama',
    ollama: { base_url: 'http://localhost:11434', model: 'llava' },
    tesseract: { hsv_low: [20, 80, 80], hsv_high: [40, 255, 255], lang: 'eng' },
    concurrency: 1,
    timeout_s: 180
  },
  batches: { expiry_days: 30, warn_days_before: 7 },
  summaries: { enabled: false, model: '' }
}

describe('summaries form round-trip', () => {
  it('toForm / toSettings maps summaries.enabled and model', () => {
    const form = toForm({ ...server, summaries: { enabled: true, model: 'llama3.2' } })
    expect(form.summaries_enabled).toBe(true)
    expect(form.summary_model).toBe('llama3.2')
    const out = toSettings({ ...form, summaries_enabled: false, summary_model: 'mistral' }, server)
    expect(out.summaries).toEqual({ enabled: false, model: 'mistral' })
  })

  it('requires a summary model when summaries are enabled', () => {
    const form = toForm({ ...server, summaries: { enabled: true, model: '' } })
    expect(validate(form).summary_model).toMatch(/required/i)
    expect(validate({ ...form, summary_model: 'llama3.2' }).summary_model).toBeUndefined()
  })

  it('allows a blank summary model when summaries are off', () => {
    expect(validate(toForm(server)).summary_model).toBeUndefined()
  })
})

// The backend names rejected fields by their dotted path in Settings; this pins how each
// maps onto a form input so a renamed field on either side fails here, not silently in the UI.
describe('fieldsFromServer', () => {
  it.each([
    ['notes_repo.remote_url', 'remote_url'],
    ['notes_repo.branch', 'branch'],
    ['notes_repo.local_path', 'local_path'],
    ['notes_repo.books_dir', 'books_dir'],
    ['extractor.ollama.base_url', 'base_url'],
    ['extractor.ollama.model', 'model'],
    ['extractor.concurrency', 'concurrency'],
    ['extractor.timeout_s', 'timeout_s'],
    ['batches.expiry_days', 'expiry_days'],
    ['batches.warn_days_before', 'warn_days_before'],
    ['summaries.model', 'summary_model']
  ])('%s -> %s', (path, field) => {
    expect(fieldsFromServer([path])).toEqual({ [field]: SERVER_FIELD_TEXT })
  })

  it('ignores paths that have no focusable input (the kind radios, tesseract tuning, unknown)', () => {
    expect(fieldsFromServer(['extractor.kind', 'extractor.tesseract.lang', 'nope', ''])).toEqual({})
  })

  it('keeps the mapped paths and drops the rest', () => {
    expect(Object.keys(fieldsFromServer(['extractor.kind', 'notes_repo.branch', 'batches.expiry_days'])).sort()).toEqual([
      'branch',
      'expiry_days'
    ])
  })
})
