import logging
from collections.abc import Mapping, Sequence

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from note_taker.api.deps import ApiError
from note_taker.batch_store import BatchNotFound, UnsupportedImage
from note_taker.books import BookNotFound
from note_taker.git_publisher import GitError
from note_taker.push_service import PushError
from note_taker.redact import mask_credentials
from note_taker.summary_ollama import SummaryModelError
from note_taker.summary_common import SummaryDraftNotFound, SummaryInvalidRequest
from note_taker.summary_service import SummaryDisabled, SummaryNeeds

# Every failure leaves the API as {"error": {"code", "message"[, "fields"][, "details"]}}:
# the renderer has one shape to handle, and messages never carry stack traces, file paths
# or credentials. `details` is optional structured data (not a second error channel).

log = logging.getLogger(__name__)

_PUSH_ERROR_STATUS = {
    "dirty_repo": 409,
    "not_cloned": 409,
    "nothing_to_push": 400,
    "git_failed": 502,
    "unknown_book": 422,
    "wrong_branch": 409,
    "remote_mismatch": 409,
    "bookkeeping_failed": 500,
}

_HTTP_CODES = {404: "not_found", 405: "method_not_allowed", 413: "payload_too_large"}


def _error(
    status: int,
    code: str,
    message: str,
    fields: Sequence[str] = (),
    details: Mapping | None = None,
) -> JSONResponse:
    body = {"code": code, "message": message}
    if fields:
        # Additive: lets the UI mark inputs without parsing `message`. Absent (not empty)
        # when nothing is nameable so existing clients and tests see the old shape.
        body["fields"] = list(fields)
    if details:
        body["details"] = dict(details)
    return JSONResponse({"error": body}, status_code=status)


def _validation_message(errors: Sequence[Mapping]) -> str:
    # loc + msg only: pydantic's "input" echo could carry whatever the client sent.
    parts = [
        f"{'.'.join(str(p) for p in e.get('loc', ()))}: {e.get('msg', 'invalid')}" for e in errors
    ]
    return "; ".join(parts) or "invalid request"


def _validation_fields(errors: Sequence[Mapping]) -> list[str]:
    """Dotted input paths pydantic rejected, without the leading `body`, deduplicated in order."""
    paths = []
    for e in errors:
        loc = tuple(e.get("loc", ()))
        if loc[:1] == ("body",):
            loc = loc[1:]
        # A malformed-JSON error locates a character offset, not a field the user can fix.
        if any(isinstance(p, str) for p in loc):
            paths.append(".".join(str(p) for p in loc))
    return list(dict.fromkeys(paths))


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError):
        return _error(exc.status, exc.code, mask_credentials(exc.message), exc.fields, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        errors = exc.errors()
        return _error(422, "invalid_request", _validation_message(errors), _validation_fields(errors))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException):
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(BatchNotFound)
    async def batch_not_found(_: Request, __: BatchNotFound):
        return _error(404, "batch_not_found", "batch not found")

    @app.exception_handler(BookNotFound)
    async def book_not_found(_: Request, __: BookNotFound):
        return _error(404, "book_not_found", "book not found")

    @app.exception_handler(UnsupportedImage)
    async def unsupported_image(_: Request, __: UnsupportedImage):
        return _error(400, "unsupported_type", "only PNG and JPEG images are supported")

    @app.exception_handler(PushError)
    async def push_error(_: Request, exc: PushError):
        status = _PUSH_ERROR_STATUS.get(exc.code, 500)
        if exc.code == "not_cloned":
            # The service's message names the clone path; the UI only needs the remedy.
            message = "the notes repo is not connected; connect it in Settings"
        else:
            message = mask_credentials(str(exc))
        return _error(status, exc.code, message)

    @app.exception_handler(SummaryDisabled)
    async def summary_disabled(_: Request, exc: SummaryDisabled):
        return _error(403, "summaries_disabled", exc.reason)

    @app.exception_handler(SummaryNeeds)
    async def summary_needs(_: Request, exc: SummaryNeeds):
        return _error(409, exc.code, exc.message)

    @app.exception_handler(SummaryDraftNotFound)
    async def summary_draft_not_found(_: Request, exc: SummaryDraftNotFound):
        return _error(404, "draft_not_found", str(exc) or "summary draft not found")

    @app.exception_handler(SummaryInvalidRequest)
    async def summary_invalid_request(_: Request, exc: SummaryInvalidRequest):
        return _error(422, "invalid_request", str(exc) or "invalid summary request")

    @app.exception_handler(SummaryModelError)
    async def summary_model_error(_: Request, exc: SummaryModelError):
        return _error(502, "summary_model_failed", str(exc) or "summary model failed")

    @app.exception_handler(GitError)
    async def git_error(_: Request, exc: GitError):
        log.warning("git failed: %s", mask_credentials(exc.stderr.strip()))
        return _error(502, "git_failed", mask_credentials(exc.stderr.strip()) or "git failed")

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        # Details go to the log only; messages must not leak paths or stack traces.
        log.error("unhandled error", exc_info=exc)
        return _error(500, "internal_error", "internal error; see the backend log")
