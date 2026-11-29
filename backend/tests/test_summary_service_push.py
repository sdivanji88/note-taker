"""Integration tests for SummaryService.push against a bare remote."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import dt
from push_helpers import git, push_env, remote_text

from note_taker.git_publisher import GitPublisher
from note_taker.markdown_writer import render_summary_section
from note_taker.models import (
    CaptureStatus,
    Highlight,
    Kind,
    NotesRepoSettings,
    SummaryDraft,
)
from note_taker.push_service import PushError
from note_taker.settings_store import SettingsStore
from note_taker.summary_draft_store import SummaryDraftStore
from note_taker.summary_service import SummaryNeeds, SummaryPushResult, SummaryService

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)

REPO_BOOK = """---
title: Dune
author: Frank Herbert
kind: fiction
---

# Dune

## p.1 · 2026-01-01 12:00

> Fear is the mind-killer.

<!-- nt:highlight=01REPOA -->

## p.2 · 2026-01-02 12:00

> The spice must flow.

<!-- nt:highlight=01REPOB -->
"""


class FakeText:
    def generate(self, prompt: str) -> str:
        return "unused"


def _seed_book(clone: Path, remote: Path, content: str = REPO_BOOK, rel: str = "books/dune.md") -> None:
    path = clone / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    git(clone, "add", rel)
    git(clone, "commit", "-m", f"seed {rel}")
    git(clone, "push", "origin", "main")


def _put_draft(env, *, slug: str = "dune", note_ids: list[str], body: str = "Lede.\n\n### 1. Themes\n\n- **A:** b") -> SummaryDraft:
    draft = SummaryDraft(
        book_slug=slug,
        selected_note_ids=note_ids,
        body=body,
        model="llama3.2",
        created_at=NOW,
        updated_at=NOW,
    )
    return env.drafts.put(draft)


@pytest.fixture
def env(tmp_path, data_paths, bare_remote):
    """Clone + SummaryService with summaries enabled (same bare-remote shape as push_helpers)."""
    base = push_env(tmp_path, data_paths, bare_remote)
    settings_store = SettingsStore(data_paths)
    s = settings_store.load()
    s.summaries.enabled = True
    s.summaries.model = "llama3.2"
    s.notes_repo = NotesRepoSettings(
        remote_url=str(bare_remote), local_path=str(base.clone), branch="main", books_dir="books"
    )
    settings_store.save(s)
    drafts = SummaryDraftStore(data_paths)
    svc = SummaryService(
        settings_store=settings_store,
        store=base.store,
        books=base.books,
        git_factory=lambda: GitPublisher(base.clone, str(bare_remote), "main"),
        drafts=drafts,
        text_client_factory=lambda: FakeText(),
        now=lambda: NOW,
        tz=UTC,
    )
    return SimpleNamespace(
        store=base.store,
        books=base.books,
        drafts=drafts,
        svc=svc,
        clone=base.clone,
        remote=bare_remote,
        paths=data_paths,
        settings_store=settings_store,
    )


def test_push_summary_only_when_all_repo(env):
    _seed_book(env.clone, env.remote)
    _put_draft(env, note_ids=["01REPOA", "01REPOB"])

    res = env.svc.push("dune")

    assert isinstance(res, SummaryPushResult)
    assert res.summary == "created"
    assert res.highlights_written == 0
    assert res.files_changed == ["books/dune.md"]
    assert res.commit_sha == git(env.remote, "rev-parse", "main")
    text = remote_text(env)
    assert "<!-- nt:summary -->" in text
    assert "Lede." in text
    assert git(env.remote, "log", "-1", "--format=%s", "main") == "notes: summary for Dune"
    assert env.drafts.get("dune") is None


def test_push_rejects_empty_draft_body(env):
    from note_taker.summary_common import SummaryInvalidRequest

    _seed_book(env.clone, env.remote)
    _put_draft(env, note_ids=["01REPOA"], body="   \n")

    with pytest.raises(SummaryInvalidRequest) as exc_info:
        env.svc.push("dune")
    assert "empty" in str(exc_info.value).lower()
    assert env.drafts.get("dune") is not None


def _add_approved_batch_note(env, *, slug: str = "dune", text: str = "Batch-only quote") -> tuple:
    env.books.create("Dune", "Frank Herbert", Kind.fiction)
    batch = env.store.create(slug)
    cap = env.store.add_kindle(
        batch.id,
        [Highlight(text=text)],
        slug,
        10,
        None,
        dt(2026, 11, 1, 10),
    )
    cap.status = CaptureStatus.approved
    env.store.update_capture(batch.id, cap)
    batch = env.store.get(batch.id)
    return batch, batch.captures[0], batch.captures[0].highlights[0]


def test_push_blocks_when_batch_sources(env):
    _seed_book(env.clone, env.remote)
    batch, cap, highlight = _add_approved_batch_note(env)
    _put_draft(env, note_ids=["01REPOA", highlight.id])

    with pytest.raises(SummaryNeeds) as exc_info:
        env.svc.push("dune")

    assert exc_info.value.code == "needs_source_push"
    assert exc_info.value.batch_note_count == 1
    assert env.drafts.get("dune") is not None
    assert remote_text(env).count("<!-- nt:summary -->") == 0
    assert env.store.get(batch.id).captures[0].status == CaptureStatus.approved


def test_push_sources_then_summary_one_commit(env):
    _seed_book(env.clone, env.remote)
    before_count = int(git(env.remote, "rev-list", "--count", "main"))
    batch, cap, highlight = _add_approved_batch_note(env)
    _put_draft(env, note_ids=["01REPOA", highlight.id], body="Batch-aware summary.")

    res = env.svc.push("dune", push_sources=True)

    assert res.summary == "created"
    assert res.highlights_written == 1
    assert res.files_changed == ["books/dune.md"]
    text = remote_text(env)
    assert f"<!-- nt:highlight={highlight.id} -->" in text
    assert "Batch-only quote" in text
    assert "<!-- nt:summary -->" in text
    assert "Batch-aware summary." in text
    assert git(env.remote, "rev-list", "--count", "main") == str(before_count + 1)
    assert git(env.remote, "log", "-1", "--format=%s", "main") == (
        "notes: summary for Dune (+1 highlights)"
    )
    assert env.store.get(batch.id).captures[0].status == CaptureStatus.pushed
    assert env.drafts.get("dune") is None


def test_push_replace_requires_flag(env):
    _seed_book(env.clone, env.remote)
    _put_draft(env, note_ids=["01REPOA"], body="First summary.")
    env.svc.push("dune")
    _put_draft(env, note_ids=["01REPOA"], body="Second summary.")

    with pytest.raises(SummaryNeeds) as exc_info:
        env.svc.push("dune")
    assert exc_info.value.code == "needs_replace"
    assert "First summary." in remote_text(env)
    assert env.drafts.get("dune") is not None

    res = env.svc.push("dune", replace=True)
    assert res.summary == "replaced"
    text = remote_text(env)
    assert "Second summary." in text
    assert "First summary." not in text
    assert env.drafts.get("dune") is None


def test_push_needs_replace_when_summary_appears_after_pull(env):
    """Remote gains a summary while the local clone is behind; push must 409, not 500."""
    _seed_book(env.clone, env.remote)
    sibling = env.clone.parent / "sibling"
    GitPublisher(sibling, str(env.remote), "main").clone()
    book = sibling / "books" / "dune.md"
    book.write_text(
        book.read_text(encoding="utf-8") + "\n" + render_summary_section("Remote summary.") + "\n",
        encoding="utf-8",
    )
    git(sibling, "add", "books/dune.md")
    git(sibling, "commit", "-m", "remote summary")
    git(sibling, "push", "origin", "main")

    assert "<!-- nt:summary -->" not in (env.clone / "books" / "dune.md").read_text(encoding="utf-8")
    _put_draft(env, note_ids=["01REPOA"], body="Local draft summary.")

    with pytest.raises(SummaryNeeds) as exc_info:
        env.svc.push("dune")
    assert exc_info.value.code == "needs_replace"
    assert env.drafts.get("dune") is not None
    assert "Remote summary." in remote_text(env)
    assert "Local draft summary." not in remote_text(env)


def test_push_dirty_repo(env):
    _seed_book(env.clone, env.remote)
    _put_draft(env, note_ids=["01REPOA"])
    (env.clone / "books" / "scratch.md").write_text("uncommitted\n", encoding="utf-8")

    with pytest.raises(PushError) as exc_info:
        env.svc.push("dune")

    assert exc_info.value.code == "dirty_repo"
    assert env.drafts.get("dune") is not None
    assert "<!-- nt:summary -->" not in (remote_text(env) or "")
