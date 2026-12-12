from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

_PAGE_HIGHLIGHT = re.compile(r"^Page (.+?) \| Highlight \(Yellow\)\s*$")
_DATE = re.compile(
    r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) (\d{1,2}), (\d{4})\s*$"
)
_NOTE = re.compile(r"^Note:\s*(.*)$", re.IGNORECASE)
_AUTHOR = re.compile(r"^by (.+)$", re.IGNORECASE)
_SKIP = re.compile(
    r"^(https?://|\d+ highlights\|)|Your Highlights and Notes$",
    re.IGNORECASE,
)
_MONTH = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "May": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12,
}


class NotebookParseError(Exception):
    """Raised when text does not look like a Kindle notebook export."""


@dataclass(frozen=True)
class NotebookHighlight:
    text: str
    page_label: str | None
    captured_at: datetime


@dataclass(frozen=True)
class NotebookSection:
    title: str
    highlights: list[NotebookHighlight]


@dataclass(frozen=True)
class NotebookNote:
    text: str
    page_label: str | None
    captured_at: datetime


@dataclass(frozen=True)
class NotebookDocument:
    title: str
    author: str | None
    sections: list[NotebookSection]
    notes: list[NotebookNote]


def _parse_date(line: str) -> datetime:
    m = _DATE.match(line.strip())
    if not m:
        raise NotebookParseError(f"invalid date line: {line!r}")
    month = _MONTH[m.group(1)]
    day = int(m.group(2))
    year = int(m.group(3))
    return datetime(year, month, day, tzinfo=timezone.utc)


def _is_metadata(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if _SKIP.search(s):
        return True
    if _AUTHOR.match(s):
        return True
    return False


def parse_notebook_text(text: str) -> NotebookDocument:
    if not text or not text.strip():
        raise NotebookParseError("empty notebook text")

    raw_lines = text.splitlines()
    idx = 0
    while idx < len(raw_lines) and not raw_lines[idx].strip():
        idx += 1
    if idx >= len(raw_lines):
        raise NotebookParseError("empty notebook text")

    title = raw_lines[idx].strip()
    idx += 1

    author: str | None = None
    while idx < len(raw_lines):
        line = raw_lines[idx].strip()
        if not line:
            idx += 1
            continue
        m = _AUTHOR.match(line)
        if m:
            author = m.group(1).strip()
            idx += 1
        break

    sections: list[NotebookSection] = []
    notes: list[NotebookNote] = []
    current_section: NotebookSection | None = None
    quote_lines: list[str] = []
    current_page: str | None = None
    pending_note: str | None = None

    def ensure_default_section() -> NotebookSection:
        nonlocal current_section
        if current_section is None:
            current_section = NotebookSection(title="Highlights", highlights=[])
            sections.append(current_section)
        return current_section

    def flush_highlight(captured_at: datetime) -> None:
        nonlocal quote_lines, current_page
        if current_page is None:
            return
        body = "\n".join(quote_lines).strip()
        if not body:
            raise NotebookParseError("highlight missing quote text")
        section = ensure_default_section()
        section.highlights.append(
            NotebookHighlight(
                text=body, page_label=current_page, captured_at=captured_at
            )
        )
        quote_lines = []
        current_page = None

    def start_section(name: str) -> None:
        nonlocal current_section, quote_lines, current_page
        if current_page is not None:
            raise NotebookParseError("section heading inside highlight block")
        current_section = NotebookSection(title=name.strip(), highlights=[])
        sections.append(current_section)

    while idx < len(raw_lines):
        line = raw_lines[idx]
        stripped = line.strip()

        if pending_note is not None:
            if not stripped:
                idx += 1
                continue
            if _DATE.match(stripped):
                notes.append(
                    NotebookNote(
                        text=pending_note,
                        page_label=None,
                        captured_at=_parse_date(stripped),
                    )
                )
                pending_note = None
                idx += 1
                continue
            raise NotebookParseError("standalone note missing date")

        if not stripped:
            idx += 1
            continue

        if m := _PAGE_HIGHLIGHT.match(stripped):
            if current_page is not None:
                raise NotebookParseError("nested highlight without date")
            ensure_default_section()
            current_page = m.group(1).strip()
            quote_lines = []
            idx += 1
            continue

        if current_page is not None:
            if m := _DATE.match(stripped):
                flush_highlight(_parse_date(stripped))
                idx += 1
                continue
            quote_lines.append(stripped)
            idx += 1
            continue

        if m := _NOTE.match(stripped):
            note_text = m.group(1).strip()
            if not note_text:
                raise NotebookParseError("empty standalone note")
            pending_note = note_text
            idx += 1
            continue

        if _is_metadata(stripped):
            idx += 1
            continue

        start_section(stripped)
        idx += 1

    if current_page is not None:
        raise NotebookParseError("unfinished highlight at end of notebook")
    if pending_note is not None:
        raise NotebookParseError("unfinished note at end of notebook")

    # A heading with no quotes still creates a section shell. That is not a notebook.
    if not any(section.highlights for section in sections) and not notes:
        raise NotebookParseError("no highlights or notes found")

    return NotebookDocument(
        title=title, author=author, sections=sections, notes=notes
    )