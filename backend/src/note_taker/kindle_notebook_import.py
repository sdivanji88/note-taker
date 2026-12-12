"""Kindle notebook PDF → review captures on one batch.

Routes pass bytes and, when the book is new, a kind. This module owns book
bootstrap, dedupe against the notes file, and the section/note capture shape.
Marker ids are minted again on every import, so a re-drop is recognized by
normalized quote text, not by id.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog, BookNotFound
from note_taker.kindle_notebook import parse_notebook_text
from note_taker.kindle_notebook_pdf import extract_notebook_text
from note_taker.markdown_writer import (
    HIGHLIGHT_MARKER_RE,
    normalize_newlines,
    parse_highlight_sections,
)
from note_taker.models import Batch, Capture, Highlight, Kind
from note_taker.slug import slugify

log = logging.getLogger(__name__)

# Note cards put the body in the blockquote and leave **Note:** empty.
# Margin notes put the body on the **Note:** line itself.
_BARE_NOTE_LABEL = re.compile(r"^\*\*Note:\*\*\s*$", re.MULTILINE)


@dataclass(frozen=True)
class NotebookImportResult:
    created: list[Capture]
    skipped: int
    book_slug: str


class NotebookKindRequired(Exception):
    def __init__(self, title: str, author: str | None):
        self.title = title
        self.author = author
        super().__init__(f"kind required to import {title!r}")


def import_notebook_pdf(
    *,
    pdf_bytes: bytes,
    batch_id: str,
    store: BatchStore,
    books: BookCatalog,
    kind: Kind | None,
) -> NotebookImportResult:
    document = parse_notebook_text(extract_notebook_text(pdf_bytes))
    slug = slugify(document.title)
    _ensure_book(books, slug, document.title, document.author, kind)
    # One PDF is one book. The batch default follows it even when a different
    # book was already selected — the captures below are all for this slug.
    store.modify(batch_id, _assign_default_book(slug))

    highlight_bodies, note_bodies = _existing_bodies(books.book_path(slug))
    created: list[Capture] = []
    skipped = 0

    for section in document.sections:
        kept = []
        for highlight in section.highlights:
            if _normalize(highlight.text) in highlight_bodies:
                skipped += 1
                continue
            kept.append(highlight)
        if not kept:
            continue
        created.append(
            store.add_kindle(
                batch_id,
                [Highlight(text=h.text, page_label=h.page_label) for h in kept],
                slug,
                None,
                section.title,
                kept[0].captured_at,
            )
        )

    for note in document.notes:
        if _normalize(note.text) in note_bodies:
            skipped += 1
            continue
        created.append(
            store.add_kindle(
                batch_id,
                [Highlight(text=note.text, page_label=note.page_label)],
                slug,
                None,
                None,
                note.captured_at,
                notebook_note=True,
            )
        )

    log.info(
        "notebook imported batch=%s slug=%s created=%s skipped=%s",
        batch_id,
        slug,
        len(created),
        skipped,
    )
    return NotebookImportResult(created=created, skipped=skipped, book_slug=slug)


def _assign_default_book(slug: str):
    def change(batch: Batch) -> None:
        batch.default_book_slug = slug

    return change


def _ensure_book(
    books: BookCatalog,
    slug: str,
    title: str,
    author: str | None,
    kind: Kind | None,
) -> None:
    # get is the existence check. A book already in the catalog keeps its kind;
    # kind is only required when this import would create the book.
    try:
        books.get(slug)
    except BookNotFound:
        if kind is None:
            log.info("notebook import needs kind slug=%s", slug)
            raise NotebookKindRequired(title, author) from None
        books.create(title, author, kind)


def _normalize(text: str) -> str:
    return " ".join(text.split())


def _existing_bodies(path: Path) -> tuple[set[str], set[str]]:
    if not path.is_file():
        return set(), set()
    raw = normalize_newlines(path.read_text(encoding="utf-8"))
    highlights: set[str] = set()
    notes: set[str] = set()
    chunks: list[str] = []
    prev = 0
    for match in HIGHLIGHT_MARKER_RE.finditer(raw):
        chunks.append(raw[prev : match.start()])
        prev = match.end()
    sections = parse_highlight_sections(raw)
    for chunk, section in zip(chunks, sections, strict=True):
        _add(highlights, section.highlight)
        _add(notes, section.note or "")
        # The section parser reports a note card's quoted body as the highlight.
        # Without this, re-dropping the PDF would create that note again.
        if _BARE_NOTE_LABEL.search(chunk):
            _add(notes, section.highlight)
    return highlights, notes


def _add(bucket: set[str], text: str) -> None:
    key = _normalize(text)
    if key:
        bucket.add(key)
