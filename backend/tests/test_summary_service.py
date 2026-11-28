from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import dt

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog
from note_taker.settings_store import SettingsStore
from note_taker.summary_draft_store import SummaryDraftStore
from note_taker.summary_ollama import SummaryModelError
from note_taker.summary_service import SummaryDisabled, SummaryService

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

TZ = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


class FakeText:
    def __init__(self, text="SUMMARY"):
        self.text = text
        self.calls: list[str] = []
        self.error: Exception | None = None

    def generate(self, prompt: str) -> str:
        self.calls.append(prompt)
        if self.error is not None:
            raise self.error
        return self.text


def _write_book(tmp_path) -> tuple:
    repo = tmp_path / "clone"
    books_dir = repo / "books"
    books_dir.mkdir(parents=True)
    path = books_dir / "lantern-crossing.md"
    path.write_text(SAMPLE, encoding="utf-8")
    return repo, path


def _enable_summaries(settings_store: SettingsStore, *, model: str = "llama3.2") -> None:
    s = settings_store.load()
    s.summaries.enabled = True
    s.summaries.model = model
    settings_store.save(s)


def make_service(
    data_paths,
    tmp_path,
    *,
    fake: FakeText | None = None,
    enabled: bool = True,
    model: str = "llama3.2",
    now=None,
) -> tuple[SummaryService, FakeText, SettingsStore]:
    repo, _ = _write_book(tmp_path)
    settings_store = SettingsStore(data_paths)
    s = settings_store.load()
    s.summaries.enabled = enabled
    s.summaries.model = model
    s.notes_repo.local_path = str(repo)
    settings_store.save(s)

    store = BatchStore(data_paths, now=lambda: dt(2026, 11, 1))
    books = BookCatalog(data_paths, lambda: repo, lambda: "books")
    drafts = SummaryDraftStore(data_paths)
    fake = fake or FakeText()

    svc = SummaryService(
        paths=data_paths,
        settings_store=settings_store,
        store=store,
        books=books,
        git_factory=lambda: None,
        drafts=drafts,
        text_client_factory=lambda: fake,
        now=now or (lambda: NOW),
        tz=TZ,
    )
    return svc, fake, settings_store


def test_generate_gated_when_disabled(data_paths, tmp_path):
    svc, fake, _ = make_service(data_paths, tmp_path, enabled=False, model="")
    with pytest.raises(SummaryDisabled) as exc_info:
        svc.generate("lantern-crossing", ["01AAAA"])
    assert "off" in exc_info.value.reason.lower()
    assert fake.calls == []


def test_generate_gated_when_model_blank(data_paths, tmp_path):
    svc, fake, _ = make_service(data_paths, tmp_path, enabled=True, model="")
    with pytest.raises(SummaryDisabled) as exc_info:
        svc.generate("lantern-crossing", ["01AAAA"])
    assert "model" in exc_info.value.reason.lower()
    assert fake.calls == []


def test_status_reports_disabled_reason(data_paths, tmp_path):
    svc, _, settings_store = make_service(data_paths, tmp_path, enabled=False, model="")
    st = svc.status()
    assert st["enabled"] is False
    assert st["model"] == ""
    assert st["disabled_reason"] is not None

    _enable_summaries(settings_store, model="llama3.2")
    st2 = svc.status()
    assert st2["enabled"] is True
    assert st2["model"] == "llama3.2"
    assert st2["disabled_reason"] is None


def test_list_books_and_notes(data_paths, tmp_path):
    svc, _, _ = make_service(data_paths, tmp_path)
    books = svc.list_books()
    assert any(b.slug == "lantern-crossing" for b in books)
    notes = svc.list_notes("lantern-crossing")
    assert [n.id for n in notes] == ["01AAAA", "01BBBB"]


def test_generate_writes_draft(data_paths, tmp_path):
    fake = FakeText(text="BODY")
    svc, fake, _ = make_service(data_paths, tmp_path, fake=fake)
    draft = svc.generate("lantern-crossing", ["01AAAA"])
    assert draft.body == "BODY"
    assert draft.book_slug == "lantern-crossing"
    assert draft.selected_note_ids == ["01AAAA"]
    assert draft.model == "llama3.2"
    assert draft.created_at == NOW
    assert draft.updated_at == NOW
    assert "Lanterns" in fake.calls[0]
    assert svc.get_draft("lantern-crossing") == draft


def test_generate_failure_keeps_previous_draft(data_paths, tmp_path):
    fake = FakeText(text="OLD")
    svc, fake, _ = make_service(data_paths, tmp_path, fake=fake)
    old = svc.generate("lantern-crossing", ["01AAAA"])
    assert old.body == "OLD"

    fake.text = "NEW"
    fake.error = SummaryModelError("boom")
    with pytest.raises(SummaryModelError):
        svc.generate("lantern-crossing", ["01AAAA", "01BBBB"])

    kept = svc.get_draft("lantern-crossing")
    assert kept is not None
    assert kept.body == "OLD"
    assert kept.selected_note_ids == ["01AAAA"]


def test_update_draft(data_paths, tmp_path):
    times = iter([NOW, NOW.replace(hour=13)])
    svc, _, _ = make_service(data_paths, tmp_path, now=lambda: next(times))
    svc.generate("lantern-crossing", ["01AAAA"])
    updated = svc.update_draft("lantern-crossing", "edited body")
    assert updated.body == "edited body"
    assert updated.selected_note_ids == ["01AAAA"]
    assert updated.created_at == NOW
    assert updated.updated_at == NOW.replace(hour=13)
    assert svc.get_draft("lantern-crossing").body == "edited body"


def test_regenerate_uses_selected_note_ids(data_paths, tmp_path):
    fake = FakeText(text="FIRST")
    times = iter([NOW, NOW.replace(hour=14)])
    svc, fake, _ = make_service(data_paths, tmp_path, fake=fake, now=lambda: next(times))
    svc.generate("lantern-crossing", ["01BBBB"])
    fake.text = "SECOND"
    again = svc.regenerate("lantern-crossing")
    assert again.body == "SECOND"
    assert again.selected_note_ids == ["01BBBB"]
    assert "Fog" in fake.calls[-1]
    assert "Lanterns" not in fake.calls[-1]
