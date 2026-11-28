"""Publish a local summary draft into the notes repo (and optional source highlights)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import tzinfo
from pathlib import Path

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog, BookNotFound
from note_taker.git_publisher import GitPublisher
from note_taker.markdown_writer import (
    append_highlights,
    existing_marker_ids,
    has_summary,
    upsert_summary,
)
from note_taker.models import Capture, CaptureStatus, Highlight, NoteSource, SelectableNote
from note_taker.push_service import (
    check_repo,
    push_lock,
    rollback_failed_push,
)
from note_taker.settings_store import SettingsStore
from note_taker.summary_draft_store import SummaryDraftStore
from note_taker.summary_notes import collect_notes

log = logging.getLogger(__name__)


class SummaryDisabled(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class SummaryNeeds(Exception):
    """User confirmation needed, or a push precondition failed.

    code: needs_replace | needs_source_push | plus PushError codes when wrapped.
    """

    def __init__(self, code: str, message: str, *, batch_note_count: int = 0):
        super().__init__(message or code)
        self.code = code
        self.message = message
        self.batch_note_count = batch_note_count


@dataclass
class SummaryPushResult:
    commit_sha: str
    files_changed: list[str]
    highlights_written: int
    summary: str  # 'created' | 'replaced' | 'unchanged'


def publish_summary(
    *,
    slug: str,
    replace: bool,
    push_sources: bool,
    settings_store: SettingsStore,
    store: BatchStore,
    books: BookCatalog,
    git_factory: Callable[[], GitPublisher],
    drafts: SummaryDraftStore,
    tz: tzinfo,
) -> SummaryPushResult:
    """Push the draft for `slug` under the shared push lock (parity with batch push)."""
    with push_lock:
        _require_enabled(settings_store)
        draft = drafts.get(slug)
        if draft is None:
            raise LookupError(f"no summary draft for {slug}")
        notes = _resolve_notes(books, store, slug, draft.selected_note_ids)
        batch_notes = [n for n in notes if n.source == NoteSource.batch]
        _confirm_push_ready(slug, books, batch_notes, replace=replace, push_sources=push_sources)

        settings = settings_store.load()
        books_dir = settings.notes_repo.books_dir
        git = git_factory()
        check_repo(git, books_dir, settings.notes_repo)

        title = _book_title(books, slug)
        path = books.book_path(slug)
        log.info(
            "summary push started slug=%s batch_notes=%d replace=%s",
            slug, len(batch_notes), replace,
        )
        try:
            result = _write_commit_push(
                git, books, store, slug, path, draft.body,
                notes=batch_notes if push_sources else [],
                replace=replace, books_dir=books_dir, title=title, tz=tz,
            )
        except Exception:
            log.exception("summary push failed slug=%s", slug)
            raise

        drafts.delete(slug)
        log.info(
            "summary push done slug=%s commit=%s highlights=%d summary=%s",
            slug, result.commit_sha, result.highlights_written, result.summary,
        )
        return result


def _require_enabled(settings_store: SettingsStore) -> None:
    s = settings_store.load()
    if not s.summaries.enabled:
        raise SummaryDisabled("Summaries are off. Enable them in Settings.")
    if not s.summaries.model.strip():
        raise SummaryDisabled("Set an Ollama text model in Settings.")


def _resolve_notes(
    books: BookCatalog, store: BatchStore, slug: str, note_ids: list[str]
) -> list[SelectableNote]:
    if not note_ids:
        raise ValueError("no notes selected")
    path = books.book_path(slug)
    pool = collect_notes(
        book_slug=slug,
        book_path=path if path.is_file() else None,
        store=store,
    )
    by_id = {n.id: n for n in pool}
    missing = [nid for nid in note_ids if nid not in by_id]
    if missing:
        raise ValueError(f"unknown note ids: {', '.join(missing)}")
    return [by_id[nid] for nid in note_ids]


def _confirm_push_ready(
    slug: str,
    books: BookCatalog,
    batch_notes: list[SelectableNote],
    *,
    replace: bool,
    push_sources: bool,
) -> None:
    if batch_notes and not push_sources:
        n = len(batch_notes)
        raise SummaryNeeds(
            "needs_source_push",
            f"{n} selected note(s) are still in a batch; push them first "
            "or confirm push_sources.",
            batch_note_count=n,
        )
    path = books.book_path(slug)
    if path.is_file() and has_summary(path.read_text(encoding="utf-8")) and not replace:
        raise SummaryNeeds(
            "needs_replace",
            "This book already has a summary; confirm replace to overwrite it.",
        )


def _write_commit_push(
    git: GitPublisher,
    books: BookCatalog,
    store: BatchStore,
    slug: str,
    path: Path,
    body: str,
    *,
    notes: list[SelectableNote],
    replace: bool,
    books_dir: str,
    title: str,
    tz: tzinfo,
) -> SummaryPushResult:
    pre: str | None = None
    attempted: list[Path] = []
    try:
        pre = git.head()
        git.pull_rebase()
        pre = git.head()
        # Record before any write so a mid-write failure still rolls back the file.
        attempted.append(path)
        written_ids, summary_status = _apply_markdown(
            books, store, path, body, notes=notes, replace=replace, tz=tz, slug=slug,
        )
        files = _commit_if_needed(
            git, path, slug, books_dir, title, written_ids, summary_status,
        )
        git.push()
        if written_ids:
            _mark_captures_pushed(store, notes, path)
        return SummaryPushResult(
            commit_sha=git.head(),
            files_changed=files,
            highlights_written=len(written_ids),
            summary=summary_status,
        )
    except Exception as exc:  # noqa: BLE001  # any failure must roll back; re-raises
        rollback_failed_push(
            git, log_label="slug", log_id=slug, pre=pre, attempted=attempted, exc=exc,
        )


def _apply_markdown(
    books: BookCatalog,
    store: BatchStore,
    path: Path,
    body: str,
    *,
    notes: list[SelectableNote],
    replace: bool,
    tz: tzinfo,
    slug: str,
) -> tuple[list[str], str]:
    book = books.get(slug)
    written_ids: list[str] = []
    if notes:
        items = _batch_items(store, notes)
        written_ids = append_highlights(path, book, items, tz)
    summary_status = upsert_summary(path, book, body, replace=replace)
    return written_ids, summary_status


def _commit_if_needed(
    git: GitPublisher,
    path: Path,
    slug: str,
    books_dir: str,
    title: str,
    written_ids: list[str],
    summary_status: str,
) -> list[str]:
    if not written_ids and summary_status == "unchanged":
        return []
    msg = f"notes: summary for {title}"
    if written_ids:
        msg += f" (+{len(written_ids)} highlights)"
    git.commit([path], msg)
    return [Path(books_dir, f"{slug}.md").as_posix()]


def _batch_items(
    store: BatchStore, notes: list[SelectableNote]
) -> list[tuple[Capture, Highlight]]:
    items: list[tuple[Capture, Highlight]] = []
    for note in notes:
        if not note.batch_id or not note.capture_id:
            raise ValueError(f"batch note {note.id} missing batch/capture id")
        batch = store.get(note.batch_id)
        capture = next((c for c in batch.captures if c.id == note.capture_id), None)
        if capture is None:
            raise ValueError(f"capture {note.capture_id} not found in batch {note.batch_id}")
        highlight = next((h for h in capture.highlights if h.id == note.id), None)
        if highlight is None:
            raise ValueError(f"highlight {note.id} not found on capture {note.capture_id}")
        items.append((capture, highlight))
    return items


def _mark_captures_pushed(
    store: BatchStore, notes: list[SelectableNote], book_path: Path
) -> None:
    """Mark a capture pushed only when every highlight id is now in the book file markers."""
    try:
        markers = existing_marker_ids(
            book_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
        )
    except OSError:
        log.warning("could not read markers for bookkeeping at %s", book_path, exc_info=True)
        return

    # One capture may contribute several selected notes; process each capture once.
    seen: set[tuple[str, str]] = set()
    for note in notes:
        if not note.batch_id or not note.capture_id:
            continue
        key = (note.batch_id, note.capture_id)
        if key in seen:
            continue
        seen.add(key)
        batch_id, capture_id = key

        def mark(b, cid=capture_id, ids=markers):
            for c in b.captures:
                if c.id != cid:
                    continue
                if all(h.id in ids for h in c.highlights):
                    c.status = CaptureStatus.pushed
                break

        try:
            store.modify(batch_id, mark, touch=True)
        except Exception:
            log.warning(
                "could not mark capture=%s pushed after summary push", capture_id,
                exc_info=True,
            )


def _book_title(books: BookCatalog, slug: str) -> str:
    try:
        return books.get(slug).title
    except BookNotFound:
        return slug
