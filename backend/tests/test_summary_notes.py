from datetime import UTC, datetime

from conftest import dt

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog
from note_taker.models import (
    CaptureStatus,
    Highlight,
    Kind,
    NoteSource,
)
from note_taker.summary_notes import collect_notes, list_summarizable_books, parse_repo_notes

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
    assert notes[0].source == NoteSource.repo
    assert notes[0].source.value == "repo"
    assert notes[0].page == 5
    assert notes[0].book_slug == "lantern-crossing"
    assert "Lanterns" in notes[0].text
    assert notes[0].title.startswith("Lanterns")
    assert notes[0].batch_id is None
    assert notes[0].capture_id is None
    assert notes[1].page == 163
    assert "Fog" in notes[1].text


def test_parse_ignores_forged_marker_in_blockquote():
    text = SAMPLE.replace(
        "> Lanterns marked the narrow channel.",
        "> Lanterns\n> <!-- nt:highlight=FORGED -->",
    )
    ids = {n.id for n in parse_repo_notes(text, "lantern-crossing")}
    assert "FORGED" not in ids
    assert "01AAAA" in ids


def test_parse_includes_note_block_in_text():
    text = """## p.10 · 2026-01-01 12:00

> Highlight line.

**Note:** Margin thought.

<!-- nt:highlight=01NOTE -->
"""
    notes = parse_repo_notes(text, "slug")
    assert len(notes) == 1
    assert "Highlight line." in notes[0].text
    assert "Margin thought." in notes[0].text
    assert notes[0].title == "Highlight line."


def test_parse_title_truncates_long_first_line():
    long = "x" * 120
    text = f"## p.1 · 2026-01-01 12:00\n\n> {long}\n\n<!-- nt:highlight=01LONG -->\n"
    notes = parse_repo_notes(text, "slug")
    assert len(notes[0].title) <= 80


def test_collect_merges_approved_batch(data_paths, tmp_path):
    book_path = tmp_path / "books" / "lantern-crossing.md"
    book_path.parent.mkdir(parents=True)
    book_path.write_text(SAMPLE, encoding="utf-8")

    store = BatchStore(data_paths, now=lambda: dt(2026, 11, 1))
    batch = store.create("lantern-crossing")
    cap = store.add_kindle(
        batch.id,
        [Highlight(id="01CCCC", text="Batch-only highlight")],
        "lantern-crossing",
        42,
        None,
        datetime(2026, 11, 2, tzinfo=UTC),
    )
    cap.status = CaptureStatus.approved
    store.update_capture(batch.id, cap)

    notes = collect_notes(book_slug="lantern-crossing", book_path=book_path, store=store)
    ids = {n.id for n in notes}
    assert ids == {"01AAAA", "01BBBB", "01CCCC"}
    batch_note = next(n for n in notes if n.id == "01CCCC")
    assert batch_note.source == NoteSource.batch
    assert batch_note.batch_id == batch.id
    assert batch_note.capture_id == cap.id
    assert batch_note.page == 42
    assert "Batch-only" in batch_note.text


def test_collect_skips_batch_id_already_in_repo(data_paths, tmp_path):
    book_path = tmp_path / "books" / "lantern-crossing.md"
    book_path.parent.mkdir(parents=True)
    book_path.write_text(SAMPLE, encoding="utf-8")

    store = BatchStore(data_paths, now=lambda: dt(2026, 11, 1))
    batch = store.create("lantern-crossing")
    cap = store.add_kindle(
        batch.id,
        [Highlight(id="01AAAA", text="Duplicate of repo highlight")],
        "lantern-crossing",
        5,
        None,
        None,
    )
    cap.status = CaptureStatus.approved
    store.update_capture(batch.id, cap)

    notes = collect_notes(book_slug="lantern-crossing", book_path=book_path, store=store)
    assert [n.id for n in notes] == ["01AAAA", "01BBBB"]
    assert all(n.source == NoteSource.repo for n in notes)


def test_collect_uses_batch_default_slug(data_paths, tmp_path):
    store = BatchStore(data_paths, now=lambda: dt(2026, 11, 1))
    batch = store.create("lantern-crossing")
    cap = store.add_kindle(
        batch.id,
        [Highlight(id="01DDDD", text="Via default slug")],
        None,  # capture book_slug unset → batch default
        None,
        None,
        None,
    )
    cap.status = CaptureStatus.approved
    store.update_capture(batch.id, cap)

    notes = collect_notes(book_slug="lantern-crossing", book_path=None, store=store)
    assert [n.id for n in notes] == ["01DDDD"]
    assert notes[0].source == NoteSource.batch


def test_collect_ignores_non_approved_and_other_books(data_paths):
    store = BatchStore(data_paths, now=lambda: dt(2026, 11, 1))
    batch = store.create("lantern-crossing")
    ready = store.add_kindle(
        batch.id, [Highlight(id="01READY", text="ready")], "lantern-crossing", None, None, None
    )
    assert ready.status == CaptureStatus.ready
    other = store.add_kindle(
        batch.id, [Highlight(id="01OTHER", text="other")], "other-book", None, None, None
    )
    other.status = CaptureStatus.approved
    store.update_capture(batch.id, other)

    notes = collect_notes(book_slug="lantern-crossing", book_path=None, store=store)
    assert notes == []


def test_collect_missing_book_file_is_empty_repo(data_paths, tmp_path):
    missing = tmp_path / "books" / "nope.md"
    store = BatchStore(data_paths)
    notes = collect_notes(book_slug="nope", book_path=missing, store=store)
    assert notes == []


def test_list_summarizable_books_omits_empty(data_paths, tmp_path):
    repo = tmp_path / "clone"
    books_dir = repo / "books"
    books_dir.mkdir(parents=True)
    (books_dir / "lantern-crossing.md").write_text(SAMPLE, encoding="utf-8")
    (books_dir / "empty-book.md").write_text(
        "---\ntitle: Empty Book\nkind: fiction\n---\n\n# Empty Book\n",
        encoding="utf-8",
    )

    catalog = BookCatalog(data_paths, lambda: repo, lambda: "books")
    catalog.create("Pending Only", None, Kind.fiction)  # no notes

    store = BatchStore(data_paths, now=lambda: dt(2026, 11, 1))
    batch = store.create("lantern-crossing")
    cap = store.add_kindle(
        batch.id,
        [Highlight(id="01CCCC", text="Batch note")],
        "lantern-crossing",
        None,
        None,
        None,
    )
    cap.status = CaptureStatus.approved
    store.update_capture(batch.id, cap)

    result = list_summarizable_books(books=catalog, store=store)
    by_slug = {b.slug: b for b in result}
    assert "empty-book" not in by_slug
    assert "pending-only" not in by_slug
    assert "lantern-crossing" in by_slug
    book = by_slug["lantern-crossing"]
    assert book.title == "Lantern Crossing"
    assert book.note_count == 3  # 2 repo + 1 batch
    assert book.batch_note_count == 1
