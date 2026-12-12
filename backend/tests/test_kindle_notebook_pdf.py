"""PDF bytes round-trip into the Kindle notebook parser.

The fixture PDF is built in-test from the plain-text sample. A checked-in
notebook PDF would either be empty of text or carry someone's real export.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from note_taker.kindle_notebook import NotebookParseError, parse_notebook_text
from note_taker.kindle_notebook_pdf import extract_notebook_text

FIXTURE = Path(__file__).parent / "fixtures" / "kindle_notebook_sample.txt"


def _pdf_literal(line: str) -> str:
    return (
        line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    )


def notebook_pdf_bytes(text: str) -> bytes:
    """One-page PDF whose text layer is `text`, one source line per PDF line.

    pypdf writes operators, not a layout engine. Lines step down with the
    `'` operator so extract_text keeps source order — the parser treats the
    first non-empty line as the title.
    """
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    # StandardEncoding maps byte 0x27 to a curly apostrophe. The fixture
    # uses ASCII 0x27, and WinAnsi keeps that byte as U+0027.
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )

    lines = text.splitlines()
    ops = ["BT", "/F1 11 Tf", "72 760 Td", "14 TL"]
    for index, line in enumerate(lines):
        literal = _pdf_literal(line)
        # First line is already at the text cursor; later lines advance.
        ops.append(f"({literal}) Tj" if index == 0 else f"({literal}) '")
    ops.append("ET")

    stream = DecodedStreamObject()
    stream.set_data("\n".join(ops).encode("latin-1"))
    page.replace_contents(stream)

    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_extract_round_trips_fixture_through_parser():
    plain = FIXTURE.read_text()
    extracted = extract_notebook_text(notebook_pdf_bytes(plain))
    doc = parse_notebook_text(extracted)
    expected = parse_notebook_text(plain)

    assert doc.title == expected.title
    assert doc.author == expected.author
    assert [s.title for s in doc.sections] == [s.title for s in expected.sections]
    assert [
        (h.page_label, h.text, h.captured_at)
        for s in doc.sections
        for h in s.highlights
    ] == [
        (h.page_label, h.text, h.captured_at)
        for s in expected.sections
        for h in s.highlights
    ]
    assert [(n.text, n.page_label, n.captured_at) for n in doc.notes] == [
        (n.text, n.page_label, n.captured_at) for n in expected.notes
    ]


def test_extract_blank_pdf_raises():
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    buf = BytesIO()
    writer.write(buf)
    with pytest.raises(NotebookParseError):
        extract_notebook_text(buf.getvalue())


def test_extract_unreadable_bytes_raises():
    with pytest.raises(NotebookParseError):
        extract_notebook_text(b"")
    with pytest.raises(NotebookParseError):
        extract_notebook_text(b"not a pdf")
