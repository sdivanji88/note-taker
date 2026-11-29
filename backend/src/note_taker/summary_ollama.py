"""Thin Ollama chat client for text-only summary generation."""

from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)

_CONNECT_TIMEOUT_S = 5.0


class SummaryModelError(Exception):
    """Ollama could not produce a usable summary response."""


class OllamaTextClient:
    def __init__(self, base_url: str, model: str, timeout_s: float = 180):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s

    def generate(self, prompt: str) -> str:
        body = {
            "model": self.model,
            "stream": False,
            # Disable chain-of-thought so thinking models (qwen3.5, etc.) put
            # the answer in message.content instead of burning the token budget
            # on message.thinking and returning an empty summary.
            "think": False,
            # Default ctx is 4096; a book of notes can fill it and cut the
            # summary mid-sentence (done_reason=length). 8192 matches the
            # vision extractor and leaves room for a full completion.
            "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "user", "content": prompt}],
        }
        # Callers cannot kill a hung generate(); this client must give up first.
        timeout = httpx.Timeout(self.timeout_s, connect=min(_CONNECT_TIMEOUT_S, self.timeout_s))
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(f"{self.base_url}/api/chat", json=body)
            resp.raise_for_status()
            data = resp.json()
        except httpx.TimeoutException as exc:
            raise SummaryModelError(
                f"timed out after {self.timeout_s:g}s waiting for ollama:{self.model}"
            ) from exc
        except httpx.ConnectError as exc:
            raise SummaryModelError(f"Ollama not reachable at {self.base_url}") from exc
        except httpx.HTTPStatusError as exc:
            raise SummaryModelError(f"Ollama returned HTTP {exc.response.status_code}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise SummaryModelError("Ollama request failed") from exc

        # A cut-off draft looks polished until the last bullet ends mid-phrase;
        # refuse it so the user regenerates instead of pushing a truncated summary.
        if data.get("done_reason") == "length":
            log.warning(
                "Ollama summary truncated (done_reason=length) model=%s",
                self.model,
            )
            raise SummaryModelError(
                "the model ran out of room before finishing; try fewer notes or regenerate"
            )

        try:
            content = data["message"]["content"]
        except (KeyError, TypeError) as exc:
            log.warning("unusable Ollama summary output: %s", type(exc).__name__)
            raise SummaryModelError("Ollama returned an unexpected response") from exc
        if not isinstance(content, str):
            raise SummaryModelError("Ollama returned an unexpected response")
        text = content.strip()
        if not text:
            log.warning(
                "empty Ollama summary content model=%s thinking_present=%s",
                self.model,
                bool((data.get("message") or {}).get("thinking")),
            )
            raise SummaryModelError("Ollama returned an empty summary")
        return text
