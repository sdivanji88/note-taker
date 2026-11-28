"""Assemble the selectable note pool for one book: repo sections ∪ approved batch highlights."""

from __future__ import annotations

import logging
from pathlib import Path

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog
from note_taker.markdown_writer import parse_repo_notes
from note_taker.models import (
    BatchStatus,
    Capture,
    CaptureStatus,
    Highlight,
    NoteSource,
    SelectableNote,
    SummarizableBook,
)

log = logging.getLogger(__name__)

_TITLE_MAX = 80

# Re-export so existing tests / callers can import parse from this module.
__all__ = ["parse_repo_notes", "collect_notes", "list_summarizable_books"]


def collect_notes(
    *, book_slug: str, book_path: Path | None, store: BatchStore
) -> list[SelectableNote]:
    """Repo notes for the slug, plus approved open-batch highlights not already in the file."""
    repo_notes = _read_repo_notes(book_slug, book_path)
    seen = {n.id for n in repo_notes}
    batch_notes = _approved_batch_notes(book_slug, store, seen)
    return repo_notes + batch_notes


def list_summarizable_books(*, books: BookCatalog, store: BatchStore) -> list[SummarizableBook]:
    """Books that have at least one selectable note (repo and/or approved batch)."""
    result: list[SummarizableBook] = []
    for book in books.list():
        path = books.book_path(book.slug)
        notes = collect_notes(
            book_slug=book.slug,
            book_path=path if path.is_file() else None,
            store=store,
        )
        if not notes:
            continue
        result.append(
            SummarizableBook(
                slug=book.slug,
                title=book.title,
                note_count=len(notes),
                batch_note_count=sum(1 for n in notes if n.source == NoteSource.batch),
            )
        )
    return result


def _read_repo_notes(book_slug: str, book_path: Path | None) -> list[SelectableNote]:
    if book_path is None:
        return []
    try:
        raw = book_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as exc:
        log.warning("skipping unreadable book file %s: %s", book_path, exc)
        return []
    return parse_repo_notes(raw, book_slug)


def _approved_batch_notes(
    book_slug: str, store: BatchStore, seen: set[str]
) -> list[SelectableNote]:
    notes: list[SelectableNote] = []
    for batch in store.list():
        if batch.status != BatchStatus.open:
            continue
        for capture in batch.captures:
            if capture.status != CaptureStatus.approved:
                continue
            slug = capture.book_slug or batch.default_book_slug
            if slug != book_slug:
                continue
            for highlight in capture.highlights:
                if highlight.id in seen:
                    continue
                seen.add(highlight.id)
                notes.append(_note_from_highlight(highlight, book_slug, batch.id, capture))
    return notes


def _note_from_highlight(
    highlight: Highlight, book_slug: str, batch_id: str, capture: Capture
) -> SelectableNote:
    text = _combine_highlight_and_note(highlight.text, highlight.note)
    return SelectableNote(
        id=highlight.id,
        book_slug=book_slug,
        title=_title_from_text(highlight.text),
        text=text,
        page=capture.page,
        source=NoteSource.batch,
        batch_id=batch_id,
        capture_id=capture.id,
    )


def _combine_highlight_and_note(highlight: str, note: str | None) -> str:
    highlight = highlight.strip()
    if note and note.strip():
        return f"{highlight}\n\n{note.strip()}" if highlight else note.strip()
    return highlight


def _title_from_text(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped if len(stripped) <= _TITLE_MAX else stripped[: _TITLE_MAX - 1] + "…"
    return "(empty)"
