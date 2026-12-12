# Architecture — note-taker

> System structure, modules, data flow, and design decisions. Update whenever module boundaries change.

## System overview

Note Taker is a local macOS desktop app that turns highlights from books into a personal, git-backed knowledge base. The user photographs yellow-highlighted pages of physical books, pastes Kindle highlight text, or drops a Kindle notebook PDF into an Electron app, reviews and edits drafts extracted by a configurable OCR (Tesseract) or local vision model (Ollama), and pushes approved highlights as markdown sections appended to one file per book (`books/<slug>.md`) in a GitHub repo they own, so they can recall a book's takeaways and apply them at work.

## High-level diagram

Full design in `docs/superpowers/specs/2026-11-08-note-taker-design.md` (§5). Electron spawns a token-guarded local FastAPI backend; the backend talks to Ollama/Tesseract and a local git clone of the notes repo.

```mermaid
flowchart LR
    A[User] --> B[Electron + React UI]
    B --> C[FastAPI backend (127.0.0.1)]
    B --> D[Notes repo clone → GitHub]
    C --> E[(Datastore)]
    D --> E
```

## Modules

- **backend** (`backend/`) — FastAPI on 127.0.0.1:<random port>, token-guarded. Owns batch storage, extraction queue, markdown writer, git publishing, Kindle notebook import, optional AI summaries, expiry janitor.
- **frontend** (`frontend/`) — Electron main process (spawns/stops backend) + React renderer (batch list, batch grid, review editor, settings, Summarize wizard).
- **External (local):** Ollama at `http://localhost:11434` (vision extractor + optional text summary model), Tesseract binary, `git` CLI with the user's existing credentials.

### Kindle notebook import

- **Responsibility:** Turn one book's Kindle notebook PDF into ready `source: kindle` review captures (one per section, one per standalone note).
- **Interface:** `import_notebook_pdf(pdf_bytes, batch_id, store, books, kind) -> NotebookImportResult`. `NotebookKindRequired` when the title is new and `kind` is missing. `NotebookParseError` when the bytes are not a notebook. HTTP stays on `POST /batches/{id}/captures` (multipart): photos still enqueue; at most one PDF; response adds `skipped`.
- **Hidden:** `pypdf` text extraction (`kindle_notebook_pdf`), plain-text parse into sections/notes (`kindle_notebook`), book bootstrap from the PDF header, and dedupe of normalized quote/note bodies against `books/<slug>.md` (`kindle_notebook_import`).
- **Why deep:** Header parsing, roman/arabic `page_label`, note-card shape (`notebook_note`), and re-import skip stay out of the route and the drop zone. Every imported capture sets `notebook_import` so the grid and review panel do not infer a notebook card from `page_label`. Push still writes one `##` per quote; note cards render `**Note:**` then the quoted body. The writer’s parsed sections say whether a block is a note card, which is what dedupe uses.

Single-paste **Add Kindle highlight** is unchanged. My Clippings.txt is not this path.

### SummaryService (optional AI book summary)

- **Responsibility:** Gate the feature, assemble a one-book note pool, generate/edit local drafts, and publish one summary section into `books/<slug>.md`.
- **Interface:** `status` / `list_books` / `list_notes` / `generate` / `update_draft` / `regenerate` / `push`; HTTP under `/summaries/*`. Callers never see Ollama prompts, draft paths, or clone-guard details.
- **Hidden:** Shared gate / note selection / title fallback (`summary_common`), note-pool merge (`summary_notes`), grounded prompt (`summary_prompt`), Ollama text client (`summary_ollama`), draft JSON under `summaries/<slug>.json` (`SummaryDraftStore`), publish path (`summary_publish`) sharing `check_repo` / `push_lock` / rollback with batch push; book-file newline normalization owned by `markdown_writer.normalize_newlines`.
- **Why deep:** Push-sources-first, replace-confirm, dirty-clone parity, and grounding stay inside the backend so the wizard is a thin stepped UI.

Settings: `Settings.summaries` (`enabled` default false, `model` Ollama text/chat tag). Repo section: fixed `## Summary` body terminated by `<!-- nt:summary -->` (at most one per book file; distinct from `<!-- nt:highlight=<id> -->`).

For each module, document:
- **Responsibility:** one-line statement of what it owns.
- **Interface:** the narrow surface other modules use to interact with it.
- **Hidden:** what the module deliberately keeps private (data structures, algorithms, external integrations).
- **Why deep:** what complexity this module absorbs so callers don't have to.

## Data flow

1. User drops photos in BatchGrid → `POST /batches/{id}/captures` (multipart) → BatchStore writes `photos/<capture_id>.<ext>`, capture `pending` → ExtractionQueue.enqueue
2. Same drop accepts one Kindle notebook PDF (`.pdf` or `application/pdf`). The route holds it until the body ends, then `import_notebook_pdf` runs synchronously: extract text, parse, create the book when `kind` is supplied (else `422 notebook_kind_required` and zero captures), skip quotes already in the book file, `add_kindle` captures at `ready` (no extraction queue). A second PDF is `too_many_notebooks`; unparseable bytes are `unsupported_notebook`.
3. Queue worker (concurrency 1) checks extractor health → `extract(image)` (Ollama `/api/chat` with JSON-schema `format`, or Tesseract on yellow-masked regions) → capture `ready` (or `failed`); SSE `capture.status_changed` / `capture.extracted`
4. ReviewEditor edits → `PATCH /captures/{id}` (autosave) → approve. Notebook section cards review as one capture (chapter = section title); each quote still becomes its own `##` on push. Headings use `Highlight.page_label` when set (`p.xiii` or `p.12`).
5. "Push all approved" → `POST /batches/{id}/push` → PushService: lock → dirty check → pull --rebase → MarkdownWriter appends sections with `nt:highlight` markers → one commit (`Note-Taker-Batch:` trailer) → push → captures `pushed` → delete batch folder if finished
6. Optional Summarize wizard → note pool (repo sections ∪ approved batch captures) → `POST /summaries/books/{slug}/generate` (Ollama text) → local draft under `summaries/` → `POST .../push` under the same push lock: optional source highlights then `upsert_summary` (`<!-- nt:summary -->`) in one commit

## API conventions

- **Errors:** every failure is `{"error": {"code", "message"[, "fields"]}}`. `fields` is additive and present only on 422s that can name inputs: a list of dotted paths, e.g. `["notes_repo.branch", "extractor.timeout_s"]` (Settings validation) or `["highlights.0.text"]` (pydantic; the leading `body` is dropped, duplicates removed, order kept). `message` is unchanged and stays the human summary.
- **`GET /health` and `POST /repo/connect`** share `repo: {"cloned", "dirty", "path", "problem"}`. `problem` is always present: `null`, or `{"code": "wrong_branch" | "remote_mismatch" | "git_failed", "message": "<credential-masked text naming actual and expected>"}`. It is computed live by `PushService.clone_problem()` (the same check a push applies; `null` when the clone is missing, and `null` while a push or sync holds the clone lock — `clone_problem` returns `None` so `/health` does not flash a false `wrong_branch`) so the UI can warn before a push is refused.
- **`DELETE /batches/{id}?only_if_empty=true`** means "ensure an empty batch is gone": it deletes only an open batch with no captures and returns 204 either way (404 only for an unknown id), so UI back-out cleanup cannot race an in-flight upload.
- **`GET /captures/{id}/image`** serves a cached, upright JPEG (long edge <= 2000 px) with `ETag: "<capture_id>-r<rotation>"` and `Cache-Control: private, no-cache`; a matching `If-None-Match` gets a 304 before the photo is read or decoded. The capture lookup that precedes it still goes through `BatchStore.list()`, so each image request costs O(open batches) `batch.json` reads (recorded in `docs/deferred-findings.md`). Previews are generated lazily on first request. `?token=` auth still applies (it is an `<img>` source).

## Persistence model

File-based, no database. Data dir `~/Library/Application Support/note-taker-frontend/` (Electron userData; override with `NOTE_TAKER_DATA_DIR`): `settings.json`, `pending_books.json`, `batches/<id>/batch.json` + `photos/` + `previews/`, `summaries/<slug>.json` (local AI summary drafts; deleted after a successful summary push), `repo/` (default clone). `previews/<capture_id>-r<rotation>.jpg` is a disposable cache of the downscaled image route, owned by `BatchStore` (`preview_jpeg`/`drop_photo`): the rotation in the name makes a turn a cache miss, writing one preview removes that capture's other rotations, and the folder goes with the batch. Photos and previews are never committed to the notes repo. Reads tolerate damage: `SettingsStore.load` moves a corrupt `settings.json` to `settings.json.corrupt` and uses defaults, and `BatchStore.list()` skips a batch folder whose `batch.json` is corrupt or unreadable (and stray non-directories) rather than raising, so one bad file cannot stop startup, the batch list, extraction resume or the janitor. A skipped batch is hidden from the UI and never expires (see `docs/deferred-findings.md`).
Entities (spec §6, §12.1): Settings; Book (frontmatter of `books/<slug>.md`); PendingBook; Batch 1—n Capture; Capture 1—n Highlight. Page/chapter/captured_at/book live on Capture; text/note on Highlight. A notebook highlight also carries `page_label` (roman or arabic); a standalone note capture sets `notebook_note`. Capture states: pending → extracting → ready|failed → approved → pushed (| discarded). Notebook imports start at `ready`. No migrations: models are versionless JSON in v1; add a `schema_version` field if the shape changes.

## External dependencies

- Backend: fastapi, uvicorn, pydantic, httpx, pillow, opencv-python-headless, pytesseract, pyyaml, python-ulid, sse-starlette, pypdf (Kindle notebook text extraction; removing it drops PDF import and leaves paste + photos); dev: pytest, respx, freezegun
- Frontend: electron, electron-vite, react, typescript; dev: vitest, @testing-library/react, @playwright/test
- System: Ollama, Tesseract, git, uv, Node 20+

For each, document **why** this dependency exists and **what would have to change** if it were removed.

## Design decisions (ADRs)

Record significant decisions inline here or as separate files in `docs/decisions/`. Each entry:

- **Decision:** what was decided
- **Context:** what forced the decision
- **Alternatives considered:** what else was on the table
- **Trade-offs accepted:** what we gave up

### Initial decisions

See the decision log D1–D21 in the spec (§13). Highlights: Python/FastAPI backend + Electron/React frontend + Ollama (user); JSON-per-batch store instead of a DB (call); append-only markdown with idempotency markers (call); push refuses on dirty clone, never hard-resets (call); fully local, 127.0.0.1 + per-launch token (call).

## Open architectural questions

- Default Ollama vision model and prompt (decide in plan Task 8 against real photos)
- Tesseract highlight HSV thresholds for real lighting conditions (Task 9)
- Whether `schema_version` is needed in batch.json before v1 ships

## How this doc stays accurate

Update this doc as part of the Definition of Done whenever:
- A new module is added or removed
- A module's interface changes
- Data flow changes
- A significant external dependency is added
- A design decision is reversed or refined

The `architect` subagent reads this file at the start of every non-trivial change.
