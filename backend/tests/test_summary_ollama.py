import json
import os

import httpx
import pytest
import respx

from note_taker.summary_ollama import OllamaTextClient, SummaryModelError

BASE = "http://ollama.test"


@respx.mock
def test_generate_returns_content():
    route = respx.post(f"{BASE}/api/chat").mock(
        return_value=httpx.Response(
            200, json={"message": {"role": "assistant", "content": "## Themes\nHello"}}
        )
    )
    client = OllamaTextClient(BASE, "llama3.2")
    assert client.generate("prompt") == "## Themes\nHello"
    payload = json.loads(route.calls.last.request.content)
    assert payload["model"] == "llama3.2"
    assert payload["stream"] is False
    # Thinking models (e.g. qwen3.5) otherwise spend the whole budget on
    # message.thinking and leave message.content empty.
    assert payload["think"] is False
    # Default Ollama ctx is 4096; a full book of notes fills it and cuts the
    # summary mid-sentence (done_reason=length). Match vision extractor headroom.
    assert payload["options"] == {"temperature": 0, "num_ctx": 8192}
    assert payload["messages"] == [{"role": "user", "content": "prompt"}]


@respx.mock
def test_generate_strips_content():
    respx.post(f"{BASE}/api/chat").mock(
        return_value=httpx.Response(
            200, json={"message": {"role": "assistant", "content": "  padded  \n"}}
        )
    )
    client = OllamaTextClient(BASE, "llama3.2")
    assert client.generate("x") == "padded"


@respx.mock
def test_generate_rejects_empty_content():
    """Thinking models can return 200 with empty content and a full thinking field."""
    respx.post(f"{BASE}/api/chat").mock(
        return_value=httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "",
                    "thinking": "long chain of thought with no final answer",
                }
            },
        )
    )
    client = OllamaTextClient(BASE, "qwen3.5:9b")
    with pytest.raises(SummaryModelError) as exc_info:
        client.generate("prompt")
    assert "empty" in str(exc_info.value).lower()


@respx.mock
def test_generate_rejects_whitespace_only_content():
    respx.post(f"{BASE}/api/chat").mock(
        return_value=httpx.Response(
            200, json={"message": {"role": "assistant", "content": "  \n\t  "}}
        )
    )
    client = OllamaTextClient(BASE, "llama3.2")
    with pytest.raises(SummaryModelError) as exc_info:
        client.generate("prompt")
    assert "empty" in str(exc_info.value).lower()


@respx.mock
def test_generate_rejects_truncated_answer():
    """Long note prompts can leave no room for the completion; refuse a cut-off draft."""
    respx.post(f"{BASE}/api/chat").mock(
        return_value=httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "…the boundary between self-transformation",
                },
                "done": True,
                "done_reason": "length",
            },
        )
    )
    client = OllamaTextClient(BASE, "qwen3.5:9b")
    with pytest.raises(SummaryModelError) as exc_info:
        client.generate("prompt")
    msg = str(exc_info.value).lower()
    assert "room" in msg or "truncat" in msg or "length" in msg


@respx.mock
def test_generate_unreachable():
    respx.post(f"{BASE}/api/chat").mock(side_effect=httpx.ConnectError("nope"))
    client = OllamaTextClient(BASE, "llama3.2")
    with pytest.raises(SummaryModelError) as exc_info:
        client.generate("x")
    msg = str(exc_info.value).lower()
    assert "ollama" in msg or "reach" in msg


@respx.mock
def test_generate_timeout():
    respx.post(f"{BASE}/api/chat").mock(side_effect=httpx.ReadTimeout("slow"))
    client = OllamaTextClient(BASE, "llama3.2", timeout_s=30)
    with pytest.raises(SummaryModelError) as exc_info:
        client.generate("x")
    assert "timed out" in str(exc_info.value).lower() or "30" in str(exc_info.value)


@respx.mock
def test_generate_http_error():
    respx.post(f"{BASE}/api/chat").mock(return_value=httpx.Response(500, text="boom"))
    client = OllamaTextClient(BASE, "llama3.2")
    with pytest.raises(SummaryModelError) as exc_info:
        client.generate("x")
    assert "500" in str(exc_info.value) or "http" in str(exc_info.value).lower()


@pytest.mark.live
def test_live_generate_smoke():
    model = (os.environ.get("NOTE_TAKER_SUMMARY_MODEL") or "").strip()
    if not model:
        pytest.skip("set NOTE_TAKER_SUMMARY_MODEL to run live summary smoke")
    base = (os.environ.get("NOTE_TAKER_OLLAMA_URL") or "http://localhost:11434").rstrip("/")
    client = OllamaTextClient(base, model, timeout_s=60)
    text = client.generate("Reply with exactly: ok")
    assert text
