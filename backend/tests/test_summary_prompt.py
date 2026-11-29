from note_taker.models import NoteSource, SelectableNote
from note_taker.summary_prompt import build_prompt


def test_prompt_includes_notes_and_forbids_followups():
    notes = [
        SelectableNote(
            id="01A",
            book_slug="pc",
            title="Lanterns",
            text="Lanterns marked the narrow channel.",
            page=5,
            source=NoteSource.repo,
        )
    ]
    prompt = build_prompt(book_title="Lantern Crossing", notes=notes)
    assert "Lanterns marked the narrow channel." in prompt
    assert "Lantern Crossing" in prompt
    assert "follow-up" in prompt.lower() or "follow up" in prompt.lower()
    # Instruction should forbid them:
    assert "do not" in prompt.lower()
    assert "only" in prompt.lower() and "provided" in prompt.lower()
