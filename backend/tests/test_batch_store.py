import logging

import pytest
from conftest import corrupt_batch, dt

from note_taker.batch_store import (
    BatchNotFound,
    BatchStore,
    DuplicatePhoto,
    UnsupportedImage,
)
from note_taker.models import CaptureStatus, Highlight, Source


def test_create_get_list_roundtrip(data_paths):
    ticks = iter([dt(2026, 11, 1), dt(2026, 11, 2)])
    store = BatchStore(data_paths, now=lambda: next(ticks))
    a = store.create("book-a")
    b = store.create(None)

    assert store.get(a.id) == a
    assert a.default_book_slug == "book-a"
    assert a.created_at == a.updated_at == dt(2026, 11, 1)
    assert [x.id for x in store.list()] == [a.id, b.id]
    with pytest.raises(BatchNotFound):
        store.get("nope")


def test_add_photo_rejects_gif_and_dedupes_by_sha(data_paths, make_image):
    store = BatchStore(data_paths)
    batch = store.create(None)
    gif = make_image("a.gif", fmt="GIF").read_bytes()
    with pytest.raises(UnsupportedImage):
        store.add_photo(batch.id, "a.png", gif)  # extension lies; magic bytes decide

    png = make_image("a.png").read_bytes()
    store.add_photo(batch.id, "a.png", png)
    with pytest.raises(DuplicatePhoto):
        store.add_photo(batch.id, "again.png", png)


def test_add_photo_writes_file_and_pending_capture(data_paths, make_image):
    store = BatchStore(data_paths, now=lambda: dt(2026, 11, 3))
    batch = store.create(None)
    png = make_image("a.png").read_bytes()
    jpg = make_image("b.jpg", fmt="JPEG").read_bytes()

    c1 = store.add_photo(batch.id, "a.png", png)
    c2 = store.add_photo(batch.id, "b.jpg", jpg)

    assert c1.status == CaptureStatus.pending and c1.source == Source.photo
    assert c1.image_file == f"{c1.id}.png" and c2.image_file == f"{c2.id}.jpg"
    assert store.photo_path(batch.id, c1) == data_paths.photos_dir(batch.id) / c1.image_file
    assert store.photo_path(batch.id, c1).read_bytes() == png
    assert c1.captured_at.tzinfo is not None
    assert [c.id for c in store.get(batch.id).captures] == [c1.id, c2.id]
    assert store.find_capture(c2.id)[1].id == c2.id
    assert store.find_capture(c2.id)[0].id == batch.id


def test_save_touch_false_keeps_updated_at(data_paths):
    ticks = iter([dt(2026, 11, 1), dt(2026, 11, 5), dt(2026, 11, 6)])
    store = BatchStore(data_paths, now=lambda: next(ticks))
    batch = store.create(None)

    store.save(batch, touch=False)
    assert store.get(batch.id).updated_at == dt(2026, 11, 1)
    store.save(batch)
    assert store.get(batch.id).updated_at == dt(2026, 11, 5)


def test_modify_mutates_fresh_copy_and_respects_touch(data_paths):
    ticks = iter([dt(2026, 11, 1), dt(2026, 11, 2), dt(2026, 11, 3), dt(2026, 11, 4)])
    store = BatchStore(data_paths, now=lambda: next(ticks))
    stale = store.create(None)
    store.add_kindle(stale.id, [Highlight(text="x")], None, None, None, dt(2026, 11, 1))

    def set_default(b):
        b.default_book_slug = "dune"

    out = store.modify(stale.id, set_default, touch=False)

    # The capture added after `stale` was read survives: modify re-reads from disk.
    assert len(out.captures) == 1 and out.default_book_slug == "dune"
    assert store.get(stale.id) == out
    assert out.updated_at == dt(2026, 11, 2)  # touch=False keeps add_kindle's stamp
    assert store.modify(stale.id, set_default).updated_at == dt(2026, 11, 3)
    with pytest.raises(BatchNotFound):
        store.modify("nope", set_default)


def test_delete_removes_folder(data_paths, make_image):
    store = BatchStore(data_paths)
    batch = store.create(None)
    store.add_photo(batch.id, "a.png", make_image("a.png").read_bytes())

    store.delete(batch.id)

    assert not data_paths.batch_dir(batch.id).exists()
    assert store.list() == []


def test_remove_capture_deletes_photo(data_paths, make_image):
    store = BatchStore(data_paths)
    batch = store.create(None)
    cap = store.add_photo(batch.id, "a.png", make_image("a.png").read_bytes())
    path = store.photo_path(batch.id, cap)
    assert path.exists()

    store.remove_capture(batch.id, cap.id)

    assert not path.exists()
    assert store.get(batch.id).captures == []


def test_highlight_page_label_and_notebook_note_round_trip(data_paths):
    store = BatchStore(data_paths)
    batch = store.create(None)
    store.add_kindle(
        batch.id,
        [Highlight(text="q", page_label="xiii")],
        "book-a",
        None,
        "Ch 1",
        None,
        notebook_note=True,
        notebook_import=True,
    )
    capture = store.get(batch.id).captures[0]
    assert capture.highlights[0].page_label == "xiii"
    assert capture.notebook_note is True
    assert capture.notebook_import is True


def test_add_kindle_is_ready_and_update_capture_persists(data_paths):
    store = BatchStore(data_paths)
    batch = store.create(None)
    cap = store.add_kindle(batch.id, [Highlight(text="hi")], "book-a", 12, "Ch 1", None)

    assert cap.status == CaptureStatus.ready and cap.source == Source.kindle
    assert cap.image_file is None and cap.captured_at.tzinfo is not None
    cap.page = 13
    assert store.update_capture(batch.id, cap).captures[0].page == 13
    assert store.get(batch.id).captures[0].page == 13


@pytest.mark.parametrize("bad_id", ["..", "../x", "a/b", "", "/etc", "."])
def test_unsafe_batch_ids_are_not_found_and_touch_nothing(data_paths, make_image, bad_id):
    store = BatchStore(data_paths)
    keep = store.create(None)
    (data_paths.root / "sentinel.txt").write_text("x")
    photo = make_image("a.png").read_bytes()

    with pytest.raises(BatchNotFound):
        store.get(bad_id)
    with pytest.raises(BatchNotFound):
        store.add_photo(bad_id, "a.png", photo)
    with pytest.raises(BatchNotFound):
        store.add_kindle(bad_id, [], None, None, None, None)
    with pytest.raises(BatchNotFound):
        store.remove_capture(bad_id, "C1")
    with pytest.raises(BatchNotFound):
        store.update_capture(bad_id, keep_capture(store, keep))
    store.delete(bad_id)  # must be a no-op, never an rmtree outside the batch

    assert (data_paths.root / "sentinel.txt").exists()
    assert data_paths.batch_dir(keep.id).exists()
    assert [b.id for b in store.list()] == [keep.id]


def keep_capture(store, batch):
    return store.add_kindle(batch.id, [], None, None, None, None)


def test_list_skips_corrupt_batch_json(data_paths, caplog):
    store = BatchStore(data_paths)
    good = store.create(None)
    corrupt_batch(data_paths)
    with caplog.at_level(logging.WARNING):
        assert [b.id for b in store.list()] == [good.id]
    (rec,) = [r for r in caplog.records if "skipping unreadable batch" in r.getMessage()]
    assert "01ARZ3NDEKTSV4RRFFQ69G5FAV" in rec.getMessage()
    assert rec.exc_info is None  # one line per bad batch, not a traceback per listing


def test_list_skips_schema_invalid_batch_json(data_paths):
    store = BatchStore(data_paths)
    good = store.create(None)
    bad = data_paths.batch_file("01ARZ3NDEKTSV4RRFFQ69G5FAV")
    bad.parent.mkdir(parents=True)
    bad.write_text('{"id": 5}')
    assert [b.id for b in store.list()] == [good.id]


def test_list_ignores_stray_files_in_batches_dir(data_paths):
    store = BatchStore(data_paths)
    good = store.create(None)
    (data_paths.batches_dir / ".DS_Store").write_bytes(b"\x00\x00")  # Finder litter
    assert [b.id for b in store.list()] == [good.id]
    with pytest.raises(BatchNotFound):
        store.find_capture("nope")


def test_list_skips_batch_json_that_cannot_be_read(data_paths):
    store = BatchStore(data_paths)
    good = store.create(None)
    # A directory where the file should be: an OSError (not ValueError) on read.
    data_paths.batch_file("01ARZ3NDEKTSV4RRFFQ69G5FAV").mkdir(parents=True)
    assert [b.id for b in store.list()] == [good.id]


def test_unreadable_batch_warns_once_per_process_then_goes_quiet(data_paths, caplog):
    store = BatchStore(data_paths)
    corrupt_batch(data_paths)
    with caplog.at_level(logging.DEBUG):
        for _ in range(3):
            store.list()
    skipped = [r for r in caplog.records if "skipping unreadable batch" in r.getMessage()]
    assert [r.levelno for r in skipped] == [logging.WARNING, logging.DEBUG, logging.DEBUG]


def test_find_capture_finds_capture_despite_corrupt_sibling(data_paths):
    store = BatchStore(data_paths)
    corrupt_batch(data_paths)
    batch = store.create(None)
    cap = keep_capture(store, batch)
    assert store.find_capture(cap.id)[1].id == cap.id


def test_delete_if_deletes_only_when_predicate_holds(data_paths):
    store = BatchStore(data_paths)
    b = store.create(None)
    assert store.delete_if(b.id, lambda _: False) is False
    assert store.get(b.id)
    assert store.delete_if(b.id, lambda _: True) is True
    assert store.delete_if(b.id, lambda _: True) is False
    assert store.list() == []
