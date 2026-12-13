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
# pypdf inserts bare PDF page numbers between content lines; Kindle also prints
# Annotations / Free Kindle / bullet counts that are not section titles.
_PAGE_NUM = re.compile(r"^\d+$")
_SKIP = re.compile(
    r"^(https?://|Free Kindle|Annotations\b|"
    r"(?:[•\-\*]\s*)?\d+\s+Highlights?\b|"
    r"(?:[•\-\*]\s*)?\d+\s+Notes?\b|"
    r"\d+\s+highlights?\||"
    r"Your Highlights and Notes$)",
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
    if _PAGE_NUM.match(s):
        return True
    if _SKIP.match(s):
        return True
    if _AUTHOR.match(s):
        return True
    return False


def _read_header(lines: list[str], start: int) -> tuple[str, str | None, int]:
    """Title (+ wrapped continuation) and optional author; skip PDF page crumbs."""
    idx = start
    while idx < len(lines) and _is_metadata(lines[idx]):
        idx += 1
    if idx >= len(lines):
        raise NotebookParseError("missing title")

    title_parts: list[str] = []
    author: str | None = None
    while idx < len(lines):
        stripped = lines[idx].strip()
        if not stripped:
            idx += 1
            continue
        if m := _AUTHOR.match(stripped):
            author = m.group(1).strip()
            idx += 1
            break
        if _PAGE_HIGHLIGHT.match(stripped) or _NOTE.match(stripped):
            break
        if _is_metadata(stripped):
            # Header chrome after the title (Annotations, Free Kindle, …).
            if title_parts:
                break
            idx += 1
            continue
        title_parts.append(stripped)
        idx += 1

    if not title_parts:
        raise NotebookParseError("missing title")

    # A late `by …` after Free Kindle / Annotations still belongs to the book.
    if author is None:
        look = idx
        while look < len(lines):
            stripped = lines[look].strip()
            if not stripped:
                look += 1
                continue
            if m := _AUTHOR.match(stripped):
                author = m.group(1).strip()
                idx = look + 1
                break
            if _PAGE_HIGHLIGHT.match(stripped) or _NOTE.match(stripped):
                break
            if not _is_metadata(stripped):
                break
            look += 1

    return " ".join(title_parts), author, idx


def parse_notebook_text(text: str) -> NotebookDocument:
    if not text or not text.strip():
        raise NotebookParseError("empty notebook text")

    raw_lines = text.splitlines()
    title, author, idx = _read_header(raw_lines, 0)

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
            # PDF page footers land mid-quote; they are not part of the highlight.
            if _PAGE_NUM.match(stripped):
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

    sections = [s for s in sections if s.highlights]

    # A heading with no quotes still creates a section shell. That is not a notebook.
    if not sections and not notes:
        raise NotebookParseError("no highlights or notes found")

    return NotebookDocument(
        title=title, author=author, sections=sections, notes=notes
    )
