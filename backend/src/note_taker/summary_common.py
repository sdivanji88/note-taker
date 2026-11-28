"""Shared summary helpers — one owner for gate, note selection, and book title lookup."""

from __future__ import annotations

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog, BookNotFound
from note_taker.models import SelectableNote, Settings
from note_taker.settings_store import SettingsStore
from note_taker.summary_notes import collect_notes

_OFF = "Summaries are off. Enable them in Settings."
_NO_MODEL = "Set an Ollama text model in Settings."


class SummaryDisabled(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class SummaryDraftNotFound(Exception):
    """No local draft for the requested book slug."""


class SummaryInvalidRequest(Exception):
    """Caller sent an empty selection, unknown note ids, or similar."""


def disabled_reason(settings: Settings) -> str | None:
    if not settings.summaries.enabled:
        return _OFF
    if not settings.summaries.model.strip():
        return _NO_MODEL
    return None


def require_summaries_enabled(settings_store: SettingsStore) -> None:
    reason = disabled_reason(settings_store.load())
    if reason is not None:
        raise SummaryDisabled(reason)


def book_title(books: BookCatalog, slug: str) -> str:
    try:
        return books.get(slug).title
    except BookNotFound:
        return slug


def resolve_selected_notes(
    books: BookCatalog, store: BatchStore, slug: str, note_ids: list[str]
) -> list[SelectableNote]:
    if not note_ids:
        raise SummaryInvalidRequest("no notes selected")
    path = books.book_path(slug)
    pool = collect_notes(
        book_slug=slug,
        book_path=path if path.is_file() else None,
        store=store,
    )
    by_id = {n.id: n for n in pool}
    missing = [nid for nid in note_ids if nid not in by_id]
    if missing:
        raise SummaryInvalidRequest(f"unknown note ids: {', '.join(missing)}")
    # Preserve the caller's selection order for the prompt / push.
    return [by_id[nid] for nid in note_ids]
