"""Gate, list, generate, and edit local book summaries (push lives in summary_publish)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, tzinfo

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog, BookNotFound
from note_taker.git_publisher import GitPublisher
from note_taker.models import SelectableNote, SummarizableBook, SummaryDraft
from note_taker.settings_store import SettingsStore
from note_taker.summary_draft_store import SummaryDraftStore
from note_taker.summary_notes import collect_notes, list_summarizable_books
from note_taker.summary_ollama import OllamaTextClient, SummaryModelError
from note_taker.summary_prompt import build_prompt
from note_taker.summary_publish import (
    SummaryDisabled,
    SummaryNeeds,
    SummaryPushResult,
    publish_summary,
)

# Re-export for API handlers and tests that import from this module.
__all__ = [
    "SummaryDisabled",
    "SummaryNeeds",
    "SummaryPushResult",
    "SummaryService",
]

log = logging.getLogger(__name__)


class SummaryService:
    def __init__(
        self,
        settings_store: SettingsStore,
        store: BatchStore,
        books: BookCatalog,
        git_factory: Callable[[], GitPublisher],
        drafts: SummaryDraftStore,
        text_client_factory: Callable[[], OllamaTextClient],
        now: Callable[[], datetime],
        tz: tzinfo,
    ):
        self._settings_store = settings_store
        self._store = store
        self._books = books
        self._git_factory = git_factory
        self._drafts = drafts
        self._text_client_factory = text_client_factory
        self._now = now
        self._tz = tz

    def require_enabled(self) -> None:
        s = self._settings_store.load()
        if not s.summaries.enabled:
            raise SummaryDisabled("Summaries are off. Enable them in Settings.")
        if not s.summaries.model.strip():
            raise SummaryDisabled("Set an Ollama text model in Settings.")

    def status(self) -> dict:
        s = self._settings_store.load()
        enabled = s.summaries.enabled
        model = s.summaries.model
        if not enabled:
            reason: str | None = "Summaries are off. Enable them in Settings."
        elif not model.strip():
            reason = "Set an Ollama text model in Settings."
        else:
            reason = None
        return {"enabled": enabled, "model": model, "disabled_reason": reason}

    def list_books(self) -> list[SummarizableBook]:
        self.require_enabled()
        return list_summarizable_books(books=self._books, store=self._store)

    def list_notes(self, slug: str) -> list[SelectableNote]:
        self.require_enabled()
        path = self._books.book_path(slug)
        return collect_notes(
            book_slug=slug,
            book_path=path if path.is_file() else None,
            store=self._store,
        )

    def get_draft(self, slug: str) -> SummaryDraft | None:
        self.require_enabled()
        return self._drafts.get(slug)

    def generate(self, slug: str, note_ids: list[str]) -> SummaryDraft:
        self.require_enabled()
        notes = self._resolve_notes(slug, note_ids)
        title = self._book_title(slug)
        prompt = build_prompt(book_title=title, notes=notes)
        model = self._settings_store.load().summaries.model
        try:
            body = self._text_client_factory().generate(prompt)
        except SummaryModelError:
            # Keep the previous draft so a flaky model does not wipe user work.
            log.warning("summary generate failed slug=%s; keeping previous draft", slug)
            raise

        now = self._now()
        previous = self._drafts.get(slug)
        draft = SummaryDraft(
            book_slug=slug,
            selected_note_ids=list(note_ids),
            body=body,
            model=model,
            created_at=previous.created_at if previous else now,
            updated_at=now,
        )
        return self._drafts.put(draft)

    def update_draft(self, slug: str, body: str) -> SummaryDraft:
        self.require_enabled()
        previous = self._drafts.get(slug)
        if previous is None:
            raise LookupError(f"no summary draft for {slug}")
        draft = previous.model_copy(update={"body": body, "updated_at": self._now()})
        return self._drafts.put(draft)

    def regenerate(self, slug: str) -> SummaryDraft:
        previous = self._drafts.get(slug)
        if previous is None:
            raise LookupError(f"no summary draft for {slug}")
        return self.generate(slug, previous.selected_note_ids)

    def push(
        self, slug: str, *, replace: bool = False, push_sources: bool = False
    ) -> SummaryPushResult:
        return publish_summary(
            slug=slug,
            replace=replace,
            push_sources=push_sources,
            settings_store=self._settings_store,
            store=self._store,
            books=self._books,
            git_factory=self._git_factory,
            drafts=self._drafts,
            tz=self._tz,
        )

    def _book_title(self, slug: str) -> str:
        try:
            return self._books.get(slug).title
        except BookNotFound:
            return slug

    def _resolve_notes(self, slug: str, note_ids: list[str]) -> list[SelectableNote]:
        if not note_ids:
            raise ValueError("no notes selected")
        by_id = {n.id: n for n in self.list_notes(slug)}
        missing = [nid for nid in note_ids if nid not in by_id]
        if missing:
            raise ValueError(f"unknown note ids: {', '.join(missing)}")
        # Preserve the caller's selection order for the prompt.
        return [by_id[nid] for nid in note_ids]
