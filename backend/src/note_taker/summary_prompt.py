from note_taker.models import SelectableNote

# Grounding + shape instructions stay in one constant so callers only pass book + notes.
STYLE = """You summarize the user's personal reading notes for one book.
Use ONLY the note texts provided below. Do not use outside knowledge of the book or author.
Do not invent facts, page numbers, or connections that are not in the notes.
Do not append follow-up questions or suggested questions for the user.

Output markdown with:
1. One short opening paragraph (lede) tracing the arc of THESE notes.
2. Numbered thematic sections. When notes have page numbers, include ranges like (pp. 5–49).
3. Under each section, bullet points that start with a short bold lead-in.
Open tensions appear only as bullets inside sections when the notes themselves raise them.
"""


def build_prompt(*, book_title: str, notes: list[SelectableNote]) -> str:
    blocks = []
    for i, n in enumerate(notes, 1):
        page = f"page {n.page}" if n.page is not None else "page unknown"
        blocks.append(f"### Note {i} (id={n.id}, {page})\n{n.text.strip()}")
    return STYLE + f"\nBook title: {book_title}\n\n" + "\n\n".join(blocks)
