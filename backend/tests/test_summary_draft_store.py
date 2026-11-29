from datetime import datetime, timezone

from note_taker.models import SummaryDraft
from note_taker.summary_draft_store import SummaryDraftStore

UTC = timezone.utc


def test_draft_round_trip(data_paths):
    store = SummaryDraftStore(data_paths)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    d = SummaryDraft(
        book_slug="permutation-city",
        selected_note_ids=["01A", "01B"],
        body="## Themes\n…",
        model="llama3.2",
        created_at=now,
        updated_at=now,
    )
    store.put(d)
    assert store.get("permutation-city") == d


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
