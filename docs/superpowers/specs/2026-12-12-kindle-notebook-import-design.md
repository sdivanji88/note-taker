# Kindle notebook PDF import — design

**Date:** 2026-12-12  
**Status:** Approved (brainstorm + plan approval)  
**Context:** v1 already supports photo drop and single-paste Kindle highlights. Bulk Kindle intake was deferred. This feature adds dropping a **Kindle notebook PDF** (one book) into an open batch so the rest of the flow matches photos: review → approve → push into `books/<slug>.md`.

## 1. Intent and why

After a Kindle reading stretch, the user exports that book’s notebook as a PDF and drops it into Note Taker so physical and Kindle takeaways land in one markdown file per book — without pasting highlights one by one.

**Jobs to be done**

- Bring a finished (or in-progress) Kindle book’s highlights/notes into the same batch review flow as photos.
- Avoid retyping title/author already present in the export.
- Re-import safely when the notebook grows (skip what’s already in the book file).

## 2. Goals

- Drop one Kindle notebook PDF into an open batch the same way photos are dropped.
- Parse structured text from the PDF (not OCR / not vision): title, authors, sections, highlights, notes, dates.
- Review **per section** (all highlights in that section on one card) and **per note** (one card each).
- Push **one `##` markdown entry per quote**, same as today (markers, idempotent append).
- Set the book from the PDF header; if the book is new, the user picks fiction vs non-fiction at import.
- Skip quotes already present in that book’s markdown file.

## 3. Non-goals / deferred

- **My Clippings.txt** (and other Kindle export formats) — **explicitly the next feature**, not this one.
- Changing the photo OCR path or routing PDF import through Ollama/Tesseract.
- Retiring single-paste **Add Kindle highlight** (keep it).
- Cross-book bulk import, Amazon account sync, HTML/CSV notebook exports.
- Packaging/distribution changes.

## 4. Anti-goals

- Silent duplicate quotes on re-import.
- Fine-grained per-highlight review cards for notebook PDFs (that granularity stays for photos / OCR).
- Requiring the user to retype title/author that the PDF already has.

## 5. Approaches

1. **Drop PDF on the existing batch (chosen)** — same grid drop zone; parse into `source: kindle` captures; reuse review/push. One mental model.
2. Separate “Import notebook” entry that always creates a new batch — clearer entry point, but a second intake path beside drop + paste.
3. Rasterize/OCR the PDF via the photo pipeline — poor fit; the PDF is already structured text.

**Picked: 1.**

## 6. User flow

```text
Batch grid: drop photos OR one Kindle notebook PDF
  → If book from header is new → brief fiction / non-fiction pick
  → Batch default_book_slug set
  → Grid shows:
       - one card per PDF section (multi-highlight)
       - one card per standalone note
  → Review / edit / approve / discard → push → books/<slug>.md
```

**Section card (review):** left panel labeled like “Kindle notebook · Introduction”; right side shared book/chapter; list of quotes (editable). Approve applies to the whole section card; each quote still writes its own `##` on push.

**Note card:** one standalone note; on push, note text is the quoted body under a `**Note:**` label (not an empty highlight with a margin note).

## 7. Input format (fixture shape)

Canonical shape: Amazon Kindle **notebook PDF** export for one book (example used in design: *The Skeptics' Guide to the Universe* notebook).

Observed structure:

- Header: title, `by Author, …`, optional Amazon preview link, annotation counts.
- Section headings (e.g. `Introduction`, `SECTION 1: …`).
- Highlight blocks: `Page <label> | Highlight (Yellow)` → multi-line quote → date (`Mon DD, YYYY`).
- Notes: `Note: <text>` (with date); treated as their own review cards.

Page labels may be arabic (`12`) or roman (`xiii`).

## 8. Architecture

```
BatchGrid dropzone (images + .pdf)
        │
        ▼
POST captures intake (multipart)
  ├─ images → photo captures + extraction queue (unchanged)
  └─ notebook PDF → KindleNotebookImporter (sync)
           ├─ parse PDF text
           ├─ resolve / create book (kind if new)
           ├─ dedupe vs books/<slug>.md
           └─ add_kindle captures (ready): one per section, one per note
        │
        ▼
ReviewEditor / push (existing paths; writer extended for page labels + note cards)
```

**Deep module:** a dedicated notebook importer/parser owns PDF text extraction, section/note splitting, book bootstrap orchestration helpers, and dedupe filtering. Routes and UI stay thin.

**No extraction queue** for PDFs: parse synchronously; captures start at `ready` (same as today’s single-paste Kindle).

## 9. Data model

### Captures

| PDF unit | Capture |
|----------|---------|
| Section of highlights | `source: kindle`, `chapter` = section title, `highlights` = quotes in order, `status: ready`, `book_slug` set, `page` usually unset at capture level |
| Standalone note | `source: kindle`, one highlight whose **text** is the note body; rendered specially as note card (see writer) |

### Per-highlight page label (**call**)

`Capture.page` is `int | None` and is shared by all highlights on a capture. A notebook section spans many pages (including roman numerals).

**Decision:** add an optional per-highlight page label (string, e.g. `"12"` or `"xiii"`) used by the markdown writer for that highlight’s `##` heading (`p.<label>`). Capture-level `page` remains for photos / single-paste. Exact field name left to the builder (`page_label` recommended).

### Note cards (**call**)

Render as:

```markdown
## · <chapter?> · <timestamp>

*Source: Kindle*

**Note:**

> <note body>

<!-- nt:highlight=<id> -->
```

Not: empty blockquote plus `**Note:**` as a margin-note trailer on an empty highlight.

Builder may mark note cards via convention (e.g. empty `chapter` + flag, or `highlight.note` sentinel vs text-only) as long as the rendered markdown matches the contract above and review UI can tell section vs note cards apart.

## 10. Book bootstrap

1. Parse title + author(s) from the PDF header.
2. Match an existing repo or pending book when `slugify(title)` already exists (reuse `BookCatalog.create` / list behavior — same slug returns existing).
3. If new: require user-chosen `Kind` (`fiction` | `non-fiction`) at import; create pending book with title/author/kind.
4. Set `batch.default_book_slug` to that slug; set each created capture’s `book_slug` accordingly.

## 11. Dedupe

At import, if `books/<slug>.md` exists, parse existing highlight bodies (reuse `parse_highlight_sections` / equivalent). Skip any incoming quote whose **normalized** text matches an existing highlight body. If every highlight in a section is skipped, omit that section capture. Same for notes (match on note body text).

Normalization (**call**): collapse whitespace; trim; case-sensitive compare is fine unless tests show Kindle reflow differences — builder may tighten.

Report skipped counts to the UI when useful (exact copy left to builder).

## 12. API / UI touchpoints

- Extend batch capture upload so multipart accepts PDF as well as PNG/JPEG ([`routes_captures.py`](../../../backend/src/note_taker/api/routes_captures.py), [`BatchGrid.tsx`](../../../frontend/src/screens/BatchGrid.tsx) `accept` + upload). Exact shape (same endpoint vs notebook field + `kind` form field) is left to the builder.
- Photos: unchanged (enqueue extraction).
- PDF: sync import → created kindle captures in the response / refreshed batch.
- Frontend: if book is new, show fiction/non-fiction picker before or as part of completing the import; show section/note thumbs in the grid; review editor already supports multi-highlight kindle captures — extend labels for notebook sections and note cards.
- Keep **Add Kindle highlight** paste path.

## 13. Constraints

- Local-only; no Amazon API.
- Append-only markdown + `<!-- nt:highlight=<id> -->` markers unchanged.
- Architecture rules: deep parser/importer; pull complexity downward out of routes/UI.
- Backend uses `pypdf` for PDF text extraction — pin via `uv` (see §14).
- Do not commit unstripped personal notebook PDFs with private content beyond a minimal synthetic fixture derived from the format.

## 14. Builder calls (settled after builder check)

| Call | Decision |
|------|----------|
| API shape | Same `POST /batches/{id}/captures` multipart. PDF files are detected by content-type / `.pdf` name. Form field `kind` (`fiction` \| `non-fiction`) required only when `slugify(title)` is not already in the catalog; otherwise ignored. If kind is missing and the book is new → `422 notebook_kind_required` with `{title, author}` so the UI can prompt and retry. |
| Mixed drop | Allowed: images follow the photo path; PDFs follow the notebook path in the same request. At most one PDF per request (`rejected` reason `too_many_notebooks` if more). |
| Page label | `Highlight.page_label: str \| None`; writer prefers it over `Capture.page` for the `p.…` heading token. |
| Note cards | `Capture.notebook_note: bool = False`. When true, `render_section` emits `**Note:**` then the highlight text as the blockquote (ignore `highlight.note`). |
| Default section | Highlights before any section heading go under chapter `"Highlights"`. |
| Dedupe normalize | ` " ".join(text.split())` then exact string compare against parsed highlight bodies (and note bodies for note cards). |
| Empty after dedupe | `created: []` with `skipped: N` in the upload result; UI shows that nothing new was imported. |
| PDF library | `pypdf` (text extraction); pin in backend `uv` deps. Synthetic fixture text (not the user’s full personal notebook) under `backend/tests/fixtures/`. |
| Slug/title | Use existing `slugify(title)`; `BookCatalog.create(title, author, kind)` for new books. |

## 15. Left open only as implementation detail

- Exact UI copy strings; grid thumb labels for section vs note.
- Whether `skipped` is top-level on the multipart response or per-file in `rejected`/`meta` — prefer top-level `skipped` + per-PDF `created` captures in the usual `created` list.

## 16. Success

Drop a Skeptics’-style notebook PDF into a batch → section + note cards appear → user sets kind if book is new → approve → `books/<slug>.md` has one `##` per new quote with `*Source: Kindle*`; notes appear under `**Note:**` with quoted body; re-dropping the same PDF skips quotes already in the file.

## 17. Decision log

| ID | Decision | Source |
|----|----------|--------|
| K1 | Input: Kindle notebook PDF only for this feature | user |
| K2 | My Clippings.txt is the **next** feature, not this one | user |
| K3 | Intake: drop on existing batch (same as photos) | user (approach 1) |
| K4 | Review: per section for highlights; per note for notes | user |
| K5 | Push: one `##` per quote (unchanged writer granularity) | user |
| K6 | Book from PDF header; kind picked at import when new | user |
| K7 | Dedupe: skip what’s already in the book file | user |
| K8 | Note push: note text as quoted body under `**Note:**` | user |
| K9 | Keep single-paste Add Kindle highlight | call |
| K10 | Per-highlight page label for headings (roman/arabic) | call |
| K11 | Sync parse; no extraction queue for PDF | call |
