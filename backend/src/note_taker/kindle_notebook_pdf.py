"""Kindle notebook PDF bytes → plain text.

The parser in kindle_notebook.py owns notebook structure. This module only
turns a text-layer PDF into the string that parser expects, and maps pypdf
failures onto NotebookParseError so routes never see the library's exceptions.
"""

from __future__ import annotations

import logging
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from note_taker.kindle_notebook import NotebookParseError

log = logging.getLogger(__name__)


def extract_notebook_text(pdf_bytes: bytes) -> str:
    """Return the text layer of a Kindle notebook PDF.

    Pages are joined in document order. A file with no extractable text is a
    parse failure: scanned pages and blank uploads must not become captures.
    """
    if not pdf_bytes:
        log.info("notebook pdf extract rejected empty bytes")
        raise NotebookParseError("empty notebook pdf")

    try:
        reader = PdfReader(BytesIO(pdf_bytes))
        page_texts = [page.extract_text() or "" for page in reader.pages]
    except PyPdfError as exc:
        log.warning("notebook pdf unreadable: %s", type(exc).__name__)
        raise NotebookParseError("unreadable notebook pdf") from exc

    # A newline between pages keeps the last line of one page from gluing
    # onto the first line of the next. The parser ignores blank lines.
    text = "\n".join(page_texts).strip()
    if not text:
        log.info("notebook pdf extract produced no text pages=%s", len(page_texts))
        raise NotebookParseError("empty notebook text")

    log.info(
        "notebook pdf extract ok pages=%s chars=%s",
        len(page_texts),
        len(text),
    )
    return text
