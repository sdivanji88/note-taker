"""HTTP API for the summarize wizard (Task 9)."""

import pytest
from api_helpers import H, error_code, kindle, new_batch

pytestmark = pytest.mark.usefixtures("no_osd")


class FakeText:
    def __init__(self, text="SUMMARY BODY"):
        self.text = text
        self.calls: list[str] = []

    def generate(self, prompt: str) -> str:
        self.calls.append(prompt)
        return self.text


def _enable_summaries(client, *, model: str = "llama3.2") -> None:
    s = client.get("/settings", headers=H).json()
    s["summaries"] = {"enabled": True, "model": model}
    r = client.put("/settings", headers=H, json=s)
    assert r.status_code == 200, r.text


def _book_with_approved_note(client) -> tuple[str, str]:
    client.post(
        "/books",
        headers=H,
        json={"title": "Lantern Crossing", "author": "Robin Vale", "kind": "fiction"},
    )
    batch_id = new_batch(client, default_book_slug="lantern-crossing")
    c = kindle(client, batch_id, texts=("Lanterns marked the narrow channel.",), book_slug="lantern-crossing")
    r = client.patch(f"/captures/{c['id']}", headers=H, json={"status": "approved"})
    assert r.status_code == 200, r.text
    note_id = r.json()["highlights"][0]["id"]
    return "lantern-crossing", note_id


def test_status_disabled_by_default(client):
    r = client.get("/summaries/status", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is False
    assert body["disabled_reason"]


def test_generate_forbidden_when_disabled(client):
    r = client.post("/summaries/books/x/generate", headers=H, json={"note_ids": []})
    assert r.status_code == 403
    assert error_code(r) == "summaries_disabled"


def test_list_books_forbidden_when_disabled(client):
    r = client.get("/summaries/books", headers=H)
    assert r.status_code == 403
    assert error_code(r) == "summaries_disabled"


def test_list_notes_forbidden_when_disabled(client):
    r = client.get("/summaries/books/x/notes", headers=H)
    assert r.status_code == 403
    assert error_code(r) == "summaries_disabled"


def test_get_draft_forbidden_when_disabled(client):
    r = client.get("/summaries/books/x/draft", headers=H)
    assert r.status_code == 403
    assert error_code(r) == "summaries_disabled"


def test_generate_happy_path_with_fake_text(make_app):
    fake = FakeText(text="GROUNDED SUMMARY")
    client = make_app(text_client_factory=lambda: fake)
    _enable_summaries(client)
    slug, note_id = _book_with_approved_note(client)

    r = client.post(
        f"/summaries/books/{slug}/generate",
        headers=H,
        json={"note_ids": [note_id]},
    )
    assert r.status_code == 200, r.text
    draft = r.json()
    assert draft["body"] == "GROUNDED SUMMARY"
    assert draft["book_slug"] == slug
    assert draft["selected_note_ids"] == [note_id]
    assert draft["model"] == "llama3.2"
    assert fake.calls
    assert "Lanterns" in fake.calls[0]

    got = client.get(f"/summaries/books/{slug}/draft", headers=H)
    assert got.status_code == 200
    assert got.json()["body"] == "GROUNDED SUMMARY"

    books = client.get("/summaries/books", headers=H)
    assert books.status_code == 200
    assert any(b["slug"] == slug for b in books.json())
