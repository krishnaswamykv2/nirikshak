"""Local LLM client: Ollama /api/chat with a JSON-schema `format`, temperature 0.

Model: NIRIKSHAK_LLM (default gemma3:4b). Host: OLLAMA_HOST (default http://localhost:11434).
Standard library only. The client returns the raw message text; JSON parsing and validation
happen in the caller (agents/guards.py), so a bad answer can be shown and retried.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

DEFAULT_MODEL = "gemma3:4b"
DEFAULT_HOST = "http://localhost:11434"


class LLMError(RuntimeError):
    """Ollama unreachable, timed out, or returned an HTTP error."""


class OllamaClient:
    def __init__(self, model: str | None = None, host: str | None = None, timeout: float = 120.0,
                 num_ctx: int = 8192):
        self.model = model or os.environ.get("NIRIKSHAK_LLM", DEFAULT_MODEL)
        host = host or os.environ.get("OLLAMA_HOST", DEFAULT_HOST)
        self.host = host if host.startswith("http") else f"http://{host}"
        self.timeout = timeout
        self.num_ctx = num_ctx

    def _post(self, path: str, body: dict, timeout: float) -> dict:
        req = urllib.request.Request(self.host.rstrip("/") + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def available(self, timeout: float = 3.0) -> bool:
        """True if Ollama answers and has the model installed."""
        try:
            with urllib.request.urlopen(self.host.rstrip("/") + "/api/tags", timeout=timeout) as r:
                names = {m["name"] for m in json.loads(r.read()).get("models", [])}
        except (OSError, ValueError):
            return False
        return self.model in names or f"{self.model}:latest" in names

    def chat(self, messages: list[dict], schema: dict, step: str = "") -> str:
        """One chat completion constrained to `schema`. Retries once on a transport error."""
        body = {"model": self.model, "messages": messages, "stream": False, "format": schema,
                "options": {"temperature": 0, "seed": 0, "num_ctx": self.num_ctx}}
        last: Exception | None = None
        for _ in range(2):
            try:
                return self._post("/api/chat", body, self.timeout)["message"]["content"]
            except (OSError, urllib.error.URLError, KeyError, ValueError) as e:   # incl. timeouts
                last = e
        raise LLMError(f"Ollama call failed ({step or 'chat'}, {self.model} at {self.host}): {last}")
