"""Assemble the selectable note pool for one book: repo sections ∪ approved batch highlights."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog
from note_taker.markdown_writer import HIGHLIGHT_MARKER_RE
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
_PAGE_RE = re.compile(r"^##\s+p\.(\d+)\b", re.MULTILINE)
_NOTE_RE = re.compile(r"^\*\*Note:\*\*\s*(.*)$")


def parse_repo_notes(text: str, book_slug: str) -> list[SelectableNote]:
    """Split a book markdown file into SelectableNotes at line-anchored highlight markers.

    Markers indented or inside blockquotes (e.g. `> <!-- nt:highlight=… -->`) are ignored —
    same rule as markdown_writer.append_highlights idempotency.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    notes: list[SelectableNote] = []
    prev_end = 0
    for match in HIGHLIGHT_MARKER_RE.finditer(normalized):
        section = normalized[prev_end : match.start()]
        highlight_id = match.group(1)
        body_text, title = _section_text_and_title(section)
        notes.append(
            SelectableNote(
                id=highlight_id,
                book_slug=book_slug,
                title=title,
                text=body_text,
                page=_page_from_section(section),
                source=NoteSource.repo,
            )
        )
        prev_end = match.end()
    return notes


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


def _page_from_section(section: str) -> int | None:
    match = _PAGE_RE.search(section)
    return int(match.group(1)) if match else None


def _section_text_and_title(section: str) -> tuple[str, str]:
    quote_lines: list[str] = []
    note_lines: list[str] = []
    in_note = False
    for line in section.splitlines():
        if line.startswith(">"):
            in_note = False
            # "> text" / ">" / ">text" — strip the blockquote marker the writer always emits.
            rest = line[1:]
            if rest.startswith(" "):
                rest = rest[1:]
            quote_lines.append(rest)
            continue
        note_match = _NOTE_RE.match(line)
        if note_match:
            in_note = True
            note_lines.append(note_match.group(1))
            continue
        if in_note:
            # Continuation lines are indented two spaces by the writer.
            note_lines.append(line[2:] if line.startswith("  ") else line)
    highlight = "\n".join(quote_lines).strip()
    note = "\n".join(note_lines).strip()
    text = _combine_highlight_and_note(highlight, note or None)
    return text, _title_from_text(highlight)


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
