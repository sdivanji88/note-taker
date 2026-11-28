"""Gate, list, generate, edit, and push local book summaries."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from pathlib import Path
from typing import NoReturn

from note_taker.batch_store import BatchStore
from note_taker.books import BookCatalog, BookNotFound
from note_taker.git_publisher import GitError, GitPublisher, same_remote
from note_taker.markdown_writer import (
    append_highlights,
    existing_marker_ids,
    has_summary,
    upsert_summary,
)
from note_taker.models import (
    Capture,
    CaptureStatus,
    Highlight,
    NoteSource,
    SelectableNote,
    Settings,
    SummarizableBook,
    SummaryDraft,
)
from note_taker.paths import DataPaths
from note_taker.push_service import PushError, push_lock
from note_taker.redact import mask_credentials
from note_taker.settings_store import SettingsStore
from note_taker.summary_draft_store import SummaryDraftStore
from note_taker.summary_notes import collect_notes, list_summarizable_books
from note_taker.summary_ollama import OllamaTextClient, SummaryModelError
from note_taker.summary_prompt import build_prompt

log = logging.getLogger(__name__)


class SummaryDisabled(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class SummaryNeeds(Exception):
    """User confirmation needed, or a push precondition failed.

    code: needs_replace | needs_source_push | plus PushError codes when wrapped.
    """

    def __init__(self, code: str, message: str, *, batch_note_count: int = 0):
        super().__init__(message or code)
        self.code = code
        self.message = message
        self.batch_note_count = batch_note_count


@dataclass
class SummaryPushResult:
    commit_sha: str
    files_changed: list[str]
    highlights_written: int
    summary: str  # 'created' | 'replaced' | 'unchanged'


def _detail(exc: BaseException) -> str:
    return exc.stderr.strip() if isinstance(exc, GitError) else str(exc)


class SummaryService:
    def __init__(
        self,
        paths: DataPaths,
        settings_store: SettingsStore,
        store: BatchStore,
        books: BookCatalog,
        git_factory: Callable[[], GitPublisher],
        drafts: SummaryDraftStore,
        text_client_factory: Callable[[], OllamaTextClient],
        now: Callable[[], datetime],
        tz: tzinfo,
    ):
        self._paths = paths
        self._settings_store = settings_store
        self._store = store
        self._books = books
        # Held for Task 8 push; unused by generate/edit.
        self._git_factory = git_factory
        self._drafts = drafts
        self._text_client_factory = text_client_factory
        self._now = now
        self._tz = tz

    def _settings(self) -> Settings:
        return self._settings_store.load()

    def require_enabled(self) -> None:
        s = self._settings()
        if not s.summaries.enabled:
            raise SummaryDisabled("Summaries are off. Enable them in Settings.")
        if not s.summaries.model.strip():
            raise SummaryDisabled("Set an Ollama text model in Settings.")

    def status(self) -> dict:
        s = self._settings()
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
        return list_summarizable_books(books=self._books, store=self._store)

    def list_notes(self, slug: str) -> list[SelectableNote]:
        path = self._books.book_path(slug)
        return collect_notes(
            book_slug=slug,
            book_path=path if path.is_file() else None,
            store=self._store,
        )

    def get_draft(self, slug: str) -> SummaryDraft | None:
        return self._drafts.get(slug)

    def generate(self, slug: str, note_ids: list[str]) -> SummaryDraft:
        self.require_enabled()
        notes = self._resolve_notes(slug, note_ids)
        title = self._book_title(slug)
        prompt = build_prompt(book_title=title, notes=notes)
        model = self._settings().summaries.model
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
        with push_lock:
            self.require_enabled()
            draft = self._drafts.get(slug)
            if draft is None:
                raise LookupError(f"no summary draft for {slug}")
            notes = self._resolve_notes(slug, draft.selected_note_ids)

            batch_notes = [n for n in notes if n.source == NoteSource.batch]
            if batch_notes and not push_sources:
                n = len(batch_notes)
                raise SummaryNeeds(
                    "needs_source_push",
                    f"{n} selected note(s) are still in a batch; push them first "
                    "or confirm push_sources.",
                    batch_note_count=n,
                )

            path = self._books.book_path(slug)
            if path.is_file() and has_summary(path.read_text(encoding="utf-8")) and not replace:
                raise SummaryNeeds(
                    "needs_replace",
                    "This book already has a summary; confirm replace to overwrite it.",
                )

            settings = self._settings()
            books_dir = settings.notes_repo.books_dir
            git = self._git_factory()
            self._check_repo(git, books_dir, settings)

            title = self._book_title(slug)
            log.info(
                "summary push started slug=%s batch_notes=%d replace=%s",
                slug, len(batch_notes), replace,
            )
            try:
                result = self._publish_summary(
                    git, slug, path, draft.body, notes=batch_notes if push_sources else [],
                    replace=replace, books_dir=books_dir, title=title,
                )
            except Exception:
                log.error("summary push failed slug=%s", slug, exc_info=True)
                raise

            self._drafts.delete(slug)
            log.info(
                "summary push done slug=%s commit=%s highlights=%d summary=%s",
                slug, result.commit_sha, result.highlights_written, result.summary,
            )
            return result

    def _publish_summary(
        self,
        git: GitPublisher,
        slug: str,
        path: Path,
        body: str,
        *,
        notes: list[SelectableNote],
        replace: bool,
        books_dir: str,
        title: str,
    ) -> SummaryPushResult:
        pre: str | None = None
        attempted: list[Path] = []
        try:
            pre = git.head()
            git.pull_rebase()
            pre = git.head()

            book = self._books.get(slug)
            written_ids: list[str] = []
            if notes:
                items = self._batch_items(notes)
                attempted.append(path)
                written_ids = append_highlights(path, book, items, self._tz)

            attempted.append(path)
            summary_status = upsert_summary(path, book, body, replace=replace)

            changed: list[Path] = []
            files: list[str] = []
            if written_ids or summary_status != "unchanged":
                changed.append(path)
                files.append(Path(books_dir, f"{slug}.md").as_posix())

            if changed:
                msg = f"notes: summary for {title}"
                if written_ids:
                    msg += f" (+{len(written_ids)} highlights)"
                git.commit(changed, msg)
            git.push()

            if written_ids:
                self._mark_captures_pushed(notes, path)

            return SummaryPushResult(
                commit_sha=git.head(),
                files_changed=files,
                highlights_written=len(written_ids),
                summary=summary_status,
            )
        except Exception as exc:  # noqa: BLE001  # any failure must roll back; re-raises
            self._rollback(git, slug, pre, attempted, exc)

    def _batch_items(
        self, notes: list[SelectableNote]
    ) -> list[tuple[Capture, Highlight]]:
        items: list[tuple[Capture, Highlight]] = []
        for note in notes:
            if not note.batch_id or not note.capture_id:
                raise ValueError(f"batch note {note.id} missing batch/capture id")
            batch = self._store.get(note.batch_id)
            capture = next((c for c in batch.captures if c.id == note.capture_id), None)
            if capture is None:
                raise ValueError(f"capture {note.capture_id} not found in batch {note.batch_id}")
            highlight = next((h for h in capture.highlights if h.id == note.id), None)
            if highlight is None:
                raise ValueError(f"highlight {note.id} not found on capture {note.capture_id}")
            items.append((capture, highlight))
        return items

    def _mark_captures_pushed(self, notes: list[SelectableNote], book_path: Path) -> None:
        """Mark a capture pushed only when every highlight id is now in the book file markers."""
        try:
            markers = existing_marker_ids(
                book_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
            )
        except OSError:
            log.warning("could not read markers for bookkeeping at %s", book_path, exc_info=True)
            return

        # One capture may contribute several selected notes; process each capture once.
        seen: set[tuple[str, str]] = set()
        for note in notes:
            if not note.batch_id or not note.capture_id:
                continue
            key = (note.batch_id, note.capture_id)
            if key in seen:
                continue
            seen.add(key)
            batch_id, capture_id = key

            def mark(b, cid=capture_id, ids=markers):
                for c in b.captures:
                    if c.id != cid:
                        continue
                    if all(h.id in ids for h in c.highlights):
                        c.status = CaptureStatus.pushed
                    break

            try:
                self._store.modify(batch_id, mark, touch=True)
            except Exception:
                log.warning(
                    "could not mark capture=%s pushed after summary push", capture_id,
                    exc_info=True,
                )

    def _check_repo(self, git: GitPublisher, books_dir: str, settings: Settings) -> None:
        # Same refusal codes as PushService._check_repo (dirty / not cloned / branch / remote).
        if not git.is_cloned():
            raise PushError("not_cloned", f"notes repo is not cloned at {git.repo_dir}")
        try:
            dirty = git.is_dirty(books_dir)
        except GitError as exc:
            raise PushError("git_failed", _detail(exc)) from exc
        if dirty:
            raise PushError("dirty_repo", "notes repo has uncommitted changes")
        if (problem := self._clone_mismatch(git, settings)) is not None:
            raise problem

    def _clone_mismatch(self, git: GitPublisher, settings: Settings) -> PushError | None:
        repo = settings.notes_repo
        try:
            branch = git.current_branch()
            origin = git.origin_url() if repo.remote_url else None
        except GitError as exc:
            return PushError("git_failed", _detail(exc))
        if branch != repo.branch:
            where = f"on {branch}" if branch else "on a detached HEAD"
            return PushError(
                "wrong_branch",
                mask_credentials(
                    f"the notes clone is {where}; check out {repo.branch} "
                    "or change the branch in Settings"
                ),
            )
        if repo.remote_url and not same_remote(origin or "", repo.remote_url):
            return PushError(
                "remote_mismatch",
                mask_credentials(
                    f"the notes clone's origin is {origin or 'not set'}, but Settings say "
                    f"{repo.remote_url}; fix origin in the clone or change the remote in Settings"
                ),
            )
        return None

    def _rollback(
        self,
        git: GitPublisher,
        slug: str,
        pre: str | None,
        attempted: list[Path],
        exc: Exception,
    ) -> NoReturn:
        detail = _detail(exc)
        if pre is not None:
            try:
                git.rollback(pre, attempted)
            except Exception as rb_exc:  # noqa: BLE001
                log.error("summary push rollback failed slug=%s: %s", slug, _detail(rb_exc))
                detail = f"{detail}\nrollback failed: {_detail(rb_exc)}"
        if isinstance(exc, GitError):
            raise PushError("git_failed", detail) from exc
        if isinstance(exc, PushError):
            raise exc
        raise exc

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
