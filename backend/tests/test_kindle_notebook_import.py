"""Notebook PDF → book bootstrap, dedupe, and kindle captures.

The PDF is built with the Task 4 helper so these tests exercise import, not
a second text extractor. Quotes are compared after whitespace collapse.
"""

from __future__ import annotations

import pytest
from conftest import dt
from test_kindle_notebook_pdf import notebook_pdf_bytes

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog
from note_taker.kindle_notebook import NotebookParseError
from note_taker.kindle_notebook_import import (
    NotebookKindRequired,
    import_notebook_pdf,
)
from note_taker.models import Kind
from note_taker.paths import DataPaths

NOTEBOOK = """\
Deep Work

by Cal Newport

https://www.amazon.com/dp/B00EXAMPLE

2 highlights|1 note

Focus

Page 12 | Highlight (Yellow)

The ability
to focus is a skill.

Nov 15, 2022

Page xiii | Highlight (Yellow)

Work deeply every day.

Nov 16, 2022

Note: Try this on Monday mornings.

Nov 17, 2022
"""

SLUG = "deep-work"


def _services(tmp_path):
    paths = DataPaths(tmp_path / "data")
    repo = tmp_path / "repo"
    store = BatchStore(paths)
    books = BookCatalog(paths, lambda: repo, lambda: "books")
    return store, books


def _import(store, books, text: str, *, kind, batch_id: str):
    return import_notebook_pdf(
        pdf_bytes=notebook_pdf_bytes(text),
        batch_id=batch_id,
        store=store,
        books=books,
        kind=kind,
    )


def _write_book(books: BookCatalog, body: str, *, kind: Kind = Kind.non_fiction) -> None:
    path = books.book_path(SLUG)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\n"
        "title: Deep Work\n"
        "author: Cal Newport\n"
        f"kind: {kind.value}\n"
        "---\n\n"
        "# Deep Work\n\n"
        f"{body}",
        encoding="utf-8",
    )


def test_import_creates_section_and_note_and_bootstraps_book(tmp_path):
    store, books = _services(tmp_path)
    batch = store.create(None)

    result = _import(store, books, NOTEBOOK, kind=Kind.non_fiction, batch_id=batch.id)

    assert result.book_slug == SLUG
    assert result.skipped == 0
    saved = store.get(batch.id)
    assert saved.default_book_slug == SLUG
    assert [c.id for c in result.created] == [c.id for c in saved.captures]

    section, note = saved.captures
    assert section.source.value == "kindle"
    assert section.status.value == "ready"
    assert section.book_slug == SLUG
    assert section.chapter == "Focus"
    assert section.page is None
    assert section.notebook_note is False
    assert section.notebook_import is True
    assert section.captured_at == dt(2022, 11, 15)
    assert [(h.text, h.page_label) for h in section.highlights] == [
        ("The ability\nto focus is a skill.", "12"),
        ("Work deeply every day.", "xiii"),
    ]

    assert note.notebook_note is True
    assert note.notebook_import is True
    assert note.chapter is None
    assert note.page is None
    assert note.book_slug == SLUG
    assert note.captured_at == dt(2022, 11, 17)
    assert [(h.text, h.page_label, h.note) for h in note.highlights] == [
        ("Try this on Monday mornings.", None, None)
    ]

    book = books.get(SLUG)
    assert book.title == "Deep Work"
    assert book.author == "Cal Newport"
    assert book.kind is Kind.non_fiction
    assert book.pending is True


def test_import_skips_duplicate_quote_and_keeps_the_rest(tmp_path):
    store, books = _services(tmp_path)
    batch = store.create(None)
    # Newlines and repeated spaces collapse to the same comparison key.
    _write_book(
        books,
        "## p.12 · Focus · 2022-11-15 00:00\n\n"
        "> The  ability   to focus is a skill.\n\n"
        "<!-- nt:highlight=01ARZ3NDEKTSV4RRFFQ69G5FAV -->\n",
    )

    result = _import(store, books, NOTEBOOK, kind=None, batch_id=batch.id)

    assert result.skipped == 1
    saved = store.get(batch.id)
    assert len(saved.captures) == 2
    section, note = saved.captures
    assert section.captured_at == dt(2022, 11, 16)
    assert [(h.text, h.page_label) for h in section.highlights] == [
        ("Work deeply every day.", "xiii")
    ]
    assert note.notebook_note is True
    assert books.get(SLUG).kind is Kind.non_fiction
    assert books.get(SLUG).pending is False


def test_import_omits_section_when_every_quote_is_duplicate(tmp_path):
    store, books = _services(tmp_path)
    batch = store.create(None)
    _write_book(
        books,
        "## p.12 · Focus · 2022-11-15 00:00\n\n"
        "> The ability to focus is a skill.\n\n"
        "<!-- nt:highlight=01ARZ3NDEKTSV4RRFFQ69G5FAV -->\n\n"
        "## p.xiii · Focus · 2022-11-16 00:00\n\n"
        "> Work deeply every day.\n\n"
        "<!-- nt:highlight=01ARZ3NDEKTSV4RRFFQ69G5FAW -->\n",
    )

    result = _import(store, books, NOTEBOOK, kind=None, batch_id=batch.id)

    assert result.skipped == 2
    saved = store.get(batch.id)
    assert len(saved.captures) == 1
    assert saved.captures[0].notebook_note is True
    assert saved.captures[0].highlights[0].text == "Try this on Monday mornings."


def test_import_skips_note_card_body_already_in_the_book(tmp_path):
    store, books = _services(tmp_path)
    batch = store.create(None)
    # Note cards quote the note under a bare **Note:** label, so the body
    # comes back from the section parser as the highlight, not the note field.
    _write_book(
        books,
        "## · 2022-11-17 00:00\n\n"
        "*Source: Kindle*\n\n"
        "**Note:**\n\n"
        "> Try this on Monday mornings.\n\n"
        "<!-- nt:highlight=01ARZ3NDEKTSV4RRFFQ69G5FAV -->\n",
    )

    result = _import(store, books, NOTEBOOK, kind=None, batch_id=batch.id)

    assert result.skipped == 1
    saved = store.get(batch.id)
    assert len(saved.captures) == 1
    assert saved.captures[0].notebook_note is False
    assert saved.captures[0].notebook_import is True
    assert [h.text for h in saved.captures[0].highlights] == [
        "The ability\nto focus is a skill.",
        "Work deeply every day.",
    ]


def test_import_skips_margin_note_but_keeps_a_quote_of_the_same_words(tmp_path):
    store, books = _services(tmp_path)
    batch = store.create(None)
    _write_book(
        books,
        "## p.3 · Focus · 2022-01-01 00:00\n\n"
        "> An unrelated quote.\n\n"
        "**Note:** Try this on Monday mornings.\n\n"
        "<!-- nt:highlight=01ARZ3NDEKTSV4RRFFQ69G5FAV -->\n",
    )

    result = _import(store, books, NOTEBOOK, kind=None, batch_id=batch.id)

    assert result.skipped == 1
    saved = store.get(batch.id)
    assert len(saved.captures) == 1
    assert saved.captures[0].notebook_note is False
    assert saved.captures[0].notebook_import is True
    assert len(saved.captures[0].highlights) == 2


def test_new_book_without_kind_raises_and_writes_nothing(tmp_path):
    store, books = _services(tmp_path)
    batch = store.create("already-set")

    with pytest.raises(NotebookKindRequired) as exc_info:
        _import(store, books, NOTEBOOK, kind=None, batch_id=batch.id)

    assert exc_info.value.title == "Deep Work"
    assert exc_info.value.author == "Cal Newport"

    saved = store.get(batch.id)
    assert saved.default_book_slug == "already-set"
    assert saved.captures == []
    assert books.list() == []


def test_existing_book_imports_without_kind_and_keeps_its_kind(tmp_path):
    store, books = _services(tmp_path)
    books.create("Deep Work", "Cal Newport", Kind.fiction)
    batch = store.create(None)

    result = _import(store, books, NOTEBOOK, kind=None, batch_id=batch.id)

    assert result.book_slug == SLUG
    assert result.skipped == 0
    assert len(store.get(batch.id).captures) == 2
    book = books.get(SLUG)
    assert book.kind is Kind.fiction
    assert book.pending is True
    assert [b.slug for b in books.list()] == [SLUG]


def test_import_always_sets_batch_default_to_the_imported_book(tmp_path):
    store, books = _services(tmp_path)
    books.create("Other Book", None, Kind.fiction)
    books.create("Deep Work", "Cal Newport", Kind.non_fiction)
    batch = store.create("other-book")

    _import(store, books, NOTEBOOK, kind=Kind.fiction, batch_id=batch.id)

    assert store.get(batch.id).default_book_slug == SLUG
    assert books.get(SLUG).kind is Kind.non_fiction


PROSE = """\
Random Essay

by Nobody

This paragraph is not a Kindle highlight.
It continues on the next line.
And one more, still without a page marker or a note.
"""


def test_prose_without_highlights_or_notes_leaves_batch_and_catalog_unchanged(tmp_path):
    store, books = _services(tmp_path)
    batch = store.create("already-set")

    with pytest.raises(NotebookParseError, match="no highlights or notes"):
        _import(store, books, PROSE, kind=Kind.fiction, batch_id=batch.id)

    assert books.list() == []
    saved = store.get(batch.id)
    assert saved.captures == []
    assert saved.default_book_slug == "already-set"


def test_unreadable_pdf_does_not_create_a_book(tmp_path):
    store, books = _services(tmp_path)
    batch = store.create(None)

    with pytest.raises(NotebookParseError):
        import_notebook_pdf(
            pdf_bytes=b"not a pdf",
            batch_id=batch.id,
            store=store,
            books=books,
            kind=Kind.fiction,
        )

    assert books.list() == []
    assert store.get(batch.id).captures == []
    assert store.get(batch.id).default_book_slug is None
