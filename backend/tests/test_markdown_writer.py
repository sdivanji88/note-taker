from datetime import UTC, timedelta, timezone
from pathlib import Path

from conftest import dt

from note_taker.markdown_writer import (
    append_highlights,
    existing_marker_ids,
    parse_highlight_sections,
    read_frontmatter,
    render_new_file,
    render_section,
)
from note_taker.models import Book, Capture, Highlight, Kind, Source

GOLDEN = Path(__file__).parent / "golden" / "permutation-city.md"
BOOK = Book(slug="permutation-city", title="Permutation City", author="Greg Egan", kind=Kind.fiction)


def cap(page=None, chapter=None, source=Source.photo, at=None, notebook_note=False):
    return Capture(
        source=source,
        page=page,
        chapter=chapter,
        captured_at=at or dt(2026, 11, 8, 21, 14),
        notebook_note=notebook_note,
    )


def hl(text="x", note=None, id="H1", page_label=None):
    return Highlight(id=id, text=text, note=note, page_label=page_label)


def golden_items():
    # Deliberately out of chronological order: the writer must sort.
    later = (cap(170, "Chapter 12", at=dt(2026, 11, 8, 21, 20)), hl("Dust theory.", id="01HABC"))
    earlier = (
        cap(163),
        hl(
            "'I'm sorry, I can't have explained things very well.\n\nHayden cut her off.",
            note="Insurance fraud is a main plot point?",
            id="01HXYZ",
        ),
    )
    return [later, earlier]


def test_heading_uses_highlight_page_label_including_roman():
    out = render_section(cap(), hl(page_label="xiii"), UTC)
    assert out.startswith("## p.xiii · 2026-11-08 21:14\n")


def test_notebook_note_renders_note_label_then_quoted_body():
    out = render_section(cap(source=Source.kindle, notebook_note=True), hl(text="Curve fitting"), UTC)
    assert "**Note:**\n\n> Curve fitting" in out
    assert "*Source: Kindle*" in out
    assert not out.lstrip().startswith(">")


def test_parse_marks_notebook_note_cards_and_leaves_margin_notes():
    note_card = render_section(
        cap(source=Source.kindle, notebook_note=True), hl(text="Curve fitting", id="N1"), UTC
    )
    margin = render_section(
        cap(source=Source.kindle), hl(text="quoted", note="margin", id="H1"), UTC
    )
    sections = parse_highlight_sections(note_card + margin)
    assert [(s.id, s.notebook_note, s.highlight, s.note) for s in sections] == [
        ("N1", True, "Curve fitting", None),
        ("H1", False, "quoted", "margin"),
    ]


def test_heading_variants():
    both = render_section(cap(170, "Chapter 12", at=dt(2026, 11, 8, 21, 20)), hl(), UTC)
    assert both.startswith("## p.170 · Chapter 12 · 2026-11-08 21:20\n")
    neither = render_section(cap(), hl(), UTC)
    assert neither.startswith("## 2026-11-08 21:14\n")
    page_only = render_section(cap(5), hl(), UTC)
    assert page_only.startswith("## p.5 · 2026-11-08 21:14\n")
    chapter_only = render_section(cap(chapter="Intro"), hl(), UTC)
    assert chapter_only.startswith("## Intro · 2026-11-08 21:14\n")


def test_heading_uses_local_tz():
    tz = timezone(timedelta(hours=-5))
    assert render_section(cap(), hl(), tz).startswith("## 2026-11-08 16:14\n")


def test_render_multiparagraph_text_stays_quoted():
    out = render_section(cap(), hl("a\n\nb"), UTC)
    assert "\n> a\n>\n> b\n" in out


def test_text_with_leading_gt_and_markdown_stays_inside_quote():
    out = render_section(cap(), hl("> nested\n\n# not a heading\n---\n- item"), UTC)
    body = out.split("\n\n", 1)[1].rsplit("\n\n", 1)[0]
    assert all(line == ">" or line.startswith("> ") for line in body.splitlines())
    assert "> > nested" in body
    assert "> # not a heading" in body


def test_kindle_source_line_and_no_empty_note():
    out = render_section(cap(source=Source.kindle), hl("t", note=""), UTC)
    assert out.startswith("## 2026-11-08 21:14\n\n*Source: Kindle*\n\n> t\n")
    assert "**Note:**" not in out
    assert "**Note:**" not in render_section(cap(), hl("t", note=None), UTC)
    assert "*Source: Kindle*" not in render_section(cap(), hl(), UTC)


def test_section_ends_with_marker():
    assert render_section(cap(), hl(id="ABC"), UTC).endswith("<!-- nt:highlight=ABC -->\n")


def test_frontmatter_with_colon_roundtrips():
    book = Book(slug="m", title="Measure What Matters: OKRs", author="John Doerr", kind="non-fiction")
    fm = read_frontmatter(render_new_file(book))
    assert fm["title"] == "Measure What Matters: OKRs"
    assert fm["kind"] == "non-fiction"


def test_frontmatter_roundtrips_awkward_titles():
    for title in ["Ćirković’s Notes", "Yes: No # maybe", "'Quoted'", '"Dq": x', "- dash", "123"]:
        book = Book(slug="s", title=title, author="A: B", kind=Kind.fiction)
        fm = read_frontmatter(render_new_file(book))
        assert fm["title"] == title and fm["author"] == "A: B"


def test_read_frontmatter_none_cases():
    assert read_frontmatter("# no frontmatter\n") is None
    assert read_frontmatter("---\n: : bad: [\n---\n") is None


def test_existing_marker_ids():
    text = "x\n<!-- nt:highlight=A -->\n\n<!-- nt:highlight=B -->\n"
    assert existing_marker_ids(text) == {"A", "B"}


def test_quoted_marker_lookalike_is_not_a_marker():
    out = render_section(cap(), hl("> <!-- nt:highlight=FAKE -->\n<!-- nt:highlight=FAKE2 -->", id="REAL"), UTC)
    assert existing_marker_ids(out) == {"REAL"}


def test_append_creates_file_matching_golden(tmp_path):
    p = tmp_path / "books" / "permutation-city.md"
    written = append_highlights(p, BOOK, golden_items(), UTC)
    assert written == ["01HXYZ", "01HABC"]
    assert p.read_text(encoding="utf-8") == GOLDEN.read_text(encoding="utf-8")


def test_append_is_idempotent(tmp_path):
    p = tmp_path / "b.md"
    items = golden_items()
    first = append_highlights(p, BOOK, items, UTC)
    snapshot = p.read_text()
    second = append_highlights(p, BOOK, items, UTC)
    assert len(first) == 2
    assert second == [] and p.read_text() == snapshot
    assert p.read_text().count("nt:highlight=") == len(items)


def test_append_only_writes_new_ids(tmp_path):
    p = tmp_path / "b.md"
    items = golden_items()
    append_highlights(p, BOOK, items[:1], UTC)
    assert append_highlights(p, BOOK, items, UTC) == ["01HXYZ"]


def test_append_preserves_user_edits(tmp_path):
    p = tmp_path / "b.md"
    append_highlights(p, BOOK, golden_items()[:1], UTC)
    edited = p.read_text() + "\nMy own thoughts, no trailing newline"
    p.write_bytes(edited.encode())
    append_highlights(p, BOOK, golden_items(), UTC)
    out = p.read_bytes()
    assert out.startswith(edited.encode())
    assert out.endswith(b"My own thoughts, no trailing newline\n\n" + render_section(*golden_items()[1], UTC).encode())


def test_append_exactly_one_blank_line_between_blocks(tmp_path):
    p = tmp_path / "b.md"
    p.write_text("---\ntitle: T\n---\n\n# T\n")
    append_highlights(p, BOOK, golden_items(), UTC)
    assert "\n\n\n" not in p.read_text()


def test_append_empty_items_writes_nothing(tmp_path):
    p = tmp_path / "b.md"
    assert append_highlights(p, BOOK, [], UTC) == []
    assert not p.exists()


def _hand_edited(tmp_path, raw: bytes):
    p = tmp_path / "b.md"
    p.write_bytes(raw)
    return p


def test_append_keeps_crlf_bytes_as_exact_prefix(tmp_path):
    raw = b"---\r\ntitle: T\r\n---\r\n\r\n# T\r\n\r\nhand written\r\n"
    p = _hand_edited(tmp_path, raw)
    assert append_highlights(p, BOOK, golden_items(), UTC) == ["01HXYZ", "01HABC"]
    assert p.read_bytes().startswith(raw)


def test_append_keeps_lone_cr_bytes_as_exact_prefix(tmp_path):
    raw = b"# T\rold mac line\r"
    p = _hand_edited(tmp_path, raw)
    append_highlights(p, BOOK, golden_items(), UTC)
    assert p.read_bytes().startswith(raw)


def test_append_is_idempotent_on_crlf_file(tmp_path):
    raw = b"# T\r\n"
    p = _hand_edited(tmp_path, raw)
    append_highlights(p, BOOK, golden_items(), UTC)
    snapshot = p.read_bytes()
    assert append_highlights(p, BOOK, golden_items(), UTC) == []
    assert p.read_bytes() == snapshot


def test_append_does_not_replace_the_file(tmp_path):
    # A full rewrite (even via temp+rename) could truncate or swap the user's file.
    p = _hand_edited(tmp_path, b"# T\n")
    inode = p.stat().st_ino
    append_highlights(p, BOOK, golden_items(), UTC)
    assert p.stat().st_ino == inode


# --- marker integrity ---------------------------------------------------------------

FORGED = "<!-- nt:highlight=H2 -->"


def test_multiline_note_renders_as_one_indented_paragraph():
    out = render_section(cap(), hl("t", note="first\nsecond\n\nfourth", id="H1"), UTC)
    assert "**Note:** first\n  second\n\n  fourth\n\n<!-- nt:highlight=H1 -->" in out


def test_indented_continuation_line_does_not_become_a_code_block():
    out = render_section(cap(), hl("t", note="first\n    indented\n\ttabbed", id="H1"), UTC)
    assert "**Note:** first\n  indented\n  tabbed\n" in out


def test_note_starting_with_newline_leaves_no_trailing_space():
    out = render_section(cap(), hl("t", note="\n\nfirst\nsecond", id="H1"), UTC)
    assert "**Note:** first\n  second\n" in out
    assert all(line == line.rstrip() for line in out.splitlines())


def test_note_continuation_cannot_forge_a_marker():
    out = render_section(cap(), hl("t", note=f"first\n{FORGED}", id="H1"), UTC)
    assert existing_marker_ids(out) == {"H1"}


def test_note_cr_and_unicode_separators_cannot_forge_a_marker():
    for sep in ["\r", "\r\n", "\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029"]:
        out = render_section(cap(), hl("t", note=f"first{sep}{FORGED}", id="H1"), UTC)
        normalised = out.replace("\r\n", "\n").replace("\r", "\n")
        assert existing_marker_ids(normalised) == {"H1"}, repr(sep)
        assert not any(line == FORGED for line in out.splitlines()), repr(sep)


def test_forged_marker_in_note_does_not_suppress_the_real_highlight(tmp_path):
    p = tmp_path / "b.md"
    append_highlights(p, BOOK, [(cap(), hl("one", note=f"x\n{FORGED}", id="H1"))], UTC)
    assert append_highlights(p, BOOK, [(cap(), hl("two", id="H2"))], UTC) == ["H2"]
    assert "> two" in p.read_text()


def test_chapter_newline_stays_on_one_heading_line():
    out = render_section(cap(5, "Part\n# Injected\r\n  Two"), hl(), UTC)
    heading = out.splitlines()[0]
    assert heading == "## p.5 · Part # Injected Two · 2026-11-08 21:14"
    assert out.splitlines()[1] == ""


def test_whitespace_only_chapter_is_omitted():
    assert render_section(cap(chapter=" \n "), hl(), UTC).startswith("## 2026-11-08 21:14\n")


def test_title_newline_is_one_h1_line():
    book = Book(slug="s", title="Line one\nLine two\n## sneaky", kind=Kind.fiction)
    out = render_new_file(book)
    assert out.endswith("\n# Line one Line two ## sneaky\n")
    assert read_frontmatter(out)["title"] == "Line one\nLine two\n## sneaky"  # data kept as typed


def test_zero_byte_book_file_gets_frontmatter(tmp_path):
    p = tmp_path / "b.md"
    p.write_bytes(b"")
    append_highlights(p, BOOK, golden_items(), UTC)
    assert p.read_text(encoding="utf-8") == GOLDEN.read_text(encoding="utf-8")


def test_whitespace_only_book_file_gets_frontmatter(tmp_path):
    p = tmp_path / "b.md"
    p.write_bytes(b"\n  \n")
    append_highlights(p, BOOK, golden_items(), UTC)
    assert p.read_text(encoding="utf-8") == GOLDEN.read_text(encoding="utf-8")
