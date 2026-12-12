import re
from dataclasses import dataclass
from datetime import tzinfo
from pathlib import Path

import yaml

from note_taker.models import Book, Capture, Highlight, Source

# Anchored to a whole line: highlight text is always "> "-prefixed, so quoted text can
# never forge a marker and cause a real highlight to be skipped. Shared so repo parsing
# and append idempotency agree on what counts as a real marker.
HIGHLIGHT_MARKER_RE = re.compile(r"^<!-- nt:highlight=(\S+) -->$", re.MULTILINE)
_PAGE_RE = re.compile(r"^##\s+p\.(\d+)\b", re.MULTILINE)
_NOTE_RE = re.compile(r"^\*\*Note:\*\*\s*(.*)$")
# A notebook note card is "**Note:**" on its own line, then the body as a blockquote.
# A margin note puts the text on the **Note:** line itself.
_BARE_NOTE_LABEL = re.compile(r"^\*\*Note:\*\*\s*$", re.MULTILINE)
_TITLE_MAX = 80

SUMMARY_MARKER = "<!-- nt:summary -->"
SUMMARY_HEADING = "## Summary"
# Whole-line only — same forge rule as highlight markers (blockquote / indent ignored).
_SUMMARY_MARKER_RE = re.compile(rf"^{re.escape(SUMMARY_MARKER)}$", re.MULTILINE)
_SUMMARY_HEADING_RE = re.compile(rf"^{re.escape(SUMMARY_HEADING)}$", re.MULTILINE)


def _find_summary_section_span(text: str) -> tuple[int, int] | None:
    """Span of the managed ## Summary … marker block, or None if not well-formed.

    Resolve by marker first, then the nearest preceding column-0 ## Summary. A hand-added
    ## Summary earlier in the file (no marker) must not become the start of the replace span.
    """
    marker = _SUMMARY_MARKER_RE.search(text)
    if marker is None:
        return None
    headings = list(_SUMMARY_HEADING_RE.finditer(text, 0, marker.start()))
    if not headings:
        return None
    start = headings[-1].start()
    end = marker.end()
    if end < len(text) and text[end] == "\n":
        end += 1
    return start, end



class SummaryExistsError(Exception):
    """Book file already has a summary and replace was not requested."""


def _one_line(s: str) -> str:
    # A newline in a heading or title would end the Markdown heading and turn the rest
    # into body text (or a different heading level). str.split() covers every line separator.
    return " ".join(s.split())


def _note_block(note: str) -> str:
    # Continuation lines are indented so no line of a note can start at column 0, which is
    # the only place a marker is recognised. splitlines() (not split("\n")) because the
    # marker check normalises \r and \r\n, and other Unicode separators render as breaks.
    # Their own leading whitespace is dropped: on top of our 2 spaces it would reach 4 (or a
    # tab) and render as a code block. lstrip() on the note also keeps leading blank lines
    # from leaving "**Note:** " dangling with nothing after it.
    first, *rest = note.lstrip().splitlines()
    return "\n".join(
        [f"**Note:** {first}", *(f"  {line.lstrip()}" if line.strip() else "" for line in rest)]
    )


def _heading(capture: Capture, highlight: Highlight, tz: tzinfo) -> str:
    parts = []
    if highlight.page_label is not None:
        parts.append(f"p.{highlight.page_label}")
    elif capture.page is not None:
        parts.append(f"p.{capture.page}")
    if chapter := _one_line(capture.chapter or ""):
        parts.append(chapter)
    parts.append(capture.captured_at.astimezone(tz).strftime("%Y-%m-%d %H:%M"))
    return "## " + " · ".join(parts)


def render_section(capture: Capture, highlight: Highlight, tz: tzinfo) -> str:
    lines = [_heading(capture, highlight, tz), ""]
    if capture.source == Source.kindle:
        lines += ["*Source: Kindle*", ""]
    quote = [f"> {line}" if line else ">" for line in highlight.text.splitlines() or [""]]
    if capture.notebook_note:
        lines += ["**Note:**", ""] + quote + [""]
    else:
        # Prefix every line (blank ones become a bare ">") so the text can't escape the
        # blockquote and be parsed as headings, lists or rules.
        lines += quote + [""]
        if highlight.note and highlight.note.strip():
            lines += [_note_block(highlight.note), ""]
    lines.append(f"<!-- nt:highlight={highlight.id} -->")
    return "\n".join(lines) + "\n"


def render_new_file(book: Book) -> str:
    meta = {"title": book.title, "author": book.author, "kind": str(book.kind.value)}
    # allow_unicode keeps non-ASCII titles readable in the user's notes repo.
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
    return f"---\n{front}---\n\n# {_one_line(book.title)}\n"


def read_frontmatter(text: str) -> dict | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 3)
    if end == -1:
        return None
    try:
        data = yaml.safe_load(text[4:end + 1])
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def existing_marker_ids(text: str) -> set[str]:
    return set(HIGHLIGHT_MARKER_RE.findall(text))


@dataclass(frozen=True)
class HighlightSection:
    """One rendered highlight section, without pool/DTO concerns (no book slug or source)."""

    id: str
    highlight: str
    note: str | None
    page: int | None
    notebook_note: bool = False


def parse_highlight_sections(text: str) -> list[HighlightSection]:
    """Inverse of render_section: split a book file at line-anchored highlight markers.

    Markers indented or inside blockquotes are ignored — same forge rule as append_highlights.
    """
    normalized = normalize_newlines(text)
    sections: list[HighlightSection] = []
    prev_end = 0
    for match in HIGHLIGHT_MARKER_RE.finditer(normalized):
        section = normalized[prev_end : match.start()]
        highlight, note, notebook_note = _section_highlight_and_note(section)
        page_match = _PAGE_RE.search(section)
        sections.append(
            HighlightSection(
                id=match.group(1),
                highlight=highlight,
                note=note,
                page=int(page_match.group(1)) if page_match else None,
                notebook_note=notebook_note,
            )
        )
        prev_end = match.end()
    return sections


def _section_highlight_and_note(section: str) -> tuple[str, str | None, bool]:
    quote_lines: list[str] = []
    note_lines: list[str] = []
    in_note = False
    for line in section.splitlines():
        if line.startswith(">"):
            in_note = False
            rest = line[1:]
            if rest.startswith(" "):
                rest = rest[1:]
            quote_lines.append(rest)
            continue
        note_match = _NOTE_RE.match(line)
        if note_match:
            in_note = True
            note_lines.append(note_match.group(1))
            continue
        if in_note:
            note_lines.append(line[2:] if line.startswith("  ") else line)
    highlight = "\n".join(quote_lines).strip()
    note = "\n".join(note_lines).strip()
    return highlight, note or None, bool(_BARE_NOTE_LABEL.search(section))


def combine_highlight_and_note(highlight: str, note: str | None) -> str:
    """Joined text for prompts/checklists: highlight body plus optional margin note."""
    highlight = highlight.strip()
    if note and note.strip():
        return f"{highlight}\n\n{note.strip()}" if highlight else note.strip()
    return highlight


def title_from_text(text: str) -> str:
    """First non-empty line, truncated for checklist labels."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped if len(stripped) <= _TITLE_MAX else stripped[: _TITLE_MAX - 1] + "…"
    return "(empty)"


def append_highlights(
    path: Path, book: Book, items: list[tuple[Capture, Highlight]], tz: tzinfo
) -> list[str]:
    # Bytes, not read_text(): universal-newline translation would hide CRLF/CR from us.
    raw = path.read_bytes() if path.exists() else None
    # An empty or blank file has no frontmatter to preserve, so it is treated as missing and
    # gets the header; otherwise the book would never get a title or kind.
    if raw is not None and not raw.strip():
        raw = None
    # Normalised copy for marker detection only; never written back.
    seen = (
        existing_marker_ids(normalize_newlines(raw.decode("utf-8")))
        if raw is not None
        else set()
    )
    fresh = [(c, h) for c, h in sorted(items, key=lambda ch: ch[0].captured_at) if h.id not in seen]
    if not fresh:
        return []
    body = "\n".join(render_section(c, h, tz) for c, h in fresh)
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is None:
        path.write_bytes((render_new_file(book) + "\n" + body).encode("utf-8"))
    else:
        # Append-only so user hand-edits survive byte-for-byte and a crash can't truncate
        # the file. New sections use LF regardless of the file's existing newline style.
        lead = "\n" if raw.endswith(b"\n") else "\n\n"
        with path.open("ab") as f:
            f.write((lead + body).encode("utf-8"))
    return [h.id for _, h in fresh]


def normalize_newlines(text: str) -> str:
    """CRLF/CR → LF for marker scans. One owner of book-file newline policy."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def has_summary(text: str) -> bool:
    return bool(_SUMMARY_MARKER_RE.search(normalize_newlines(text)))


def render_summary_section(body: str) -> str:
    # Drop any marker lines the model (or a paste) may have echoed so we never emit two.
    cleaned = "\n".join(
        line for line in body.splitlines() if line.strip() != SUMMARY_MARKER
    ).strip()
    return f"{SUMMARY_HEADING}\n\n{cleaned}\n\n{SUMMARY_MARKER}\n"


def upsert_summary(path: Path, book: Book, body: str, *, replace: bool) -> str:
    """Write or replace the ## Summary section. Returns 'created' | 'replaced' | 'unchanged'.

    Highlights stay append-only. Summary *replace* is the documented exception: the whole
    file is rewritten as UTF-8 with LF so the old block can be swapped without corrupting
    surrounding sections. Create-on-existing-file still appends bytes (CRLF prefix preserved).
    """
    section = render_summary_section(body)
    raw = path.read_bytes() if path.exists() else None
    if raw is not None and not raw.strip():
        raw = None

    if raw is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((render_new_file(book) + "\n" + section).encode("utf-8"))
        return "created"

    text = normalize_newlines(raw.decode("utf-8"))
    if has_summary(text):
        if not replace:
            raise SummaryExistsError("summary already exists; pass replace=True to overwrite")
        span = _find_summary_section_span(text)
        if span is None:
            # Marker present but not a well-formed ## Summary … marker block: treat as
            # "exists" for the refuse path above; for replace, append would duplicate the
            # marker, so rewrite by appending a clean section after stripping orphan markers.
            text = _SUMMARY_MARKER_RE.sub("", text)
            if not text.endswith("\n"):
                text += "\n"
            path.write_bytes((text + "\n" + section).encode("utf-8"))
            return "replaced"
        start, end = span
        if text[start:end] == section:
            return "unchanged"
        rewritten = text[:start] + section + text[end:]
        # Exception to append-only: replace must rewrite the whole file as UTF-8 LF.
        path.write_bytes(rewritten.encode("utf-8"))
        return "replaced"

    path.parent.mkdir(parents=True, exist_ok=True)
    lead = "\n" if raw.endswith(b"\n") else "\n\n"
    with path.open("ab") as f:
        f.write((lead + section).encode("utf-8"))
    return "created"

