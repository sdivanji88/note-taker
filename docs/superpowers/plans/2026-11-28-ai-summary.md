# Optional AI Book Summary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Optional, Settings-gated Summarize wizard that builds a grounded Ollama text summary over one book’s notes (repo ∪ approved-in-batch), lets the user edit/regenerate a local draft, and pushes one `## Summary` section into `books/<slug>.md`.

**Architecture:** A deep `SummaryService` owns note-pool assembly, prompt + Ollama text calls, local draft JSON, markdown summary upsert, and push orchestration (including push-sources-first under the existing push lock). FastAPI routes expose it; Electron adds Settings fields and a three-step Summarize screen. Does not reuse the extraction queue or batch review flow.

**Tech Stack:** Existing note-taker stack — Python 3.12 / FastAPI / Pydantic / httpx / pytest; Electron + React + TypeScript / vitest; local Ollama text model (separate from vision).

**Spec:** `docs/superpowers/specs/2026-11-28-ai-summary-design.md` (source of truth for intent and decisions).

## Global Constraints

- macOS only; fully local (Ollama + git remotes only).
- Summaries **off by default**; require Settings toggle **and** non-empty text model.
- One book per summary; selection = highlights in that book only.
- Note pool = `books/<slug>.md` highlight sections ∪ approved (not yet pushed) captures for that slug.
- Grounding: prompt uses only selected note texts; no outside book knowledge; no follow-up Q&A block.
- Output style: lede + numbered thematic sections (page ranges when available) + bold-led bullets.
- Local draft under app data dir (`summaries/<slug>.json`); one draft per slug; deleted after successful push.
- Repo: exactly one `## Summary` … `<!-- nt:summary -->` block per book file; replace only when `replace=true`.
- Unpushed selected batch notes: refuse unless `push_sources=true`; then append those highlights + upsert summary in **one** commit.
- Share `push_service._PUSH_LOCK` for any git write path. Never `git reset --hard`. Photos never committed.
- Default tests must not call live Ollama; optional `-m live` smoke only.
- IDs are ULID strings. Atomic JSON writes via existing `jsonio`.

## Review Focus

1. **Repo note parsing** — forged markers inside blockquotes must not create fake selectable notes; only line-anchored `<!-- nt:highlight=… -->` count (same rule as writer).
2. **Summary replace** — must not corrupt preceding highlight sections or frontmatter; CRLF files stay intact for non-summary bytes where practical (prefer: normalize only the replaced span, or rewrite UTF-8 with LF for the whole file after replace — pick rewrite-with-LF for the summary upsert and document it; highlights append path stays append-only).
3. **Push-sources-first** — markers keep highlight append idempotent; batch captures flip to `pushed` only for the ones written; summary draft deleted only after commit succeeds.
4. **Feature gate** — every `/summaries/*` route (except none) returns the same disabled error when toggle off or model blank.
5. **Prompt contract** — fixture notes appear verbatim in the prompt; forbidden phrases include asking for follow-up questions.

## File Structure

```
backend/src/note_taker/
  models.py                 # + SummarySettings, SelectableNote, SummaryDraft, …
  paths.py                  # + summaries_dir / summary_draft_file(slug)
  summary_draft_store.py    # load/save/delete draft JSON
  summary_notes.py          # parse book file + merge approved batch notes
  summary_prompt.py         # STYLE + build_prompt(notes, book_title)
  summary_ollama.py         # OllamaTextClient.generate(prompt) → str
  markdown_writer.py        # + render_summary_section, upsert_summary, has_summary
  summary_service.py        # gate, list books/notes, generate, edit, push
  push_service.py           # export push_lock (alias of _PUSH_LOCK) for shared use
  api/deps.py               # Services.summaries
  api/routes_summaries.py   # HTTP API
  api/app.py                # include router + wire SummaryService

backend/tests/
  test_summary_*.py         # one file per module above as listed in tasks

frontend/src/
  api/types.ts, client.ts   # summary types + methods
  screens/settingsForm.ts, Settings.tsx
  screens/Summarize.tsx     # wizard
  App.tsx, screens/BatchList.tsx
  tests/Summarize.test.tsx, Settings*.test updates
```

---

### Task 1: Summary settings fields

**Files:**
- Modify: `backend/src/note_taker/models.py`
- Modify: `backend/tests/test_settings_store.py`
- Modify: `backend/src/note_taker/api/routes_settings.py` (validate non-blank model only when enabled is optional — allow empty model when disabled; if enabled and model blank, 422)

**Interfaces:**
- Produces: `class SummarySettings(BaseModel): enabled: bool = False; model: str = ""` on `Settings.summaries: SummarySettings`
- Consumes: existing `SettingsStore` round-trip

- [ ] **Step 1: Write the failing test**

```python
# in test_settings_store.py
def test_summary_settings_default_off(data_paths):
    s = SettingsStore(data_paths).load()
    assert s.summaries.enabled is False
    assert s.summaries.model == ""

def test_summary_settings_round_trip(data_paths):
    store = SettingsStore(data_paths)
    s = store.load()
    s.summaries.enabled = True
    s.summaries.model = "llama3.2"
    store.save(s)
    loaded = SettingsStore(data_paths).load()
    assert loaded.summaries.enabled is True
    assert loaded.summaries.model == "llama3.2"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `(cd backend && uv run pytest -q tests/test_settings_store.py::test_summary_settings_default_off tests/test_settings_store.py::test_summary_settings_round_trip)`  
Expected: FAIL (`summaries` missing)

- [ ] **Step 3: Minimal implementation**

```python
# models.py
class SummarySettings(BaseModel):
    enabled: bool = False
    model: str = ""

class Settings(BaseModel):
    notes_repo: NotesRepoSettings = Field(default_factory=NotesRepoSettings)
    extractor: ExtractorSettings = Field(default_factory=ExtractorSettings)
    batches: BatchSettings = Field(default_factory=BatchSettings)
    summaries: SummarySettings = Field(default_factory=SummarySettings)
```

In `routes_settings._validate`, if `s.summaries.enabled` and not `s.summaries.model.strip()`: append problem `summaries.model` must be set when summaries are enabled. Strip `summaries.model` whitespace in a model_validator or in `_validate` by mutating before save (follow notes_repo strip pattern).

- [ ] **Step 4: Run tests**

Run: `(cd backend && uv run pytest -q tests/test_settings_store.py tests/test_api_settings.py)`  
Expected: PASS (add a small API test if settings API tests assert exact Settings shape)

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/models.py backend/src/note_taker/api/routes_settings.py backend/tests/test_settings_store.py
git commit -m "feat(settings): add optional summaries toggle and text model"
```

---

### Task 2: Draft store + paths

**Files:**
- Modify: `backend/src/note_taker/paths.py`
- Create: `backend/src/note_taker/summary_draft_store.py`
- Create: `backend/tests/test_summary_draft_store.py`
- Modify: `backend/src/note_taker/models.py` (add `SummaryDraft`)

**Interfaces:**
- Produces:
  - `DataPaths.summaries_dir` → `root/summaries`
  - `DataPaths.summary_draft_file(slug: str) -> Path`
  - `class SummaryDraft(BaseModel): book_slug: str; selected_note_ids: list[str]; body: str; model: str; created_at: datetime; updated_at: datetime`
  - `class SummaryDraftStore:` `get(slug) -> SummaryDraft | None`, `put(draft: SummaryDraft) -> SummaryDraft`, `delete(slug) -> None`

- [ ] **Step 1: Failing tests**

```python
from datetime import datetime, timezone
from note_taker.models import SummaryDraft
from note_taker.summary_draft_store import SummaryDraftStore

UTC = timezone.utc

def test_draft_round_trip(data_paths):
    store = SummaryDraftStore(data_paths)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    d = SummaryDraft(
        book_slug="lantern-crossing",
        selected_note_ids=["01A", "01B"],
        body="## Themes\n…",
        model="llama3.2",
        created_at=now,
        updated_at=now,
    )
    store.put(d)
    assert store.get("lantern-crossing") == d

def test_draft_delete(data_paths):
    store = SummaryDraftStore(data_paths)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    store.put(SummaryDraft(
        book_slug="x", selected_note_ids=[], body="a", model="m",
        created_at=now, updated_at=now,
    ))
    store.delete("x")
    assert store.get("x") is None

def test_draft_get_missing(data_paths):
    assert SummaryDraftStore(data_paths).get("missing") is None
```

- [ ] **Step 2: Run — expect FAIL**

Run: `(cd backend && uv run pytest -q tests/test_summary_draft_store.py)`

- [ ] **Step 3: Implement**

```python
# paths.py additions
@property
def summaries_dir(self) -> Path:
    return self.root / "summaries"

def summary_draft_file(self, slug: str) -> Path:
    # slug is already app-controlled; keep filename = slug + .json
    return self.summaries_dir / f"{slug}.json"

# summary_draft_store.py
from note_taker.jsonio import read_json, write_json
from note_taker.models import SummaryDraft
from note_taker.paths import DataPaths

class SummaryDraftStore:
    def __init__(self, paths: DataPaths):
        self._paths = paths

    def get(self, slug: str) -> SummaryDraft | None:
        path = self._paths.summary_draft_file(slug)
        if not path.exists():
            return None
        return SummaryDraft.model_validate(read_json(path))

    def put(self, draft: SummaryDraft) -> SummaryDraft:
        self._paths.summaries_dir.mkdir(parents=True, exist_ok=True)
        write_json(self._paths.summary_draft_file(draft.book_slug), draft.model_dump(mode="json"))
        return draft

    def delete(self, slug: str) -> None:
        path = self._paths.summary_draft_file(slug)
        path.unlink(missing_ok=True)
```

- [ ] **Step 4: Run — expect PASS**

Run: `(cd backend && uv run pytest -q tests/test_summary_draft_store.py)`

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/paths.py backend/src/note_taker/models.py \
  backend/src/note_taker/summary_draft_store.py backend/tests/test_summary_draft_store.py
git commit -m "feat(summaries): local draft store under data dir"
```

---

### Task 3: Note pool (parse repo + merge approved batch)

**Files:**
- Create: `backend/src/note_taker/summary_notes.py`
- Create: `backend/tests/test_summary_notes.py`
- Modify: `backend/src/note_taker/models.py` (add `NoteSource`, `SelectableNote`, `SummarizableBook`)

**Interfaces:**
- Produces:
```python
class NoteSource(StrEnum):
    repo = "repo"
    batch = "batch"

class SelectableNote(BaseModel):
    id: str                    # highlight id
    book_slug: str
    title: str                 # short checklist label
    text: str                  # full text for prompt (highlight + optional note)
    page: int | None = None
    source: NoteSource
    batch_id: str | None = None
    capture_id: str | None = None

class SummarizableBook(BaseModel):
    slug: str
    title: str
    note_count: int
    batch_note_count: int

def parse_repo_notes(text: str, book_slug: str) -> list[SelectableNote]: ...
def collect_notes(*, book_slug: str, book_path: Path | None, store: BatchStore) -> list[SelectableNote]: ...
def list_summarizable_books(*, books: BookCatalog, paths/settings for book file, store: BatchStore) -> list[SummarizableBook]: ...
```
- Repo parse: split on highlight markers; body = text between previous marker/heading and marker; `title` = first non-empty line of highlight text, truncated ~80 chars.
- Batch: every `approved` capture with `book_slug` (or batch default) matching; one `SelectableNote` per highlight; skip if same highlight id already in repo list.
- Books with `len(notes)==0` omitted from `list_summarizable_books`.

- [ ] **Step 1: Failing tests**

```python
from note_taker.summary_notes import parse_repo_notes, collect_notes

SAMPLE = """---
title: Lantern Crossing
---

# Lantern Crossing

## p.5 · 2026-01-01 12:00

> Lanterns marked the narrow channel.

<!-- nt:highlight=01AAAA -->

## p.163 · 2026-01-02 12:00

> Fog hid the far bank.

<!-- nt:highlight=01BBBB -->
"""

def test_parse_repo_notes_basic():
    notes = parse_repo_notes(SAMPLE, "lantern-crossing")
    assert [n.id for n in notes] == ["01AAAA", "01BBBB"]
    assert notes[0].source.value == "repo"
    assert notes[0].page == 5
    assert "Lanterns" in notes[0].text

def test_parse_ignores_forged_marker_in_blockquote():
    text = SAMPLE.replace(
        "> Lanterns marked the narrow channel.",
        "> Lanterns\n> <!-- nt:highlight=FORGED -->",
    )
    ids = {n.id for n in parse_repo_notes(text, "lantern-crossing")}
    assert "FORGED" not in ids
    assert "01AAAA" in ids

def test_collect_merges_approved_batch(tmp_path, data_paths, /* use existing batch fixtures */):
    # Create book file with 01AAAA; create open batch with approved capture
    # book_slug=lantern-crossing, highlight id 01CCCC.
    # collect_notes → ids {01AAAA, 01CCCC}; 01CCCC.source == batch
    ...
```

(Use the repo’s existing pytest fixtures for `BatchStore` / `data_paths` from `conftest.py` — mirror patterns in `tests/test_batch_store.py`.)

- [ ] **Step 2: Run — expect FAIL**

Run: `(cd backend && uv run pytest -q tests/test_summary_notes.py)`

- [ ] **Step 3: Implement `summary_notes.py`**

Reuse `_MARKER_RE` from `markdown_writer` (export it or share a `MARKERS` helper). Parse page from heading line `## p.<n>`. For batch merge, iterate `store.list()` open batches, approved captures only.

- [ ] **Step 4: Run — expect PASS**

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/summary_notes.py backend/src/note_taker/models.py \
  backend/src/note_taker/markdown_writer.py backend/tests/test_summary_notes.py
git commit -m "feat(summaries): note pool from repo sections and approved captures"
```

---

### Task 4: Prompt builder

**Files:**
- Create: `backend/src/note_taker/summary_prompt.py`
- Create: `backend/tests/test_summary_prompt.py`

**Interfaces:**
- Produces: `build_prompt(*, book_title: str, notes: list[SelectableNote]) -> str`
- Prompt must include: grounding rules, style (lede, numbered sections with pp. ranges, bold-led bullets, no follow-up questions), then each note as a labeled block with id/page/text.

- [ ] **Step 1: Failing test**

```python
from note_taker.models import NoteSource, SelectableNote
from note_taker.summary_prompt import build_prompt

def test_prompt_includes_notes_and_forbids_followups():
    notes = [
        SelectableNote(
            id="01A", book_slug="pc", title="Lanterns", text="Lanterns marked the narrow channel.",
            page=5, source=NoteSource.repo,
        )
    ]
    prompt = build_prompt(book_title="Lantern Crossing", notes=notes)
    assert "Lanterns marked the narrow channel." in prompt
    assert "Lantern Crossing" in prompt
    assert "follow-up" in prompt.lower() or "follow up" in prompt.lower()
    # Instruction should forbid them:
    assert "do not" in prompt.lower()
    assert "only" in prompt.lower() and "provided" in prompt.lower()
```

- [ ] **Step 2: Run — expect FAIL**

- [ ] **Step 3: Implement**

```python
STYLE = """You summarize the user's personal reading notes for one book.
Use ONLY the note texts provided below. Do not use outside knowledge of the book or author.
Do not invent facts, page numbers, or connections that are not in the notes.
Do not append follow-up questions or suggested questions for the user.

Output markdown with:
1. One short opening paragraph (lede) tracing the arc of THESE notes.
2. Numbered thematic sections. When notes have page numbers, include ranges like (pp. 5–49).
3. Under each section, bullet points that start with a short bold lead-in.
Open tensions appear only as bullets inside sections when the notes themselves raise them.
"""

def build_prompt(*, book_title: str, notes: list[SelectableNote]) -> str:
    blocks = []
    for i, n in enumerate(notes, 1):
        page = f"page {n.page}" if n.page is not None else "page unknown"
        blocks.append(f"### Note {i} (id={n.id}, {page})\n{n.text.strip()}")
    return STYLE + f"\nBook title: {book_title}\n\n" + "\n\n".join(blocks)
```

- [ ] **Step 4: Run — expect PASS**

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/summary_prompt.py backend/tests/test_summary_prompt.py
git commit -m "feat(summaries): grounded summary prompt builder"
```

---

### Task 5: Ollama text client

**Files:**
- Create: `backend/src/note_taker/summary_ollama.py`
- Create: `backend/tests/test_summary_ollama.py`

**Interfaces:**
- Produces:
```python
class SummaryModelError(Exception): ...

class OllamaTextClient:
    def __init__(self, base_url: str, model: str, timeout_s: float = 180): ...
    def generate(self, prompt: str) -> str: ...
```
- POST `{base_url}/api/chat` with `stream: false`, `messages: [{role:user, content: prompt}]`, `options: {temperature: 0}`. Return `message.content` strip. Map httpx errors → `SummaryModelError` with readable detail.
- Tests use `respx` (already a dep) to mock Ollama — no live calls in default suite.
- Optional: `pytest.mark.live` smoke that skips unless `NOTE_TAKER_SUMMARY_MODEL` set.

- [ ] **Step 1: Failing tests with respx**

```python
import respx
import httpx
from note_taker.summary_ollama import OllamaTextClient, SummaryModelError

@respx.mock
def test_generate_returns_content():
    respx.post("http://ollama.test/api/chat").mock(
        return_value=httpx.Response(200, json={
            "message": {"role": "assistant", "content": "## Themes\nHello"}
        })
    )
    client = OllamaTextClient("http://ollama.test", "llama3.2")
    assert client.generate("prompt") == "## Themes\nHello"

@respx.mock
def test_generate_unreachable():
    respx.post("http://ollama.test/api/chat").mock(side_effect=httpx.ConnectError("nope"))
    client = OllamaTextClient("http://ollama.test", "llama3.2")
    try:
        client.generate("x")
        assert False, "expected error"
    except SummaryModelError as e:
        assert "ollama" in str(e).lower() or "reach" in str(e).lower()
```

- [ ] **Step 2: Run — expect FAIL**

- [ ] **Step 3: Implement `summary_ollama.py`** (mirror timeout patterns from `extractors/ollama.py`)

- [ ] **Step 4: Run — expect PASS**

- [ ] **Step 5: Commit**

```bash
git add backend/src/note_taker/summary_ollama.py backend/tests/test_summary_ollama.py
git commit -m "feat(summaries): Ollama text client for summary generation"
```

---

### Task 6: Markdown summary upsert

**Files:**
- Modify: `backend/src/note_taker/markdown_writer.py`
- Modify: `backend/tests/test_markdown_writer.py` (or `test_markdown_summary.py`)

**Interfaces:**
- Produces:
```python
SUMMARY_MARKER = "<!-- nt:summary -->"
SUMMARY_HEADING = "## Summary"

def has_summary(text: str) -> bool: ...
def render_summary_section(body: str) -> str:
    # Ensure body does not itself contain SUMMARY_MARKER lines; strip if present.
    # Return "## Summary\n\n" + body.strip() + "\n\n<!-- nt:summary -->\n"

def upsert_summary(path: Path, book: Book, body: str, *, replace: bool) -> str:
    """Write or replace the summary section. Returns 'created' | 'replaced' | 'unchanged'.
    If has_summary and not replace → raise SummaryExistsError.
    If file missing → create via render_new_file then append summary.
    Replacement: rewrite whole file as UTF-8 LF (document this exception to append-only).
    """
```

- [ ] **Step 1: Failing tests**

```python
def test_upsert_creates_summary(tmp_path):
    p = tmp_path / "books" / "pc.md"
    assert upsert_summary(p, BOOK, "Lede.\n\n### 1. Themes\n\n- **A:** b", replace=False) == "created"
    text = p.read_text()
    assert "## Summary" in text
    assert "<!-- nt:summary -->" in text

def test_upsert_refuses_without_replace(tmp_path):
    p = tmp_path / "pc.md"
    upsert_summary(p, BOOK, "one", replace=False)
    with pytest.raises(SummaryExistsError):
        upsert_summary(p, BOOK, "two", replace=False)

def test_upsert_replace(tmp_path):
    p = tmp_path / "pc.md"
    upsert_summary(p, BOOK, "one", replace=False)
    assert upsert_summary(p, BOOK, "two", replace=True) == "replaced"
    assert p.read_text().count("<!-- nt:summary -->") == 1
    assert "two" in p.read_text() and "one" not in p.read_text()

def test_upsert_preserves_highlight_markers(tmp_path):
    # append_highlights first, then upsert summary; both markers remain
    ...
```

- [ ] **Step 2–4: Implement + pass + commit**

```bash
git commit -m "feat(summaries): upsert ## Summary section with nt:summary marker"
```

---

### Task 7: SummaryService — list, generate, edit, gate

**Files:**
- Create: `backend/src/note_taker/summary_service.py`
- Create: `backend/tests/test_summary_service.py`
- Modify: `backend/src/note_taker/push_service.py` — `push_lock = _PUSH_LOCK` export for Task 8

**Interfaces:**
```python
class SummaryDisabled(Exception):
    def __init__(self, reason: str): ...

class SummaryService:
    def __init__(self, paths, settings_store, store, books, git_factory, drafts, text_client_factory, now, tz): ...

    def require_enabled(self) -> None:
        s = self._settings()
        if not s.summaries.enabled:
            raise SummaryDisabled("Summaries are off. Enable them in Settings.")
        if not s.summaries.model.strip():
            raise SummaryDisabled("Set an Ollama text model in Settings.")

    def status(self) -> dict:  # {enabled, model, disabled_reason: str | None}

    def list_books(self) -> list[SummarizableBook]: ...
    def list_notes(self, slug: str) -> list[SelectableNote]: ...
    def get_draft(self, slug: str) -> SummaryDraft | None: ...

    def generate(self, slug: str, note_ids: list[str]) -> SummaryDraft:
        # require_enabled; resolve notes; call text client; put draft; on model error keep old draft

    def update_draft(self, slug: str, body: str) -> SummaryDraft: ...
    def regenerate(self, slug: str) -> SummaryDraft:
        # uses draft.selected_note_ids again
```

Text client factory: `Callable[[], OllamaTextClient]` reading current settings (`base_url` from `extractor.ollama.base_url`, model from `summaries.model`, timeout from `extractor.timeout_s`) so Settings changes apply without restart.

- [ ] **Step 1: Tests with fake text client**

```python
class FakeText:
    def __init__(self, text="SUMMARY"): self.text = text; self.calls = []
    def generate(self, prompt): self.calls.append(prompt); return self.text

def test_generate_gated_when_disabled(...):
    # summaries.enabled False → SummaryDisabled

def test_generate_writes_draft(...):
    # enable + model; fake returns "BODY"; draft.body == "BODY"; fake.calls[0] contains note text

def test_generate_failure_keeps_previous_draft(...):
    # existing draft; fake raises SummaryModelError; get_draft still old body
```

- [ ] **Step 2–4: Implement + pass + commit**

```bash
git commit -m "feat(summaries): SummaryService generate and edit with feature gate"
```

---

### Task 8: SummaryService.push

**Files:**
- Modify: `backend/src/note_taker/summary_service.py`
- Modify: `backend/tests/test_summary_service_push.py` (new)
- Reuse patterns from `tests/push_helpers.py` / `test_push_service.py` (bare remote)

**Interfaces:**
```python
@dataclass
class SummaryPushResult:
    commit_sha: str
    files_changed: list[str]
    highlights_written: int
    summary: str  # 'created' | 'replaced' | 'unchanged'

class SummaryNeeds(Exception):
    """code: needs_replace | needs_source_push | plus PushError codes"""
    def __init__(self, code: str, message: str, *, batch_note_count: int = 0): ...

def push(self, slug: str, *, replace: bool = False, push_sources: bool = False) -> SummaryPushResult:
```

Logic under `with push_lock:`:
1. `require_enabled`; load draft; resolve selected notes (re-validate still present).
2. If any selected `source==batch` and not `push_sources` → `SummaryNeeds("needs_source_push", …, batch_note_count=N)`.
3. If book file `has_summary` and not `replace` → `SummaryNeeds("needs_replace", …)`.
4. Same repo checks as `PushService._check_repo` (dirty / not cloned / branch / remote) — call shared helper or duplicate carefully; prefer extracting `_check_repo` usage by instantiating checks the same way tests already cover for push.
5. For batch notes: `append_highlights` per book groups; mark those captures `pushed` (same bookkeeping spirit as PushService; if a capture’s other highlights weren’t selected, still only mark capture pushed when **all** its highlights are either selected-and-written or already in repo markers — simplest v1 rule: mark capture pushed only if every highlight id on that capture is now in the file markers after append).
6. `upsert_summary(..., replace=replace)`.
7. `git.add` books paths, `commit` message like `notes: summary for <title>` (+ highlight count if any), `push`.
8. On success `drafts.delete(slug)`.

- [ ] **Step 1: Integration-style tests with bare remote** (copy env setup from `push_helpers.py`)

```python
def test_push_summary_only_when_all_repo(...): ...
def test_push_blocks_when_batch_sources(...): ...
def test_push_sources_then_summary_one_commit(...): ...
def test_push_replace_requires_flag(...): ...
def test_push_dirty_repo(...): ...
```

- [ ] **Step 2–4: Implement + pass + commit**

```bash
git commit -m "feat(summaries): push summary with optional source highlights in one commit"
```

---

### Task 9: HTTP API + app wiring

**Files:**
- Create: `backend/src/note_taker/api/routes_summaries.py`
- Modify: `backend/src/note_taker/api/deps.py`, `api/app.py`
- Create: `backend/tests/test_api_summaries.py`

**Endpoints:**

| Method | Path | Body / query | Result |
|--------|------|--------------|--------|
| GET | `/summaries/status` | | `{enabled, model, disabled_reason}` |
| GET | `/summaries/books` | | `SummarizableBook[]` |
| GET | `/summaries/books/{slug}/notes` | | `SelectableNote[]` |
| GET | `/summaries/books/{slug}/draft` | | draft or 404 |
| POST | `/summaries/books/{slug}/generate` | `{note_ids: string[]}` | draft |
| PUT | `/summaries/books/{slug}/draft` | `{body: string}` | draft |
| POST | `/summaries/books/{slug}/regenerate` | | draft |
| POST | `/summaries/books/{slug}/push` | `{replace?: bool, push_sources?: bool}` | SummaryPushResult |

Map `SummaryDisabled` → 403 `{code: "summaries_disabled", message}`.  
Map `SummaryNeeds` → 409 `{code: needs_replace|needs_source_push, message}`.  
Map `SummaryModelError` → 502 `{code: "summary_model_failed", message}`.  
Map push/git errors like batch push routes.

Wire `SummaryService` in `_build_services`; add `summaries: SummaryService` on `Services`.

- [ ] **Step 1: API tests via existing `client` fixture**

```python
def test_status_disabled_by_default(client):
    r = client.get("/summaries/status")
    assert r.status_code == 200
    assert r.json()["enabled"] is False
    assert r.json()["disabled_reason"]

def test_generate_forbidden_when_disabled(client):
    r = client.post("/summaries/books/x/generate", json={"note_ids": []})
    assert r.status_code == 403
```

(Plus happy-path with settings enabled + FakeText injected via app factory override — follow how extractor fakes are injected in `conftest.py` / `app.py`.)

- [ ] **Step 2–4: Implement + pass + commit**

```bash
git commit -m "feat(summaries): HTTP API for summarize wizard"
```

---

### Task 10: Frontend Settings + types/client

**Files:**
- Modify: `frontend/src/api/types.ts`, `frontend/src/api/client.ts`
- Modify: `frontend/src/screens/settingsForm.ts`, `Settings.tsx`
- Modify: `frontend/tests/` settings-related tests

**Interfaces:**
- `Settings.summaries: { enabled: boolean; model: string }`
- Client methods matching Task 9 paths
- Form fields: `summaries_enabled`, `summary_model`; validate model required when enabled

- [ ] **Step 1: Vitest — form round-trip and field visible**

```tsx
// assert Settings renders "Book summaries" checkbox and "Summary model" input
// assert toSettings sets summaries.enabled / model
```

- [ ] **Step 2–4: Implement + `npx vitest run` pass + commit**

```bash
git commit -m "feat(ui): settings for summaries toggle and text model"
```

---

### Task 11: Summarize wizard UI

**Files:**
- Create: `frontend/src/screens/Summarize.tsx`
- Modify: `frontend/src/App.tsx` (route `summarize`)
- Modify: `frontend/src/screens/BatchList.tsx` (Summarize button; disabled + reason from `getSummaryStatus`)
- Create: `frontend/tests/Summarize.test.tsx`
- Update: `frontend/tests/helpers.tsx` fake client stubs

**UI (stepped wizard per spec):**
1. List summarizable books (or empty state).
2. Checklist of notes with `In repo` / `In batch` badges; Select all / Clear; Generate.
3. Editable textarea of draft; Regenerate (confirm if dirty); Push — on 409 `needs_source_push` show confirm to retry with `push_sources: true`; on `needs_replace` confirm `replace: true`.

- [ ] **Step 1: Vitest flows with fake client**

```tsx
it('disables Summarize entry when status.disabled_reason set', …)
it('walks book → notes → draft', …)
it('offers push_sources confirm on 409 needs_source_push', …)
```

- [ ] **Step 2–4: Implement + vitest pass + commit**

```bash
git commit -m "feat(ui): Summarize wizard for grounded book summaries"
```

---

### Task 12: Docs, feature inventory, handoff

**Files:**
- Modify: `docs/PRODUCT.md`, `docs/ARCHITECTURE.md`
- Modify: `feature_list.json` (new feature `pass` with evidence once gates green — or `todo` until verified)
- Modify: `session-handoff.md`, append `claude-progress.md`
- Update design spec status → `Approved / implemented` only after gates pass; during this task set plan complete notes

- [ ] **Step 1: Run hard gates**

```bash
bash scripts/test.sh
bash scripts/integration.sh
bash scripts/architecture-review.sh
```

Expected: exit 0 (fix architecture findings if any from new modules — deep module boundaries).

- [ ] **Step 2: Soft gates (report)**

```bash
bash scripts/lint.sh
bash scripts/code-review.sh
```

- [ ] **Step 3: Update docs + feature_list evidence**

PRODUCT: add job + in-scope bullet; narrow “browsing out of scope” to allow Summarize selection only.  
ARCHITECTURE: SummaryService, draft dir, `<!-- nt:summary -->`, Settings.summaries.

- [ ] **Step 4: Commit**

```bash
git commit -m "docs: record optional AI summary feature"
```

---

## Self-review (plan vs spec)

| Spec requirement | Task |
|------------------|------|
| Settings toggle off + text model | 1, 10 |
| Gate API + UI | 7, 9, 11 |
| Note pool repo ∪ approved batch | 3 |
| One book; select notes / all | 3, 7, 11 |
| Grounded prompt + Gemini-like style | 4 |
| Ollama text client | 5 |
| Local draft edit/regenerate | 2, 7 |
| `## Summary` + `<!-- nt:summary -->` replace confirm | 6, 8 |
| Push sources first, one commit | 8 |
| Share push lock / dirty clone parity | 8 |
| Wizard UI | 11 |
| Tests without live Ollama | 5, 7, 8, 9 |
| PRODUCT/ARCHITECTURE | 12 |

No TBD placeholders. Types aligned: `SelectableNote`, `SummaryDraft`, `SummaryPushResult`, `SummaryNeeds` codes used consistently across Tasks 3–11.
