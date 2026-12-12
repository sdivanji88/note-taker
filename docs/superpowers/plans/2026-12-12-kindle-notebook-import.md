# Kindle Notebook PDF Import Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Drop a Kindle notebook PDF into an open batch, parse it into section/note `kindle` captures (book from header, kind if new, dedupe against the book file), then review and push one `##` per quote as today.

**Architecture:** A deep `kindle_notebook` parser + `KindleNotebookImporter` own PDF text → sections/notes, book bootstrap, and dedupe. Multipart capture upload detects PDFs and runs the importer synchronously (captures start `ready`). Markdown writer gains per-highlight `page_label` and `notebook_note` rendering. Frontend extends the batch dropzone and handles `notebook_kind_required` with a fiction/non-fiction prompt. Single-paste Kindle and photo OCR stay unchanged. My Clippings.txt is out of scope.

**Tech Stack:** Existing note-taker stack — Python 3.12 / FastAPI / Pydantic / pytest; add `pypdf`; Electron + React + TypeScript / vitest.

**Spec:** `docs/superpowers/specs/2026-12-12-kindle-notebook-import-design.md`

## Global Constraints

- Input format: Kindle **notebook PDF** only; My Clippings.txt is the next feature.
- Intake: same batch drop as photos; sync parse; no extraction queue for PDF.
- Review: one capture per PDF **section** (multi-highlight) and one capture per **note**.
- Push: one `##` per quote; `*Source: Kindle*`; note cards use `**Note:**` then blockquoted body.
- Book from PDF header; `Kind` required only when `slugify(title)` is not already in the catalog.
- Dedupe: skip quotes whose normalized body already exists in `books/<slug>.md`.
- Keep **Add Kindle highlight** paste path.
- Never commit the user’s personal notebook PDF; use a minimal synthetic fixture.
- Architecture: deep importer/parser; thin routes/UI. Never `git reset --hard`.

## Review Focus

1. **Forged / partial PDF text** — non-notebook PDFs or truncated extracts must reject cleanly (`unsupported_notebook` / parse error), not create garbage captures.
2. **Dedupe normalization** — whitespace-only differences skip; distinct quotes must not collide; note bodies dedupe separately from highlight quotes.
3. **`notebook_kind_required`** — missing kind when book is new returns 422 with title/author and creates **zero** captures; retry after `POST /books` succeeds.
4. **Page labels** — roman (`xiii`) and arabic both appear as `p.…` in headings; capture-level `page` for photos unchanged.
5. **Mixed upload** — photos still enqueue extraction; at most one PDF per request; second PDF → `too_many_notebooks`.

## File Structure

```
backend/src/note_taker/
  models.py                 # Highlight.page_label; Capture.notebook_note
  markdown_writer.py        # heading prefers page_label; notebook_note render
  kindle_notebook.py        # parse notebook plain text → NotebookDocument
  kindle_notebook_pdf.py    # pdf bytes → text via pypdf
  kindle_notebook_import.py # resolve book, dedupe, add_kindle captures
  batch_store.py            # add_kindle accepts notebook_note; highlights keep page_label
  api/uploads.py            # optional form field `kind`; still stream files
  api/routes_captures.py    # multipart: photos + one notebook PDF

backend/tests/
  fixtures/kindle_notebook_sample.txt   # synthetic notebook plain text
  fixtures/kindle_notebook_sample.pdf   # minimal PDF built in test or checked-in tiny PDF
  test_kindle_notebook_parse.py
  test_kindle_notebook_import.py
  test_markdown_writer.py               # page_label + notebook_note cases
  test_api_kindle_notebook.py

frontend/src/
  api/types.ts, client.ts               # page_label, notebook_note; upload meta
  screens/BatchGrid.tsx                 # accept PDF; kind prompt; skipped message
  components/Thumb.tsx, CapturePane.tsx # section/note labels
  tests/BatchGrid*.test.tsx, …

docs/PRODUCT.md                         # already updated in design pass; keep in sync
feature_list.json                       # add feature entry when implementing
```

---

### Task 1: Model fields — `page_label` and `notebook_note`

**Files:**
- Modify: `backend/src/note_taker/models.py`
- Modify: `backend/tests/test_models.py` (or existing model round-trip test file if present; else add assertions in `test_batch_store.py`)

**Interfaces:**
- Produces: `Highlight.page_label: str | None = None`; `Capture.notebook_note: bool = False`
- Consumes: existing Capture/Highlight JSON round-trip via batch store

- [ ] **Step 1: Write the failing test**

```python
def test_highlight_page_label_and_notebook_note_round_trip(tmp_path):
    # create store, add_kindle with Highlight(text="q", page_label="xiii")
    # and capture.notebook_note True after save/reload
    assert capture.highlights[0].page_label == "xiii"
    assert capture.notebook_note is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest -q tests/test_batch_store.py::test_highlight_page_label_and_notebook_note_round_trip -v`  
Expected: FAIL (fields missing or add_kindle ignores them)

- [ ] **Step 3: Add fields; extend `BatchStore.add_kindle` to preserve `notebook_note` and highlight `page_label`**

Signature stays compatible: `add_kindle(..., notebook_note: bool = False)`; highlights already carry `page_label` on the model.

- [ ] **Step 4: Run test to verify it passes**

Run: same as Step 2 — Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/models.py backend/src/note_taker/batch_store.py backend/tests/
git commit -m "feat(kindle): add page_label and notebook_note fields"
```

---

### Task 2: Markdown writer — page labels and note cards

**Files:**
- Modify: `backend/src/note_taker/markdown_writer.py`
- Modify: `backend/tests/test_markdown_writer.py`

**Interfaces:**
- Consumes: `Highlight.page_label`, `Capture.notebook_note`
- Produces: `_heading` uses `page_label` when set, else `capture.page` as today (`p.<n>`); `render_section` when `notebook_note` emits `**Note:**` blank line then blockquoted `highlight.text` (no `highlight.note` trailer)

- [ ] **Step 1: Write the failing tests**

```python
def test_heading_uses_highlight_page_label_including_roman():
    # capture.page=None, highlight.page_label="xiii" → "## p.xiii · …"

def test_notebook_note_renders_note_label_then_quoted_body():
    # notebook_note=True, text="Curve fitting" → contains "**Note:**\n\n> Curve fitting"
    # and *Source: Kindle*; no empty leading ">"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest -q tests/test_markdown_writer.py -k "page_label or notebook_note" -v`  
Expected: FAIL

- [ ] **Step 3: Implement heading + `render_section` branches**

- [ ] **Step 4: Run tests — Expected: PASS**

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/markdown_writer.py backend/tests/test_markdown_writer.py
git commit -m "feat(kindle): render page_label and notebook note sections"
```

---

### Task 3: Parse notebook plain text

**Files:**
- Create: `backend/src/note_taker/kindle_notebook.py`
- Create: `backend/tests/fixtures/kindle_notebook_sample.txt` (synthetic: title, authors, two sections, ≥2 highlights with arabic + roman page, one `Note: …`, dates)
- Create: `backend/tests/test_kindle_notebook_parse.py`

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True)
class NotebookHighlight:
    text: str
    page_label: str | None
    captured_at: datetime  # parsed from Kindle date; timezone-aware UTC or local-naive per project convention (match existing captured_at handling)

@dataclass(frozen=True)
class NotebookSection:
    title: str
    highlights: list[NotebookHighlight]

@dataclass(frozen=True)
class NotebookNote:
    text: str
    page_label: str | None
    captured_at: datetime

@dataclass(frozen=True)
class NotebookDocument:
    title: str
    author: str | None
    sections: list[NotebookSection]
    notes: list[NotebookNote]

def parse_notebook_text(text: str) -> NotebookDocument: ...
```

- Highlights before any section heading → section title `"Highlights"`.
- Reject empty/non-notebook text with a dedicated exception `NotebookParseError`.

- [ ] **Step 1: Write failing tests against the fixture** (title/author, section titles, highlight texts + page labels, note text, date parse)

- [ ] **Step 2: Run — Expected: FAIL (module missing)**

- [ ] **Step 3: Implement parser** (regex for `Page … | Highlight`, section lines, `Note:`, dates)

- [ ] **Step 4: Run — Expected: PASS**

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/kindle_notebook.py backend/tests/fixtures/kindle_notebook_sample.txt backend/tests/test_kindle_notebook_parse.py
git commit -m "feat(kindle): parse Kindle notebook plain text"
```

---

### Task 4: PDF bytes → text (`pypdf`)

**Files:**
- Modify: `backend/pyproject.toml` / lockfile — add `pypdf`
- Create: `backend/src/note_taker/kindle_notebook_pdf.py`
- Create: `backend/tests/test_kindle_notebook_pdf.py`
- Create: synthetic PDF fixture (generate in test from sample text via pypdf writer, or commit a tiny PDF built from the sample)

**Interfaces:**
- Produces: `def extract_notebook_text(pdf_bytes: bytes) -> str` raising `NotebookParseError` on empty extract

- [ ] **Step 1: Write failing test** — PDF built from fixture text round-trips through extract + `parse_notebook_text`

- [ ] **Step 2: Run — Expected: FAIL**

- [ ] **Step 3: Add dependency; implement extract with pypdf**

- [ ] **Step 4: Run — Expected: PASS**

- [ ] **Step 5: Commit**

```bash
git add backend/pyproject.toml backend/uv.lock backend/src/note_taker/kindle_notebook_pdf.py backend/tests/test_kindle_notebook_pdf.py
git commit -m "feat(kindle): extract notebook text from PDF via pypdf"
```

---

### Task 5: Importer — book bootstrap, dedupe, captures

**Files:**
- Create: `backend/src/note_taker/kindle_notebook_import.py`
- Create: `backend/tests/test_kindle_notebook_import.py`

**Interfaces:**
- Consumes: `parse_notebook_text` / `extract_notebook_text`, `BookCatalog`, `BatchStore`, `parse_highlight_sections`
- Produces:

```python
@dataclass(frozen=True)
class NotebookImportResult:
    created: list[Capture]
    skipped: int
    book_slug: str

class NotebookKindRequired(Exception):
    def __init__(self, title: str, author: str | None): ...

def import_notebook_pdf(
    *,
    pdf_bytes: bytes,
    batch_id: str,
    store: BatchStore,
    books: BookCatalog,
    kind: Kind | None,
) -> NotebookImportResult: ...
```

Behavior:
1. Extract + parse.
2. `slug = slugify(title)`; if slug not in catalog and `kind is None` → raise `NotebookKindRequired`.
3. Else `books.create(title, author, kind or existing.kind)` (when existing, `create` returns it — pass a dummy kind only when new; when existing, call `books.get(slug)` instead of create).
4. Patch batch `default_book_slug` if unset or always set to this slug (**call:** always set to imported book).
5. Build existing normalized bodies from `books.book_path(slug)` if file exists.
6. For each section: filter highlights by dedupe; if any remain → `add_kindle` with `chapter=section.title`, highlights with `page_label`/`captured_at` (use earliest or per-highlight: store per-highlight times by setting capture `captured_at` to first highlight’s time — **call:** capture `captured_at` = first remaining highlight’s time; individual times are not on Highlight today — keep page_label only unless you also add optional per-highlight time later; YAGNI).
7. For each note: dedupe on note text; `add_kindle` with `notebook_note=True`, one highlight text=note body, `page_label` if any.
8. Return created + skipped count.

Normalize: `" ".join(text.split())`.

- [ ] **Step 1: Write failing tests** — creates section+note captures; skips duplicate quote; raises `NotebookKindRequired` when new and kind is None; succeeds after book exists

- [ ] **Step 2: Run — Expected: FAIL**

- [ ] **Step 3: Implement importer**

- [ ] **Step 4: Run — Expected: PASS**

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/kindle_notebook_import.py backend/tests/test_kindle_notebook_import.py
git commit -m "feat(kindle): import notebook into batch with dedupe"
```

---

### Task 6: API — multipart PDF + kind field

**Files:**
- Modify: `backend/src/note_taker/api/uploads.py` — capture optional non-file field `kind` (and expose it from the stream helper)
- Modify: `backend/src/note_taker/api/routes_captures.py` — in multipart handler, route `.pdf` to importer; photos unchanged; response includes `skipped: int` (default 0)
- Create: `backend/tests/test_api_kindle_notebook.py`

**Interfaces:**
- Consumes: `import_notebook_pdf`, `NotebookKindRequired`
- Produces: multipart response `{created: [...], rejected: [...], skipped: N}`; on kind required → `422` code `notebook_kind_required` with details title/author (use existing `ApiError` detail shape); second PDF in one request → rejected `too_many_notebooks`; unparseable → rejected `unsupported_notebook`

Extend uploads so callers can read `kind` after/while streaming. Prefer: `async def stream_upload(request, max_bytes) -> AsyncIterator[UploadedFile]` plus `collector.fields: dict[str, str]` accessible after finalize, or return a small `UploadSession` object. Keep photo streaming memory properties.

Detection: filename ends with `.pdf` (case-insensitive) or content-type `application/pdf`.

- [ ] **Step 1: Write API tests** with TestClient — happy path PDF → section captures; kind required; dedupe skipped; mixed photo+pdf; two pdfs

- [ ] **Step 2: Run — Expected: FAIL**

- [ ] **Step 3: Implement uploads + route wiring**

- [ ] **Step 4: Run — Expected: PASS**

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/api/uploads.py backend/src/note_taker/api/routes_captures.py backend/tests/test_api_kindle_notebook.py
git commit -m "feat(kindle): accept notebook PDF on capture upload"
```

---

### Task 7: Frontend — drop PDF, kind prompt, skipped feedback

**Files:**
- Modify: `frontend/src/api/types.ts` — `page_label?`, `notebook_note?`; upload result `skipped?`
- Modify: `frontend/src/api/client.ts` — `uploadPhotos` → rename or add overload `uploadFiles` that can send optional `kind` FormData field (keep method name if already used widely; add optional `kind` param)
- Modify: `frontend/src/screens/BatchGrid.tsx` — accept PDF; filter images+pdf; on `notebook_kind_required` prompt fiction/non-fiction → `createBook` → retry with `kind`; show skipped message
- Modify: `frontend/src/components/Thumb.tsx` — notebook section/note labels
- Modify: `frontend/src/components/CapturePane.tsx` / review chrome — “Kindle notebook” panel title using chapter / note
- Modify: `frontend/tests/BatchGrid.test.tsx` (and related)

**Interfaces:**
- Consumes: API 422 `notebook_kind_required` with `{title, author}` in error payload (match how `ApiError` exposes `details` / body today)
- Produces: user can drop PDF end-to-end in unit tests with mocked client

- [ ] **Step 1: Write failing component tests** — accept includes pdf; kind dialog on required error; retry calls createBook + upload with kind; skipped>0 shows message

- [ ] **Step 2: Run — Expected: FAIL**

Run: `cd frontend && npx vitest run BatchGrid`

- [ ] **Step 3: Implement UI**

- [ ] **Step 4: Run — Expected: PASS**

- [ ] **Step 5: Commit**

```bash
git add frontend/src frontend/tests
git commit -m "feat(kindle): drop notebook PDF with kind prompt"
```

---

### Task 8: Docs, feature list, gates

**Files:**
- Modify: `docs/ARCHITECTURE.md` — notebook import module in data flow (brief)
- Modify: `feature_list.json` — new feature `status: "pass"` with evidence once gates green (or `todo` until verified)
- Modify: `session-handoff.md` / append `claude-progress.md` when finishing the branch work
- Confirm: `docs/PRODUCT.md` already records notebook PDF in scope and My Clippings as next

- [ ] **Step 1: Update ARCHITECTURE + feature_list**

- [ ] **Step 2: Run hard gates**

Run: `bash scripts/test.sh && bash scripts/integration.sh && bash scripts/architecture-review.sh`  
Expected: all exit 0

- [ ] **Step 3: Fix any gate failures**

- [ ] **Step 4: Commit docs + feature_list**

```bash
git add docs/ feature_list.json session-handoff.md claude-progress.md
git commit -m "docs: Kindle notebook PDF import shipped"
```

---

## Self-review (writing-plans)

| Spec requirement | Task |
|------------------|------|
| Drop PDF on batch | 6–7 |
| Parse structured text | 3–4 |
| Review per section / per note | 5 (capture shape) + 7 (UI) |
| One `##` per quote | 2 (writer unchanged granularity) |
| Book from header; kind if new | 5–7 |
| Dedupe vs book file | 5–6 |
| Note under `**Note:**` + quote | 2 |
| page_label roman/arabic | 1–2 |
| Keep paste Kindle | untouched |
| My Clippings deferred | PRODUCT + spec only |
| pypdf | 4 |

Review Focus items mapped to tasks 3–6 tests as listed above.
