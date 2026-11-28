import json
import subprocess
from pathlib import Path

import pytest
from api_helpers import (
    H,
    connect,
    error_code,
    put_settings,
    repo_path,
)
from conftest import corrupt_batch

from note_taker.extractors.fake import FakeExtractor
from note_taker.paths import DataPaths

# Tesseract isn't installed here; rotation guessing must be inert and fast.
pytestmark = pytest.mark.usefixtures("no_osd")


def test_get_settings_returns_defaults(client):
    r = client.get("/settings", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["notes_repo"]["branch"] == "main"
    assert body["notes_repo"]["books_dir"] == "books"
    assert body["batches"] == {"expiry_days": 30, "warn_days_before": 7}
    assert body["extractor"]["timeout_s"] == 180
    assert body["remote_url_has_credentials"] is False


def test_backend_starts_with_corrupt_settings(tmp_path, make_app):
    data = tmp_path / "data"
    data.mkdir()
    (data / "settings.json").write_text("{corrupt")
    client = make_app()
    assert client.get("/settings", headers=H).json()["notes_repo"]["branch"] == "main"
    assert (data / "settings.json.corrupt").read_text() == "{corrupt"
    assert put_settings(client, branch="notes").status_code == 200


def test_get_batches_survives_one_corrupt_batch(tmp_path, client):
    good = client.post("/batches", headers=H, json={}).json()["id"]
    corrupt_batch(DataPaths(tmp_path / "data"))
    r = client.get("/batches", headers=H)
    assert r.status_code == 200
    assert [b["id"] for b in r.json()] == [good]


def test_put_settings_persists(client):
    r = put_settings(client, remote_url="git@github.com:me/notes.git", branch="notes")
    assert r.status_code == 200
    again = client.get("/settings", headers=H).json()
    assert again["notes_repo"]["remote_url"] == "git@github.com:me/notes.git"
    assert again["notes_repo"]["branch"] == "notes"


@pytest.mark.parametrize(
    "section,field,value",
    [
        ("notes_repo", "books_dir", ""),
        ("notes_repo", "books_dir", "/etc"),
        ("notes_repo", "books_dir", "../outside"),
        ("notes_repo", "books_dir", "a/../../b"),
        ("notes_repo", "books_dir", "-rf"),
        ("notes_repo", "branch", "-x"),
        ("notes_repo", "branch", "a b"),
        ("notes_repo", "branch", "a..b"),
        ("notes_repo", "branch", "a~1"),
        ("notes_repo", "branch", "a:b"),
        ("notes_repo", "branch", "a\x01b"),
        ("notes_repo", "branch", ""),
        ("notes_repo", "remote_url", "-uhack"),
        ("notes_repo", "remote_url", "ext::sh -c touch% /tmp/pwned"),
        ("notes_repo", "remote_url", " -uhack"),
        ("notes_repo", "branch", " -x"),
        ("notes_repo", "local_path", "relative/notes"),
        ("notes_repo", "books_dir", ".git/x"),
        ("notes_repo", "books_dir", "notes/.GIT"),
        ("notes_repo", "books_dir", "a:b"),
        ("notes_repo", "books_dir", "a*b"),
        ("notes_repo", "books_dir", "a?b"),
        ("notes_repo", "books_dir", "a[b"),
        ("notes_repo", "books_dir", "a\\b"),
        ("extractor", "timeout_s", 0),
        ("extractor", "timeout_s", 3601),
        ("extractor", "concurrency", 0),
        ("extractor", "concurrency", 5),
        ("batches", "expiry_days", 0),
        ("batches", "warn_days_before", -1),
    ],
)
def test_put_settings_rejects_unsafe_values(client, section, field, value):
    s = client.get("/settings", headers=H).json()
    s[section][field] = value
    r = client.put("/settings", headers=H, json=s)
    assert r.status_code == 422, (field, value)
    assert error_code(r) == "invalid_settings"
    # Nothing was saved.
    assert client.get("/settings", headers=H).json()[section][field] != value


def test_put_settings_422_lists_offending_fields_and_keeps_the_message(client):
    s = client.get("/settings", headers=H).json()
    s["notes_repo"]["branch"] = "a b"
    s["extractor"]["timeout_s"] = 0
    r = client.put("/settings", headers=H, json=s)
    assert r.status_code == 422
    assert r.json() == {
        "error": {
            "code": "invalid_settings",
            "message": "notes_repo.branch is not a valid branch name; "
            "extractor.timeout_s must be between 1 and 3600",
            "fields": ["notes_repo.branch", "extractor.timeout_s"],
        }
    }


def test_put_settings_rejects_non_http_ollama_url(client):
    s = client.get("/settings", headers=H).json()
    s["extractor"]["ollama"]["base_url"] = "file:///etc/passwd"
    r = client.put("/settings", headers=H, json=s)
    assert r.status_code == 422
    assert error_code(r) == "invalid_settings"


def test_settings_mask_remote_credentials(client):
    r = put_settings(client, remote_url="https://me:ghp_TOKEN@github.com/me/notes.git")
    assert "ghp_TOKEN" not in r.text
    got = client.get("/settings", headers=H)
    assert "ghp_TOKEN" not in got.text
    body = got.json()
    assert body["notes_repo"]["remote_url"] == "https://***@github.com/me/notes.git"
    assert body["remote_url_has_credentials"] is True

    # Sending the masked value back (e.g. saving another field) keeps the real one.
    body["notes_repo"]["branch"] = "notes"
    assert client.put("/settings", headers=H, json=body).status_code == 200
    stored = json.loads((Path(client.app.state.services.paths.settings_file)).read_text())
    assert stored["notes_repo"]["remote_url"] == "https://me:ghp_TOKEN@github.com/me/notes.git"
    assert stored["notes_repo"]["branch"] == "notes"


def test_health_before_connect(client):
    r = client.get("/health", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["extractor"] == {"kind": "ollama", "ok": True, "detail": "ok"}
    assert body["repo"]["cloned"] is False
    assert body["remote"]["ok"] is False


def test_health_reports_unhealthy_extractor(make_app):
    client = make_app(extractor=FakeExtractor(healthy=False))
    body = client.get("/health", headers=H).json()
    assert body["extractor"]["ok"] is False
    assert body["extractor"]["detail"] == "fake extractor is down"


def test_repo_connect_then_health_reports_cloned(client, bare_remote):
    connect(client, bare_remote)
    body = client.get("/health", headers=H).json()
    assert body["repo"]["cloned"] is True
    assert body["repo"]["dirty"] is False
    assert body["remote"] == {"ok": True, "detail": "ok"}
    assert (Path(body["repo"]["path"]) / "README.md").exists()


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def test_health_repo_problem_is_null_when_not_cloned(client):
    assert client.get("/health", headers=H).json()["repo"]["problem"] is None


def test_health_repo_problem_is_null_when_clean(client, bare_remote):
    connect(client, bare_remote)
    assert client.get("/health", headers=H).json()["repo"]["problem"] is None


def test_health_reports_wrong_branch_problem(client, bare_remote):
    connect(client, bare_remote)
    _git(repo_path(client), "checkout", "-b", "wip")
    problem = client.get("/health", headers=H).json()["repo"]["problem"]
    assert set(problem) == {"code", "message"}
    assert problem["code"] == "wrong_branch"
    assert "wip" in problem["message"] and "main" in problem["message"]


def test_health_reports_remote_mismatch_problem_with_credentials_masked(client, bare_remote):
    connect(client, bare_remote)
    _git(repo_path(client), "remote", "set-url", "origin", "https://me:ghp_TOKEN@example.invalid/x.git")
    r = client.get("/health", headers=H)
    problem = r.json()["repo"]["problem"]
    assert problem["code"] == "remote_mismatch"
    assert "example.invalid" in problem["message"]
    assert "ghp_TOKEN" not in r.text


def test_repo_connect_response_includes_problem_null(client, bare_remote):
    body = connect(client, bare_remote).json()
    assert body["cloned"] is True and body["problem"] is None


def test_repo_connect_bad_remote_is_400_with_stderr(client, tmp_path):
    put_settings(client, remote_url=str(tmp_path / "missing.git"))
    r = client.post("/repo/connect", headers=H)
    assert r.status_code == 400
    assert error_code(r) == "git_failed"
    assert r.json()["error"]["message"]  # git's stderr, for the user to act on


def test_repo_connect_masks_credentials_in_stderr(client):
    put_settings(client, remote_url="https://me:ghp_TOKEN@127.0.0.1:1/me/notes.git")
    r = client.post("/repo/connect", headers=H)
    assert r.status_code == 400
    assert "ghp_TOKEN" not in r.text
    assert "ghp_TOKEN" not in client.get("/health", headers=H).text


def test_janitor_run_endpoint(client):
    r = client.post("/janitor/run", headers=H)
    assert r.status_code == 200
    assert r.json() == {"warned": [], "deleted": []}


def test_ping_answers_with_token(client):
    r = client.get("/ping", headers=H)
    assert r.status_code == 200
    assert r.json() == {"ok": True}


def test_ping_requires_token(client):
    assert client.get("/ping").status_code == 401


def test_put_settings_trims_and_expands_repo_fields(client, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    r = put_settings(
        client, remote_url="  git@github.com:me/notes.git ", branch=" notes ",
        books_dir=" books ", local_path=" ~/notes ",
    )
    assert r.status_code == 200, r.text
    repo = client.get("/settings", headers=H).json()["notes_repo"]
    assert repo == {
        "remote_url": "git@github.com:me/notes.git", "branch": "notes",
        "books_dir": "books", "local_path": str(tmp_path / "notes"),
    }


def test_put_settings_blank_local_path_means_default(client):
    assert put_settings(client, local_path="   ").status_code == 200
    assert client.get("/settings", headers=H).json()["notes_repo"]["local_path"] is None


def test_get_settings_summaries_default_off(client):
    body = client.get("/settings", headers=H).json()
    assert body["summaries"] == {"enabled": False, "model": ""}


def test_put_settings_allows_empty_model_when_summaries_disabled(client):
    s = client.get("/settings", headers=H).json()
    s["summaries"] = {"enabled": False, "model": ""}
    assert client.put("/settings", headers=H, json=s).status_code == 200


def test_put_settings_rejects_blank_model_when_summaries_enabled(client):
    s = client.get("/settings", headers=H).json()
    s["summaries"] = {"enabled": True, "model": "   "}
    r = client.put("/settings", headers=H, json=s)
    assert r.status_code == 422
    assert error_code(r) == "invalid_settings"
    assert "summaries.model" in r.json()["error"]["fields"]


def test_put_settings_strips_summaries_model(client):
    s = client.get("/settings", headers=H).json()
    s["summaries"] = {"enabled": True, "model": "  llama3.2  "}
    r = client.put("/settings", headers=H, json=s)
    assert r.status_code == 200, r.text
    assert client.get("/settings", headers=H).json()["summaries"] == {
        "enabled": True,
        "model": "llama3.2",
    }
