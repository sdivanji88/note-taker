# Optional AI book summary — design

**Date:** 2026-11-28  
**Status:** Ready for user review of written spec  
**Context:** v1 capture → review → push is on `main`. Users reread `books/<slug>.md` outside the app. This feature adds an optional, local, grounded summary over one book’s notes so the reader can refresh themes before applying them at work or catch up after a long gap.

## 1. Goal

Let the user pick one book, select some or all of its notes, generate a structured summary with a configurable Ollama **text** model, edit or regenerate locally, then push one active summary section into that book’s markdown file.

**Jobs to be done**

- Refresh a book’s themes before applying them at work.
- Catch up after a long gap since last reading that book’s notes.

**Non-goals for this feature**

- Cross-book / multi-book synthesis.
- Chatty follow-up questions or a Q&A session with the model.
- Relying on the model’s world knowledge about the book or article.
- Cloud LLM providers.
- General in-app search or browsing beyond this selection UI.

## 2. Scope

### In scope

- Settings: enable Summaries (off by default) + configurable Ollama text/chat model (separate from the vision extractor model).
- Top-level **Summarize** entry; disabled when the toggle is off or no text model is configured, with a clear reason.
- Note pool for one book: highlight sections already in `books/<slug>.md` **plus** approved-but-unpushed captures for that book in open batches.
- Stepped wizard: pick book → select notes (all/clear) → generate → edit / regenerate → push.
- Local draft persistence in the app data dir (not the notes clone).
- Push into `books/<slug>.md` as a single active summary section (`<!-- nt:summary -->`), with confirm-to-replace if one already exists.
- If selected sources are still batch-only: block summary push until those highlights are pushed (offer to push them first; prefer one commit: highlights then summary).
- Grounded prompt: only provided notes; no follow-up question list; summary style as in §5.

### Out of scope (v1)

- Multi-book selection or combined summaries.
- Cloud APIs (Gemini, OpenAI, etc.).
- Automatic factuality checking of the model against the notes (user edit is the safety valve).
- Playwright e2e of live Ollama generate (manual smoke; optional `-m live` unit smoke only).
- Changing the batch capture / extraction queue design.

## 3. Approach

**Chosen: dedicated `SummaryService` module (Approach 1).**

Backend owns note-pool assembly, Ollama text calls, local draft store, markdown summary write/replace, and push orchestration invariants. Frontend owns the Settings fields and the Summarize wizard. Does **not** reuse the extraction queue or treat a summary as a capture/batch.

Rejected:

- **Thin prompt-over-files API** — leaks merge / replace / push-sources-first into the UI.
- **Reuse batch/capture machinery** — batches are photo/Kindle workflows with expiry; poor fit for recall-over-a-book.

## 4. Architecture

```
Settings (toggle + text model)
        │
        ▼
Summarize wizard (Electron/React)
        │  HTTP (token-guarded)
        ▼
SummaryService
  ├─ NotePool     — repo markdown sections ∪ approved batch captures (one slug)
  ├─ DraftStore   — local JSON draft under app data dir
  ├─ TextModel    — Ollama chat/generate with grounding + style prompt
  └─ Push path    — ensure source highlights in repo → write/replace summary section
        │
        ▼
MarkdownWriter + GitPublisher (existing; extend for summary marker)
```

**Gating:** Feature usable only when Summaries enabled **and** text model configured. API returns a clear disabled reason otherwise; UI disables the nav entry.

**Concurrency:** Summary may run while extraction is in progress. The note pool is a snapshot of current repo + approved captures; pending (unapproved) captures are excluded.

## 5. Summary style (output contract)

Target shape matches a strong grounded summary over the user’s own highlights (Permutation City example used as the style reference):

1. **Lede** — one short paragraph tracing the arc of the *selected* notes (not the whole published novel).
2. **Numbered thematic sections** — clusters that emerge from the selection; include page ranges when highlights carry page numbers (e.g. `pp. 5–49`). Section count is driven by the notes, not a fixed template of three.
3. **Bold-led bullets** under each section — concrete points from the selection. Connections the user wrote in margin notes (e.g. to transformers) stay; the model must not invent new outside links or Q&A.
4. **No follow-up question block** — tensions or open questions appear only as bullets *inside* sections when the selected notes themselves raise them.

Prompt must instruct: use only the provided note texts; do not use outside knowledge of the work; do not append suggested follow-up questions.

## 6. User flow

1. Enable Summaries in Settings; set Ollama text model (e.g. `llama3.2`).
2. Open **Summarize** → pick one book that has ≥1 note (repo and/or approved-in-batch).
3. Checklist of notes with source badge (`In repo` / `In batch`); Select all / Clear; **Generate**.
4. Local draft shown as editable markdown in the target style. **Regenerate** replaces the body (confirm if the user has edited). **Push** runs the push rules in §7.
5. On successful push, delete the local draft; book file has exactly one active summary section.

**UI layout:** Stepped wizard (three screens), consistent with batch → grid → review. Not a split-pane tool layout.

## 7. Data & push rules

### Selectable note

- Stable id, book slug, snippet/title for the checklist, full text for the prompt, optional page number, source: `repo` | `batch` (batch notes also carry batch/capture ids needed to push them).

### Local draft (app data dir)

- `book_slug`, `selected_note_ids[]`, `body` (markdown), `model`, `created_at` / `updated_at`. One draft per book slug (regenerate/edit overwrite that draft). Deleted after successful push.

### Repo section

- Fixed heading `## Summary` plus body, terminated by `<!-- nt:summary -->`.
- Distinct from `<!-- nt:highlight=<id> -->`.
- **At most one** summary section per book file. Push after a prior summary requires explicit confirm to replace (find marker → replace block). Idempotent retries skip or no-op when content already matches.

### Push orchestration

- If any selected note is still `batch`-only: refuse summary-only push; offer “Push N highlights, then summary” (prefer **one** git commit).
- Dirty clone / wrong branch / not cloned: same refusal behavior as today’s highlight push.
- Photos are never committed. Summary text only.

## 8. Errors & edge cases

| Situation | Behavior |
|-----------|----------|
| Toggle off or no text model | Summarize entry disabled; API disabled reason |
| Ollama down / timeout / bad model | Keep existing draft; show error; allow retry |
| Empty selection | Generate disabled |
| Regenerate after edits | Confirm replace |
| Unpushed selected batch notes | Push-sources-first flow (§7) |
| Existing `<!-- nt:summary -->` | Confirm replace |
| Zero notes for a book | Book omitted from step 1 |
| Extraction running | Allowed; snapshot excludes pending captures |

## 9. Testing

### Backend (default suite; no live Ollama)

- Note pool merge and empty-book omission.
- Draft create / edit / regenerate / discard; feature gate.
- Markdown append + replace-with-confirm; idempotent marker.
- Push orchestration: block when sources unpushed; sources-then-summary; dirty/not-cloned parity with existing push.
- Prompt contract: fixture notes → prompt contains only those texts + style/grounding instructions (no follow-up-question ask).

### Frontend (vitest)

- Settings toggle + text model; disabled Summarize entry.
- Wizard navigation; regenerate confirm; push modals (sources first / replace).

### Live / manual

- Optional `-m live` smoke against a real Ollama text model (deselected by default).
- Manual smoke of generate → edit → push in the app.
- No Playwright requirement for live generate in v1.
- No automated “literary quality” scoring.

## 10. Product doc impact

When implemented, update:

- `docs/PRODUCT.md` — this feature is in scope; soften “search/tagging/browsing out of scope” to allow this selection UI only.
- `docs/ARCHITECTURE.md` — `SummaryService`, draft store, summary marker, Settings text model.
- `feature_list.json`, session handoff / progress as usual for DoD.

## 11. Decision log

| Decision | Choice | Why |
|----------|--------|-----|
| Jobs | Refresh themes + catch up after gap | User priority; not cross-book synthesis |
| Selection | One book; highlights within it (all shortcut) | Keeps push target = one `books/<slug>.md` |
| Note sources | Repo ∪ approved-in-batch | Catch-up can include latest session before push |
| Persistence | Local draft; push on approve | Review/edit/regenerate without polluting git |
| Replace policy | One active summary; confirm replace | Avoid summary history noise in the book file |
| Model | Separate Ollama text model in Settings | Vision model ≠ good summarizer; stay local |
| Optional | Settings toggle off by default + require configured model | Explicit opt-in |
| UI | Top-level stepped wizard | Matches existing screen rhythm |
| Unpushed sources | Push highlights first (prefer one commit) | Book file stays self-consistent |
| Output style | Lede + numbered sections + bold bullets; no Q&A | Matches user’s Gemini-over-notes example; stays grounded |
| Architecture | Dedicated `SummaryService` | Deep module; invariants not leaked to UI |
