import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import tzinfo
from pathlib import Path
from typing import NoReturn

from note_taker.batch_store import BatchNotFound, BatchStore
from note_taker.books import BookCatalog, BookNotFound
from note_taker.events import EventBus
from note_taker.git_publisher import GitError, GitPublisher, same_remote
from note_taker.markdown_writer import append_highlights, existing_marker_ids
from note_taker.models import (
    Batch,
    BatchStatus,
    Book,
    Capture,
    CaptureStatus,
    Highlight,
    NotesRepoSettings,
    Settings,
)
from note_taker.redact import mask_credentials

log = logging.getLogger(__name__)

# One clone, one working tree: two pushes interleaving pull/write/commit would
# corrupt each other's rollback, so every push (and recovery) is serialized.
_PUSH_LOCK = threading.Lock()
# Public alias for SummaryService (and any other git write path) to share the lock.
push_lock = _PUSH_LOCK

_SYNC_TIMEOUT_S = 10.0

_Group = tuple[Book, list[tuple[Capture, Highlight]]]


class PushError(Exception):
    """code is one of: dirty_repo, not_cloned, nothing_to_push, unknown_book, git_failed,
    wrong_branch, remote_mismatch, bookkeeping_failed (pushed, but the batch could not be updated)."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


@dataclass
class PushResult:
    commit_sha: str
    files_changed: list[str]
    highlights_written: int
    batch_deleted: bool


def git_detail(exc: BaseException) -> str:
    """Stderr for GitError, else str(exc) — shared by every git write path."""
    return exc.stderr.strip() if isinstance(exc, GitError) else str(exc)


# Keep the private name so existing call sites inside this module stay short.
_detail = git_detail


def check_repo(git: GitPublisher, books_dir: str, notes_repo: NotesRepoSettings) -> None:
    """Refuse a write when the clone is missing, dirty, on the wrong branch, or wrong remote.

    Shared by batch push and summary push so refusal codes stay one place.
    """
    if not git.is_cloned():
        raise PushError("not_cloned", f"notes repo is not cloned at {git.repo_dir}")
    try:
        dirty = git.is_dirty(books_dir)
    except GitError as exc:
        raise PushError("git_failed", git_detail(exc)) from exc
    if dirty:
        # Never reset the user's work away; they must commit or discard it themselves.
        raise PushError("dirty_repo", "notes repo has uncommitted changes")
    if (problem := clone_mismatch(git, notes_repo)) is not None:
        raise problem


def clone_mismatch(git: GitPublisher, notes_repo: NotesRepoSettings) -> PushError | None:
    """Branch/remote mismatch for a live clone, or git_failed. None when fine."""
    # Pushing does `HEAD:refs/heads/<branch>`, so from any other branch it would
    # publish that branch's commits to the configured one; and an `origin` other
    # than the configured remote would publish to a repo the user did not pick.
    try:
        branch = git.current_branch()
        origin = git.origin_url() if notes_repo.remote_url else None
    except GitError as exc:
        return PushError("git_failed", git_detail(exc))
    if branch != notes_repo.branch:
        where = f"on {branch}" if branch else "on a detached HEAD"
        return PushError(
            "wrong_branch",
            mask_credentials(
                f"the notes clone is {where}; check out {notes_repo.branch} "
                "or change the branch in Settings"
            ),
        )
    if notes_repo.remote_url and not same_remote(origin or "", notes_repo.remote_url):
        return PushError(
            "remote_mismatch",
            mask_credentials(
                f"the notes clone's origin is {origin or 'not set'}, but Settings say "
                f"{notes_repo.remote_url}; fix origin in the clone or change the remote in Settings"
            ),
        )
    return None


def rollback_failed_push(
    git: GitPublisher,
    *,
    log_label: str,
    log_id: str,
    pre: str | None,
    attempted: list[Path],
    exc: Exception,
) -> NoReturn:
    """Roll the clone back to `pre` (when known) and re-raise as PushError for GitError."""
    detail = git_detail(exc)
    if pre is not None:
        try:
            git.rollback(pre, attempted)
        except Exception as rb_exc:  # noqa: BLE001  # reported with the original error, not swallowed
            # Report both: the user needs the original cause and to know the clone
            # may need manual attention before the next push.
            log.error("rollback failed %s=%s: %s", log_label, log_id, git_detail(rb_exc))
            detail = f"{detail}\nrollback failed: {git_detail(rb_exc)}"
    if isinstance(exc, GitError):
        raise PushError("git_failed", detail) from exc
    if isinstance(exc, PushError):
        raise exc
    raise exc


def _section_key(capture: Capture, batch: Batch) -> tuple:
    # Everything that determines the markdown sections written for a capture
    # (and the file they go to); if any of it changes, the repo copy is stale.
    return (
        tuple((h.id, h.text, h.note) for h in capture.highlights),
        capture.page,
        capture.chapter,
        capture.captured_at,
        capture.book_slug or batch.default_book_slug,
    )


def _set_status(status: BatchStatus) -> Callable[[Batch], None]:
    def change(batch: Batch) -> None:
        batch.status = status

    return change


class PushService:
    """Turns a batch's approved captures into one commit on the notes repo.

    Safe to retry at any point: markdown sections carry highlight markers so a
    re-run never writes a highlight twice, and recover() reconciles batches left
    in `pushing` by a crash against what actually reached the remote.
    """

    def __init__(
        self,
        store: BatchStore,
        books: BookCatalog,
        git_factory: Callable[[], GitPublisher],
        settings: Callable[[], Settings],
        events: EventBus,
        tz: tzinfo,
    ):
        self._store = store
        self._books = books
        self._git_factory = git_factory
        self._settings = settings
        self._events = events
        self._tz = tz

    def push(self, batch_id: str) -> PushResult:
        with _PUSH_LOCK:
            git = self._git_factory()
            books_dir = self._settings().notes_repo.books_dir
            check_repo(git, books_dir, self._settings().notes_repo)
            # Snapshot and the `pushing` flag are taken under one store lock hold: from
            # then on the API refuses edits, so what we write is exactly what was reviewed.
            batch = self._store.modify(batch_id, _set_status(BatchStatus.pushing), touch=False)
            try:
                approved = [c for c in batch.captures if c.status == CaptureStatus.approved]
                if not approved:
                    raise PushError("nothing_to_push", "no approved captures in this batch")
                # Resolved before anything is written, so an unknown book fails cleanly.
                groups = self._group_by_book(batch, approved)
            except BaseException:
                self._store.modify(batch_id, _set_status(BatchStatus.open), touch=False)
                raise

            log.info("push started batch=%s captures=%d", batch_id, len(approved))
            self._progress(batch_id, "started")
            try:
                sha, files, written = self._publish(git, batch_id, groups, books_dir)
            except BaseException as exc:
                # Whatever failed, the batch must not be left stuck in `pushing`;
                # captures were never changed, so they are still `approved`.
                self._store.modify(batch_id, _set_status(BatchStatus.open), touch=False)
                code = exc.code if isinstance(exc, PushError) else "error"
                self._progress(batch_id, "failed", code=code)
                raise

            return self._finish_batch(batch, approved, sha, files, written)

    def _finish_batch(
        self, batch: Batch, approved: list[Capture], sha: str, files: list[str], written: int
    ) -> PushResult:
        """Bookkeeping after the remote has the commit: nothing here may undo the push.

        The highlights are already published, so failures are reported (or only logged)
        but never rolled back. Retrying is safe: markers make the rewrite a no-op and
        pushing an up-to-date HEAD does nothing.
        """
        batch_id = batch.id
        written_as = {c.id: _section_key(c, batch) for c in approved}

        def finish(b: Batch) -> None:
            # Inside the store lock, so comparison and status write are atomic. A capture
            # the user edited, discarded or removed since we read it is not what we wrote:
            # it stays as it is on disk, and a later push appends any new highlight ids
            # (markers keep the already-written ones from being duplicated).
            for c in b.captures:
                if (
                    c.status == CaptureStatus.approved
                    and written_as.get(c.id) == _section_key(c, b)
                ):
                    c.status = CaptureStatus.pushed
            b.status = BatchStatus.open

        gone = False
        try:
            self._store.modify(batch_id, finish, touch=True)
        except BatchNotFound:
            # Discarded while we pushed: nothing is left to mark, which is the same end
            # state a successful finish-and-delete reaches.
            gone = True
        except Exception as exc:  # noqa: BLE001  # any failure here has the same remedy: push again
            self._bookkeeping_failed(batch_id, sha, exc)
        deleted = self._tidy_after_push(batch_id) or gone
        self._progress(batch_id, "done")
        log.info(
            "push done batch=%s commit=%s highlights=%d files=%d deleted=%s",
            batch_id, sha, written, len(files), deleted,
        )
        return PushResult(
            commit_sha=sha, files_changed=files, highlights_written=written,
            batch_deleted=deleted,
        )

    def _bookkeeping_failed(self, batch_id: str, sha: str, exc: Exception) -> NoReturn:
        log.error(
            "pushed but bookkeeping failed batch=%s commit=%s", batch_id, sha, exc_info=exc
        )
        try:
            self._store.modify(batch_id, _set_status(BatchStatus.open), touch=False)
        except BatchNotFound:
            pass  # the batch is gone, so there is nothing left to unstick
        except Exception:  # recover() reopens a `pushing` batch at next start
            log.warning(
                "could not reopen batch=%s after bookkeeping failure; recover() will", batch_id,
                exc_info=True,
            )
        self._progress(batch_id, "failed", code="bookkeeping_failed")
        raise PushError(
            "bookkeeping_failed",
            f"Your highlights were pushed (commit {sha[:7]}) but the app could not update "
            "this batch. Push again to finish; nothing will be duplicated.",
        ) from exc

    def _tidy_after_push(self, batch_id: str) -> bool:
        """Housekeeping that is nice to have; returns whether the batch was deleted.

        Failures are logged, not raised: the push succeeded, and a leftover pending
        book or finished batch is cleaned up by the next push or the janitor.
        """
        try:
            self._books.prune_pending()
        except Exception:
            log.warning("could not prune pending books after push batch=%s", batch_id, exc_info=True)
        try:
            # Re-checked under the store lock: an upload may land after finish().
            return self._store.delete_if(batch_id, lambda b: b.is_finished())
        except Exception:
            log.warning("could not delete finished batch=%s after push", batch_id, exc_info=True)
            return False

    def recover(self) -> None:
        with _PUSH_LOCK:
            stuck = [b for b in self._store.list() if b.status == BatchStatus.pushing]
            if not stuck:
                return
            git = self._git_factory()
            books_dir = self._settings().notes_repo.books_dir
            try:
                # Lifespan runs recover before /ping; Electron kills the backend after
                # 20s. The default network timeout is 60s — use the short sync budget.
                git.fetch(timeout_s=_SYNC_TIMEOUT_S)
                fetched = True
            except GitError as exc:
                # Can't see the remote: reopen with captures still approved. A later
                # push is idempotent, so nothing is lost by not marking them here.
                log.warning("recover: fetch failed, reopening without reconciling: %s", _detail(exc))
                fetched = False
            for batch in stuck:
                landed = self._landed_captures(git, batch, books_dir) if fetched else set()
                self._reopen_with_pushed(batch.id, landed)

    def sync(self) -> None:
        """Best-effort pull so the book picker sees books pushed from elsewhere.

        Never raises and never waits: if a push holds the clone, or the clone is
        missing or dirty, the local copy is good enough for a listing.
        """
        if not _PUSH_LOCK.acquire(blocking=False):
            return
        try:
            git = self._git_factory()
            if not git.is_cloned() or git.is_dirty(self._settings().notes_repo.books_dir):
                return
            if (problem := clone_mismatch(git, self._settings().notes_repo)) is not None:
                # Never rebase a branch the user checked out for their own work.
                log.info("repo sync skipped: %s", problem)
                return
            # Short timeout: this runs inside GET /books, which the UI waits on.
            git.pull_rebase(timeout_s=_SYNC_TIMEOUT_S)
        except GitError as exc:
            log.info("repo sync skipped: %s", _detail(exc))
        finally:
            _PUSH_LOCK.release()

    def clone_problem(self) -> PushError | None:
        """Why a push from the existing clone would be refused for branch/remote reasons.

        None when the clone is missing (that is "not connected", reported elsewhere) or
        fine. The message is already credential-masked and names actual and expected.
        Shown on /health so the user sees it before a push fails; sync() keeps logging
        the same condition at info level because it is routine there, not a warning.

        None while a push or sync holds the clone too: mid pull --rebase HEAD is briefly
        detached, and /health polling must not flash a false wrong_branch at the user.
        """
        if not _PUSH_LOCK.acquire(blocking=False):
            return None
        try:
            git = self._git_factory()
            return clone_mismatch(git, self._settings().notes_repo) if git.is_cloned() else None
        finally:
            _PUSH_LOCK.release()

    def _group_by_book(self, batch: Batch, captures: list[Capture]) -> dict[str, _Group]:
        groups: dict[str, _Group] = {}
        for c in captures:
            slug = c.book_slug or batch.default_book_slug
            if slug not in groups:
                try:
                    if not slug:
                        raise BookNotFound(slug)
                    book = self._books.get(slug)
                except BookNotFound:
                    raise PushError(
                        "unknown_book", f"capture {c.id} has no known book ({slug!r})"
                    ) from None
                groups[slug] = (book, [])
            groups[slug][1].extend((c, h) for h in c.highlights)
        return groups

    def _publish(
        self, git: GitPublisher, batch_id: str, groups: dict[str, _Group], books_dir: str
    ) -> tuple[str, list[str], int]:
        pre: str | None = None
        attempted: list[Path] = []
        try:
            pre = git.head()
            self._progress(batch_id, "pulling")
            git.pull_rebase()
            pre = git.head()

            self._progress(batch_id, "writing")
            changed: list[Path] = []
            files: list[str] = []
            titles: list[str] = []
            written = 0
            for slug, (book, items) in groups.items():
                path = self._books.book_path(slug)
                # Recorded before writing so a write that dies halfway is still rolled back.
                attempted.append(path)
                ids = append_highlights(path, book, items, self._tz)
                if ids:
                    changed.append(path)
                    files.append(Path(books_dir, f"{slug}.md").as_posix())
                    titles.append(book.title)
                    written += len(ids)

            if changed:
                self._progress(batch_id, "committing")
                titles.sort(key=str.lower)
                git.commit(
                    changed,
                    f"notes: {written} highlights from {', '.join(titles)}\n\n"
                    f"Note-Taker-Batch: {batch_id}",
                )
            # Even with nothing new written: a crash between commit and push leaves a
            # local commit whose markers make the retry write nothing, and it still
            # has to reach the remote. Pushing an up-to-date HEAD is a no-op.
            self._progress(batch_id, "pushing")
            git.push()
            return git.head(), files, written
        except Exception as exc:  # noqa: BLE001  # any failure (not just git) must roll back; re-raises
            log.error("push failed batch=%s: %s", batch_id, _detail(exc))
            rollback_failed_push(
                git,
                log_label="batch",
                log_id=batch_id,
                pre=pre,
                attempted=attempted,
                exc=exc,
            )

    def _landed_captures(self, git: GitPublisher, batch: Batch, books_dir: str) -> set[str]:
        remote_markers: dict[str, set[str]] = {}
        landed = set()
        for c in batch.captures:
            slug = c.book_slug or batch.default_book_slug
            if c.status != CaptureStatus.approved or not slug or not c.highlights:
                continue
            if slug not in remote_markers:
                text = git.remote_file(Path(books_dir, f"{slug}.md").as_posix())
                remote_markers[slug] = existing_marker_ids(text) if text else set()
            if all(h.id in remote_markers[slug] for h in c.highlights):
                landed.add(c.id)
        return landed

    def _reopen_with_pushed(self, batch_id: str, landed: set[str]) -> None:
        def change(b: Batch) -> None:
            for c in b.captures:
                if c.id in landed:
                    c.status = CaptureStatus.pushed
            b.status = BatchStatus.open

        # touch=False: recovery is background work and must not extend expiry.
        self._store.modify(batch_id, change, touch=False)
        deleted = self._store.delete_if(batch_id, lambda b: b.is_finished())
        log.info(
            "recovered batch=%s pushed=%d deleted=%s", batch_id, len(landed), deleted
        )

    def _progress(self, batch_id: str, stage: str, **extra) -> None:
        self._events.publish(batch_id, "batch.push_progress", {"stage": stage, **extra})
