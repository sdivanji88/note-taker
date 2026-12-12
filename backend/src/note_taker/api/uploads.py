from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import Request

from note_taker.api.deps import ApiError

# The form field the renderer sends photos under (accept the PHP-style name too).
_FILE_FIELDS = {"files", "files[]"}
# Fiction / non-fiction. Capped so a mis-named text blob cannot grow with the body.
_KIND_FIELD = "kind"
_KIND_MAX = 64


@dataclass
class UploadedFile:
    filename: str
    data: bytes = b""
    # Set once the part passes the size cap; its bytes are dropped, not kept.
    too_large: bool = False
    # Media type only, lowercased, without parameters. Empty when the part omitted it.
    content_type: str = ""


@dataclass
class _Part:
    headers: dict[bytes, bytes] = field(default_factory=dict)
    is_file: bool = False
    is_field: bool = False
    name: str = ""
    filename: str = ""
    content_type: str = ""
    data: bytearray = field(default_factory=bytearray)
    too_large: bool = False


class _Collector:
    """python-multipart callbacks that keep file parts, each capped at max_bytes.

    Starlette's form parser spools every part in full; this stops buffering a part the
    moment it passes the cap. The only non-file value retained is `kind` (a few bytes).
    Every other field is discarded as it arrives.
    """

    def __init__(self, max_bytes: int):
        self._max = max_bytes
        self._part = _Part()
        self._header_name = b""
        self._header_value = b""
        self.finished: list[UploadedFile] = []
        self.fields: dict[str, str] = {}

    def callbacks(self) -> dict:
        return {
            "on_part_begin": self._begin,
            "on_header_field": self._header_field,
            "on_header_value": self._header_val,
            "on_header_end": self._header_end,
            "on_headers_finished": self._headers_done,
            "on_part_data": self._data,
            "on_part_end": self._end,
        }

    def _begin(self) -> None:
        self._part = _Part()

    def _header_field(self, data: bytes, start: int, end: int) -> None:
        self._header_name += data[start:end]

    def _header_val(self, data: bytes, start: int, end: int) -> None:
        self._header_value += data[start:end]

    def _header_end(self) -> None:
        self._part.headers[self._header_name.lower()] = self._header_value
        self._header_name = self._header_value = b""

    def _headers_done(self) -> None:
        _, options = parse_options_header(self._part.headers.get(b"content-disposition", b""))
        name = options.get(b"name", b"").decode("utf-8", "replace")
        self._part.name = name
        if name in _FILE_FIELDS and b"filename" in options:
            self._part.is_file = True
            self._part.filename = options[b"filename"].decode("utf-8", "replace")
            self._part.content_type = _media_type(self._part.headers.get(b"content-type", b""))
        elif name == _KIND_FIELD and b"filename" not in options:
            self._part.is_field = True

    def _data(self, data: bytes, start: int, end: int) -> None:
        part = self._part
        if part.is_file:
            self._append(part, data, start, end, self._max)
        elif part.is_field:
            self._append(part, data, start, end, _KIND_MAX)

    def _append(self, part: _Part, data: bytes, start: int, end: int, limit: int) -> None:
        if part.too_large:
            return
        if len(part.data) + (end - start) > limit:
            part.too_large = True
            part.data = bytearray()  # release what was read so far
            return
        part.data += data[start:end]

    def _end(self) -> None:
        part = self._part
        if part.is_file:
            self.finished.append(
                UploadedFile(part.filename, bytes(part.data), part.too_large, part.content_type)
            )
        elif part.is_field and not part.too_large:
            self.fields[part.name] = bytes(part.data).decode("utf-8", "replace").strip()
        self._part = _Part()


class UploadSession:
    """One multipart body.

    Iterate to receive each file as its part completes. `fields` (today just `kind`)
    is complete only after that iteration finishes — a field may follow the file.
    """

    def __init__(self, request: Request, max_bytes: int):
        self._request = request
        self._max_bytes = max_bytes
        self.fields: dict[str, str] = {}

    def __aiter__(self) -> AsyncIterator[UploadedFile]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[UploadedFile]:
        _, params = parse_options_header(self._request.headers.get("content-type", ""))
        boundary = params.get(b"boundary")
        if not boundary:
            raise ApiError(400, "invalid_upload", "multipart body has no boundary")
        collector = _Collector(self._max_bytes)
        # Same dict the collector fills as parts end, so it is visible after the body.
        self.fields = collector.fields
        parser = MultipartParser(boundary, collector.callbacks())
        try:
            async for chunk in self._request.stream():
                parser.write(chunk)
                while collector.finished:
                    yield collector.finished.pop(0)
            parser.finalize()
        except MultipartParseError:
            raise ApiError(400, "invalid_upload", "malformed multipart body") from None
        while collector.finished:
            yield collector.finished.pop(0)


def stream_upload(request: Request, max_bytes: int) -> UploadSession:
    """Open a multipart body without reading it.

    The caller stores one file before pulling the next, so at most about one capped
    file is in memory however many the request carries. The small `kind` field is
    the exception: it stays on `session.fields` until the caller finishes iterating.
    """
    return UploadSession(request, max_bytes)


def _media_type(header: bytes) -> str:
    return header.decode("utf-8", "replace").split(";", 1)[0].strip().lower()
