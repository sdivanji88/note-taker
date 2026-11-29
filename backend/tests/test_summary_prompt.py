from note_taker.models import NoteSource, SelectableNote
from note_taker.summary_prompt import build_prompt


def test_prompt_includes_notes_and_forbids_followups():
    notes = [
        SelectableNote(
            id="01A",
            book_slug="pc",
            title="Copies",
            text="Copies are scanned minds.",
            page=5,
            source=NoteSource.repo,
        )
    ]
    prompt = build_prompt(book_title="Permutation City", notes=notes)
    assert "Copies are scanned minds." in prompt
    assert "Permutation City" in prompt
    assert "follow-up" in prompt.lower() or "follow up" in prompt.lower()
    # Instruction should forbid them:
    assert "do not" in prompt.lower()
    assert "only" in prompt.lower() and "provided" in prompt.lower()
