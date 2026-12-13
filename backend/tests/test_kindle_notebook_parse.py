from datetime import datetime, timezone
from pathlib import Path

import pytest

from note_taker.kindle_notebook import (
    NotebookParseError,
    parse_notebook_text,
)

FIXTURE = Path(__file__).parent / "fixtures" / "kindle_notebook_sample.txt"
UTC = timezone.utc

# Shape pypdf actually yields from a Kindle notebook PDF: a bare page number
# first, a wrapped title, then by-line / Annotations / bullet counts, and digit
# footers mid-quote and between sections.
REALISTIC_PDF_TEXT = """\
1
The Sailors' Guide to the Inlet: How to Read the Water on a Coast
Full of Islands
by Alex Reed, Lee Brook, Kim Bay, Jo Vale
Free Kindle instant preview: https://read.amazon.com/kp/kshare?asin=B00EXAMPLE
Annotations (81)
  •  80 Highlights | Yellow (80)
  •  1 Note
Introduction
Page xiii | Highlight (Yellow)
How can a sailor find the channel when the fog rolls in?
Nov 25, 2022
Page xiv | Highlight (Yellow)
At each bend the crew checked the chart and watched the
2
shoreline for signs of a safe landing.
Nov 25, 2022
SECTION 1: Finding the Channel
Page 1 | Highlight (Yellow)
a sheltered anchorage.
Dec 4, 2022
6
Page 6 | Highlight (Yellow)
The new chart marked two shallow reefs.
Dec 4, 2022
Note: Curve fitting
May 23, 2024
"""


def test_parse_fixture_title_author_and_sections():
    doc = parse_notebook_text(FIXTURE.read_text())
    assert doc.title == "The Sailors' Guide to the Inlet"
    assert doc.author == "Alex Reed, et al."
    assert [s.title for s in doc.sections] == [
        "Highlights",
        "Introduction",
        "SECTION 1: Reading Charts",
    ]


def test_parse_fixture_highlights_and_page_labels():
    doc = parse_notebook_text(FIXTURE.read_text())
    highlights = doc.sections[0].highlights
    assert len(highlights) == 1
    assert "before any section heading" in highlights[0].text
    assert highlights[0].page_label == "5"
    assert highlights[0].captured_at == datetime(2022, 11, 10, tzinfo=UTC)

    intro = doc.sections[1].highlights
    assert len(intro) == 2
    assert intro[0].page_label == "12"
    assert intro[1].page_label == "xiii"
    assert intro[1].captured_at == datetime(2022, 11, 20, tzinfo=UTC)

    section1 = doc.sections[2].highlights
    assert len(section1) == 1
    assert section1[0].page_label == "42"
    assert section1[0].captured_at == datetime(2022, 11, 25, tzinfo=UTC)


def test_parse_fixture_standalone_note():
    doc = parse_notebook_text(FIXTURE.read_text())
    assert len(doc.notes) == 1
    note = doc.notes[0]
    assert note.text == "Recheck the harbor chart before the trip."
    assert note.page_label is None
    assert note.captured_at == datetime(2022, 11, 26, tzinfo=UTC)


def test_parse_rejects_empty_or_non_notebook():
    with pytest.raises(NotebookParseError):
        parse_notebook_text("")
    with pytest.raises(NotebookParseError):
        parse_notebook_text("   \n\n  ")
    with pytest.raises(NotebookParseError):
        parse_notebook_text("Just some random text without Kindle structure.")


def test_parse_rejects_prose_that_only_builds_empty_sections():
    prose = """\
Random Essay

by Nobody

This paragraph is not a Kindle highlight.
It continues on the next line.
And one more, still without a page marker or a note.
"""
    with pytest.raises(NotebookParseError, match="no highlights or notes"):
        parse_notebook_text(prose)


def test_parse_pypdf_shaped_header_does_not_use_page_number_as_title():
    doc = parse_notebook_text(REALISTIC_PDF_TEXT)
    assert doc.title.startswith("The Sailors' Guide to the Inlet")
    assert "Full of Islands" in doc.title
    assert doc.title != "1"
    assert doc.author and doc.author.startswith("Alex Reed")
    assert [s.title for s in doc.sections] == [
        "Introduction",
        "SECTION 1: Finding the Channel",
    ]
    assert "6" not in [s.title for s in doc.sections]


def test_parse_skips_digit_footers_inside_quotes():
    doc = parse_notebook_text(REALISTIC_PDF_TEXT)
    intro = doc.sections[0].highlights
    assert len(intro) == 2
    joined = intro[1].text
    assert "shoreline for signs" in joined
    assert "\n2\n" not in joined
    assert not joined.strip().endswith("2")
