from datetime import datetime, timezone
from pathlib import Path

import pytest

from note_taker.kindle_notebook import (
    NotebookParseError,
    parse_notebook_text,
)

FIXTURE = Path(__file__).parent / "fixtures" / "kindle_notebook_sample.txt"
UTC = timezone.utc


def test_parse_fixture_title_author_and_sections():
    doc = parse_notebook_text(FIXTURE.read_text())
    assert doc.title == "The Skeptics' Guide to the Universe"
    assert doc.author == "Steven Novella, et al."
    assert [s.title for s in doc.sections] == [
        "Highlights",
        "Introduction",
        "SECTION 1: Tools for Thinking",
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
    assert note.text == "Remember to revisit the bias chapter after the podcast."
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