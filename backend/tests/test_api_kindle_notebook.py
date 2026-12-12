"""Multipart capture upload accepts one Kindle notebook PDF plus an optional kind."""

import pytest
from api_helpers import H, new_batch, upload, wait_status
from test_kindle_notebook_pdf import notebook_pdf_bytes

pytestmark = pytest.mark.usefixtures("no_osd")

NOTEBOOK = """\
Tidal Charts

by Lee Brook

https://www.amazon.com/dp/B00EXAMPLE

2 highlights|1 note

Focus

Page 12 | Highlight (Yellow)

The buoy
marks a reef.

Nov 15, 2022

Page xiii | Highlight (Yellow)

Check the tide every day.

Nov 16, 2022

Note: Try this on Monday mornings.

Nov 17, 2022
"""


def _pdf(text: str = NOTEBOOK) -> bytes:
    return notebook_pdf_bytes(text)


def _post(client, batch_id: str, parts: list, *, kind: str | None = None, kind_first: bool = False):
    """Send files. `kind` is a form field, after the files unless kind_first."""
    files = list(parts)
    if kind is not None and not kind_first:
        files.append(("kind", (None, kind)))
    data = {"kind": kind} if kind is not None and kind_first else None
    return client.post(f"/batches/{batch_id}/captures", headers=H, files=files, data=data)


def _notebook_part(name: str, data: bytes, content_type: str = "application/pdf"):
    return ("files", (name, data, content_type))


def test_upload_notebook_pdf_creates_ready_section_captures(client):
    batch_id = new_batch(client)
    # .PDF with a non-PDF content type: the filename is enough.
    # kind is after the file so the route cannot assume field order.
    response = _post(
        client,
        batch_id,
        [_notebook_part("Notebook.PDF", _pdf(), "application/octet-stream")],
        kind="non-fiction",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rejected"] == []
    assert body["skipped"] == 0
    assert len(body["created"]) == 2

    section, note = body["created"]
    assert section["source"] == "kindle"
    assert section["status"] == "ready"
    assert section["image_file"] is None
    assert section["book_slug"] == "tidal-charts"
    assert section["chapter"] == "Focus"
    assert section["notebook_note"] is False
    assert section["notebook_import"] is True
    assert [(h["text"], h["page_label"]) for h in section["highlights"]] == [
        ("The buoy\nmarks a reef.", "12"),
        ("Check the tide every day.", "xiii"),
    ]
    assert note["notebook_note"] is True
    assert note["notebook_import"] is True
    assert note["status"] == "ready"
    assert note["highlights"][0]["text"] == "Try this on Monday mornings."

    batch = client.get(f"/batches/{batch_id}", headers=H).json()
    assert batch["default_book_slug"] == "tidal-charts"
    books = client.get("/books", headers=H).json()
    assert books == [
        {
            "slug": "tidal-charts",
            "title": "Tidal Charts",
            "author": "Lee Brook",
            "kind": "non-fiction",
            "pending": True,
        }
    ]


def test_upload_detects_pdf_by_content_type_without_pdf_suffix(client):
    batch_id = new_batch(client)
    response = _post(
        client,
        batch_id,
        [_notebook_part("export.bin", _pdf(), "application/pdf")],
        kind="fiction",
        kind_first=True,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["skipped"] == 0
    assert body["rejected"] == []
    assert [c["source"] for c in body["created"]] == ["kindle", "kindle"]
    book = client.get("/books", headers=H).json()[0]
    assert book["kind"] == "fiction"


def test_new_notebook_without_kind_is_422_and_writes_nothing(client):
    batch_id = new_batch(client)
    response = _post(client, batch_id, [_notebook_part("tidal-charts.pdf", _pdf())])
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "notebook_kind_required"
    assert error["details"] == {"title": "Tidal Charts", "author": "Lee Brook"}

    batch = client.get(f"/batches/{batch_id}", headers=H).json()
    assert batch["captures"] == []
    assert batch["default_book_slug"] is None
    assert client.get("/books", headers=H).json() == []

    # The book now exists, so a retry without kind reuses it.
    created = client.post(
        "/books", headers=H, json={"title": "Tidal Charts", "author": "Lee Brook", "kind": "fiction"}
    )
    assert created.status_code == 200
    retry = _post(client, batch_id, [_notebook_part("tidal-charts.pdf", _pdf())])
    assert retry.status_code == 200, retry.text
    assert len(retry.json()["created"]) == 2
    assert client.get("/books", headers=H).json()[0]["kind"] == "fiction"


def test_upload_skips_quotes_already_in_the_book(client):
    batch_id = new_batch(client)
    path = client.app.state.services.books.book_path("tidal-charts")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\n"
        "title: Tidal Charts\n"
        "author: Lee Brook\n"
        "kind: non-fiction\n"
        "---\n\n"
        "# Tidal Charts\n\n"
        "## p.12 · Focus · 2022-11-15 00:00\n\n"
        "> The  buoy   marks a reef.\n\n"
        "<!-- nt:highlight=01ARZ3NDEKTSV4RRFFQ69G5FAV -->\n",
        encoding="utf-8",
    )

    response = _post(client, batch_id, [_notebook_part("tidal-charts.pdf", _pdf())])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rejected"] == []
    assert body["skipped"] == 1
    assert len(body["created"]) == 2
    section, note = body["created"]
    assert [(h["text"], h["page_label"]) for h in section["highlights"]] == [
        ("Check the tide every day.", "xiii")
    ]
    assert note["notebook_note"] is True
    assert note["notebook_import"] is True


def test_mixed_photo_and_pdf_enqueues_only_the_photo(client, make_image):
    batch_id = new_batch(client)
    photo = make_image("page.png")
    response = _post(
        client,
        batch_id,
        [
            ("files", (photo.name, photo.read_bytes(), "image/png")),
            _notebook_part("tidal-charts.pdf", _pdf()),
        ],
        kind="non-fiction",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rejected"] == []
    assert body["skipped"] == 0
    photos = [c for c in body["created"] if c["source"] == "photo"]
    kindle = [c for c in body["created"] if c["source"] == "kindle"]
    assert len(photos) == 1
    assert len(kindle) == 2
    assert all(c["status"] == "ready" for c in kindle)
    ready = wait_status(client, batch_id, photos[0]["id"], "ready")
    assert [h["text"] for h in ready["highlights"]] == ["lanterns along the quay"]


def test_photo_only_upload_reports_zero_skipped(client, make_image):
    batch_id = new_batch(client)
    response = upload(client, batch_id, make_image("page.png"))
    assert response.status_code == 200
    assert response.json()["skipped"] == 0


def test_second_pdf_in_one_request_is_rejected(client):
    batch_id = new_batch(client)
    response = _post(
        client,
        batch_id,
        [
            _notebook_part("first.pdf", _pdf()),
            _notebook_part("second.pdf", _pdf()),
        ],
        kind="non-fiction",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["created"]) == 2
    assert all(c["source"] == "kindle" for c in body["created"])
    assert body["rejected"] == [{"filename": "second.pdf", "reason": "too_many_notebooks"}]
    assert body["skipped"] == 0
    assert len(client.get(f"/batches/{batch_id}", headers=H).json()["captures"]) == 2


def test_unparseable_pdf_is_rejected_without_creating_captures(client):
    batch_id = new_batch(client)
    response = _post(
        client,
        batch_id,
        [_notebook_part("notes.pdf", b"not a pdf")],
        kind="non-fiction",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == []
    assert body["skipped"] == 0
    assert body["rejected"] == [{"filename": "notes.pdf", "reason": "unsupported_notebook"}]
    assert client.get(f"/batches/{batch_id}", headers=H).json()["captures"] == []
    assert client.get("/books", headers=H).json() == []
