"""Summary section upsert on book markdown files."""

from datetime import UTC

import pytest

from conftest import dt

from note_taker.markdown_writer import (
    SummaryExistsError,
    append_highlights,
    has_summary,
    render_summary_section,
    upsert_summary,
)
from note_taker.models import Book, Capture, Highlight, Kind, Source

BOOK = Book(slug="lantern-crossing", title="Lantern Crossing", author="Robin Vale", kind=Kind.fiction)


def test_render_summary_section_strips_embedded_marker():
    out = render_summary_section("Hello\n<!-- nt:summary -->\nworld")
    assert out == "## Summary\n\nHello\nworld\n\n<!-- nt:summary -->\n"
    assert out.count("<!-- nt:summary -->") == 1


def test_has_summary_requires_line_anchored_marker():
    assert has_summary("x\n<!-- nt:summary -->\n")
    assert not has_summary("> <!-- nt:summary -->\n")
    assert not has_summary("no marker here\n")


def test_upsert_creates_summary(tmp_path):
    p = tmp_path / "books" / "pc.md"
    assert upsert_summary(p, BOOK, "Lede.\n\n### 1. Themes\n\n- **A:** b", replace=False) == "created"
    text = p.read_text()
    assert "## Summary" in text
    assert "<!-- nt:summary -->" in text
    assert text.startswith("---\n")
    assert "# Lantern Crossing" in text


def test_upsert_refuses_without_replace(tmp_path):
    p = tmp_path / "pc.md"
    upsert_summary(p, BOOK, "one", replace=False)
    with pytest.raises(SummaryExistsError):
        upsert_summary(p, BOOK, "two", replace=False)


def test_upsert_replace(tmp_path):
    p = tmp_path / "pc.md"
    upsert_summary(p, BOOK, "one", replace=False)
    assert upsert_summary(p, BOOK, "two", replace=True) == "replaced"
    assert p.read_text().count("<!-- nt:summary -->") == 1
    assert "two" in p.read_text() and "one" not in p.read_text()


def test_upsert_unchanged_when_body_matches(tmp_path):
    p = tmp_path / "pc.md"
    upsert_summary(p, BOOK, "same body", replace=False)
    assert upsert_summary(p, BOOK, "same body", replace=True) == "unchanged"


def test_upsert_preserves_highlight_markers(tmp_path):
    p = tmp_path / "books" / "pc.md"
    capture = Capture(source=Source.photo, page=1, captured_at=dt(2026, 11, 8, 21, 14))
    highlight = Highlight(id="01HXYZ", text="The tide turned.", note=None)
    append_highlights(p, BOOK, [(capture, highlight)], UTC)
    assert upsert_summary(p, BOOK, "Themes abound.", replace=False) == "created"
    text = p.read_text()
    assert "<!-- nt:highlight=01HXYZ -->" in text
    assert "<!-- nt:summary -->" in text
    assert "> The tide turned." in text
    assert "Themes abound." in text


def test_upsert_replace_preserves_highlights(tmp_path):
    p = tmp_path / "books" / "pc.md"
    capture = Capture(source=Source.photo, page=1, captured_at=dt(2026, 11, 8, 21, 14))
    highlight = Highlight(id="01HXYZ", text="The tide turned.", note=None)
    append_highlights(p, BOOK, [(capture, highlight)], UTC)
    upsert_summary(p, BOOK, "old", replace=False)
    assert upsert_summary(p, BOOK, "new", replace=True) == "replaced"
    text = p.read_text()
    assert text.startswith("---\n")
    assert "title: Lantern Crossing" in text
    assert "> The tide turned." in text
    assert "<!-- nt:highlight=01HXYZ -->" in text
    assert text.count("<!-- nt:summary -->") == 1
    assert "new" in text and "old" not in text


def test_upsert_replace_ignores_decoy_summary_heading(tmp_path):
    """Hand-added ## Summary without a marker must not be wiped on replace."""
    p = tmp_path / "books" / "pc.md"
    capture = Capture(source=Source.photo, page=1, captured_at=dt(2026, 11, 8, 21, 14))
    highlight = Highlight(id="01HXYZ", text="The tide turned.", note=None)
    append_highlights(p, BOOK, [(capture, highlight)], UTC)
    # Insert a decoy ## Summary before the highlight section (no nt:summary marker).
    raw = p.read_text()
    decoy = "## Summary\n\nReader's own notes — leave me alone.\n\n"
    # Place decoy after frontmatter/title, before the highlight heading.
    insert_at = raw.index("## p.")
    p.write_text(raw[:insert_at] + decoy + raw[insert_at:])
    upsert_summary(p, BOOK, "old machine summary", replace=False)
    assert upsert_summary(p, BOOK, "new machine summary", replace=True) == "replaced"
    text = p.read_text()
    assert text.startswith("---\n")
    assert "title: Lantern Crossing" in text
    assert "Reader's own notes — leave me alone." in text
    assert "> The tide turned." in text
    assert "<!-- nt:highlight=01HXYZ -->" in text
    assert "new machine summary" in text
    assert "old machine summary" not in text
    assert text.count("<!-- nt:summary -->") == 1
