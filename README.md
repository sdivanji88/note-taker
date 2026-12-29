# note-taker

Note Taker is a local macOS desktop app that turns highlights from physical books into a
git-backed knowledge base. You photograph yellow-highlighted pages (or paste Kindle
highlight text), drop the photos into the app, fix what the extractor got wrong, and push
the approved highlights to a GitHub repo you own. Each book becomes one markdown file
(`books/<slug>.md`) that you can reread later. Extraction runs locally (Tesseract OCR or an
Ollama vision model) with the default local setup. See [Privacy](#privacy) before importing notes.

## Capture flow

1. Photograph the highlighted pages, copy Kindle highlights or export a Kindle notebook PDF.
2. Click **New batch**, pick or create the book, and drop the photos onto the batch grid.
   Photo extraction runs in the background. For Kindle, paste text or drop one notebook
   PDF at a time. The app reads the PDF locally and saves the extracted entries in the batch.
3. Open **Review**: one page at a time, edit the text, add a note, set page and chapter,
   then **Approve**. Edits save automatically.
4. Click **Push all approved**. The app appends one section per highlight to the book's
   file, commits, and pushes. A partial push keeps the batch and its photos on this Mac.

## Prerequisites

- macOS
- [uv](https://docs.astral.sh/uv/) for Python 3.12+ and Node 22.x (22.22.2 or newer on that line)
- Git with a configured commit name and email, plus an SSH key or credential helper.
  Create a private notes repository with an initial commit and note its branch name.
- For photos, choose Tesseract (`brew install tesseract`) or [Ollama](https://ollama.com).
  Kindle text and notebook PDF imports require neither.

## Setup and run

```bash
(cd backend && uv sync --locked)
(cd frontend && npm ci)
(cd frontend && npm run dev)     # starts the app, which spawns the Python backend
```

For Ollama extraction, start Ollama and run `ollama pull qwen2.5vl:7b` before adding photos.
`qwen2.5vl:7b` is the default vision model, chosen by live tests on private photos.
Change the model name in Settings if you prefer another vision model.

`NOTE_TAKER_OLLAMA_MODEL=<tag>` is for live tests (`uv run pytest -m live`) and other code that
builds `OllamaSettings()` from defaults; it is not an app-level override. If `settings.json`
already has a model, the env var does nothing. If settings are created with no saved model, the
env value becomes the default and is written to `settings.json` on the next save.

## First run

1. Open **Settings**. Enter your notes repo's **Remote URL** and existing **Branch**, then **Save**.
2. Click **Connect repo**. The app clones it (or, if you set "Use existing clone", uses
   that folder).
3. Choose the **Extractor** (Ollama by default or Tesseract) and save.
4. Try a new batch with a short invented Kindle highlight. Approve it, push and check
   the book file in your private repository.

## Privacy

Use trusted files and a dedicated notes clone. Keep the development server and backend
on loopback. Never expose them through a tunnel or public proxy.

- Git contacts your remote during clone, sync and push. Pushes share book metadata,
  approved highlights, notes and any summaries you publish with repository readers.
  Deleting a batch leaves Git history intact.
- Ollama receives page images and prompts at `http://localhost:11434` by default.
  Optional summaries are off by default. They require a pulled text model and send
  the book title, selected notes, IDs and page labels to the same configured endpoint, even with Tesseract.
- Use a local model and server to keep inputs on your Mac. Remote providers may retain
  inputs or charge for requests. HTTPX honors proxy settings, so include
  `localhost,127.0.0.1,::1` in `NO_PROXY` when using a proxy. Keep credentials out of
  saved URLs as settings are stored in plain text.

## Where data lives

Electron's userData folder, `~/Library/Application Support/note-taker-frontend/`, unless
`NOTE_TAKER_DATA_DIR` is set:

- `settings.json`: your settings
- `batches/<id>/`: `batch.json`, photos and cached previews for each in-progress batch
- `summaries/<slug>.json`: a local summary draft per book
- `repo/`: the default clone of your notes repo
- `pending_books.json`: books you created that have no file in the repo yet

Keep the data directory outside this checkout. After a push, the app tries to delete the
batch and its photos only if every capture has been pushed or discarded. Cleanup can fail
even when the push succeeds. Batches also expire after 30 days of inactivity by default,
with a warning first. Photos are never committed.

## Notes repo format

One file per book. Highlights are append-only and a published summary can be replaced
with confirmation. Each highlight ends with a marker comment, which makes
retried pushes safe (a section whose marker already exists is skipped).

This example quotes the opening of Chapter 1 of Jane Austen’s public-domain novel
[*Pride and Prejudice* (1813)](https://www.gutenberg.org/ebooks/1342).
The note and timestamp are illustrative.

```markdown
---
title: Pride and Prejudice
author: Jane Austen
kind: fiction
---

# Pride and Prejudice

## Chapter 1 · 2026-11-09 18:42

> It is a truth universally acknowledged, that a single man in possession of a good fortune must be in want of a wife.

**Note:** Whose expectations does the narrator call universal?

<!-- nt:highlight=01JC... -->
```

Each batch push creates one commit with a `Note-Taker-Batch:` trailer.

## Testing

```bash
(cd backend && uv run pytest -q)          # unit + real-git integration tests
(cd backend && uv run pytest -m live)     # manual: real Ollama / Tesseract
(cd frontend && npx vitest run)           # component tests
(cd frontend && npm run build && npm run test:e2e)   # Electron end-to-end
bash scripts/ui-test.sh                   # vitest + build + e2e
```

Before running `scripts/architecture-review.sh` or `scripts/code-review.sh`, check your
Cursor or Claude CLI configuration. These scripts can send source diffs to a provider
and incur charges.

See [fixture instructions](backend/tests/fixtures/README.md) for local photo tests.
The e2e launches the built app against a temp data dir, a temp bare git remote and a temp
HOME. Its Kindle-path test needs no external tools. The photo-path test needs `tesseract`
on PATH and is skipped otherwise.

## Known limitations

1. Pushes are append-only and highlights are recognised by id, so a highlight already in the
   repo is never rewritten. Through the app its text can no longer change between review and
   push (edits are refused while a push runs, and the push writes exactly the reviewed text);
   what remains is a highlight id changed outside the app, or the repo file edited by hand,
   which the app neither detects nor repairs.
2. Changes to `extractor.concurrency` and `timeout_s` need an app restart.
3. OCR and vision accuracy vary with the page and lighting. Review each extraction before pushing.
4. An existing clone must be on the configured branch, with `origin` set to the configured
   remote URL; otherwise the app refuses to push (and does not pull) until you fix the clone
   or Settings. The Settings page shows the remote and branch the app will actually use
   (surrounding whitespace is trimmed and `~` in the clone path is expanded on save).
5. Backend logs (plain text) appear in the terminal running `npm run dev`; there is no log file.
6. Run `(cd backend && uv sync --locked)` before the e2e, which starts the real backend.
7. macOS only, and dev-mode only (`npm run dev`); there is no packaged app.
8. No search or tagging inside the app; use the repo (grep, your editor, GitHub).

## License and security

The code is licensed under [Apache License 2.0](LICENSE). Check distribution rights
before sharing book excerpts or photos. See [SECURITY.md](SECURITY.md) for private reporting.
