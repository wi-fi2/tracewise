"""A small OpenAI-compatible chat client with an on-disk response cache.

Every response is stored under a SHA-256 of the full request (model, messages, tools, settings). A
cached request is never sent again, so a run can be replayed offline exactly; with `replay_only` a
cache miss is an error instead of a network call. Keys are read from environment variables at call
time and never written anywhere.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

PROVIDERS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "ollama": ("http://localhost:11434/v1", None),
}
# Pinned default: the model the headline results were produced with. The run was started on
# gemini-3.5-flash-lite, whose free-tier daily quota ran out part-way; see results/eval/runs/.
DEFAULT_PROVIDER, DEFAULT_MODEL = "gemini", "gemini-3.1-flash-lite"


class CacheMiss(RuntimeError):
    pass


class LLMError(RuntimeError):
    pass


@dataclass
class Usage:
    calls: int = 0
    cached: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


def request_key(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass
class LLM:
    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_MODEL
    cache_dir: Path | None = Path("results/llm-cache")
    replay_only: bool = False
    temperature: float = 0.0
    timeout_s: float = 120.0
    max_retries: int = 6
    min_interval_s: float = float(os.environ.get("TRACEWISE_MIN_INTERVAL", "4.5"))  # stay under free-tier RPM
    usage: Usage = field(default_factory=Usage)
    _last_call: float = 0.0
    _client: httpx.Client | None = None

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"

    def _path(self, key: str) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / key[:2] / f"{key}.json"

    def chat(self, messages: list[dict], tools: list[dict] | None = None, json_mode: bool = False) -> dict:
        """Return the assistant message (a dict with 'content' and maybe 'tool_calls')."""
        payload: dict = {"model": self.model, "messages": messages, "temperature": self.temperature}
        if tools:
            payload["tools"] = tools
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        key = request_key(payload)
        path = self._path(key)
        if path is not None and path.exists():
            self.usage.cached += 1
            return json.loads(path.read_text())["message"]
        if self.replay_only:
            raise CacheMiss(f"no cached response for request {key[:12]} ({self.name})")
        data = self._post(payload)
        message = data["choices"][0]["message"]
        message = {k: v for k, v in message.items() if v is not None}
        message.setdefault("content", None)
        usage = data.get("usage") or {}
        self.usage.calls += 1
        self.usage.prompt_tokens += usage.get("prompt_tokens", 0)
        self.usage.completion_tokens += usage.get("completion_tokens", 0)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            record = {"model": data.get("model", self.model), "provider": self.provider, "message": message, "usage": usage}
            path.write_text(json.dumps(record, ensure_ascii=False, indent=1))
        return message

    def _http(self) -> httpx.Client:
        if self._client is None:
            # TRACEWISE_IPV4=1 binds to IPv4 for networks where IPv6 is advertised but does not route.
            transport = httpx.HTTPTransport(local_address="0.0.0.0") if os.environ.get("TRACEWISE_IPV4") else None
            self._client = httpx.Client(timeout=self.timeout_s, transport=transport)
        return self._client

    def _post(self, payload: dict) -> dict:
        base, key_env = PROVIDERS[self.provider]
        if self.provider == "ollama":
            base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/") + "/v1"
        headers = {}
        if key_env:
            key = os.environ.get(key_env)
            if not key:
                raise LLMError(f"{key_env} is not set")
            headers["Authorization"] = f"Bearer {key}"
        delay = 5.0
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval_s - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            try:
                r = self._http().post(f"{base}/chat/completions", json=payload, headers=headers)
            except httpx.TransportError as e:
                if attempt == self.max_retries:
                    raise LLMError(f"transport error: {e}") from e
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 200:
                data = r.json()
                if data.get("choices"):
                    return data
                err = f"no choices in response: {str(data)[:300]}"
            else:
                err = f"HTTP {r.status_code}: {r.text[:300]}"
                if r.status_code not in (429, 500, 502, 503, 504):
                    raise LLMError(err)
                if "per day" in r.text.lower() or "perday" in r.text.lower():
                    raise LLMError("daily quota exhausted: " + err)
                retry_after = r.headers.get("retry-after")
                if retry_after and retry_after.replace(".", "", 1).isdigit():
                    delay = max(delay, min(float(retry_after), 120.0))
            if attempt == self.max_retries:
                raise LLMError(err)
            time.sleep(delay)
            delay = min(delay * 2, 120.0)
        raise LLMError("unreachable")


class ScriptedLLM:
    """A stand-in for tests and keyless demos: returns pre-written assistant messages in order."""

    name = "scripted"

    def __init__(self, messages: list[dict]):
        self._messages = list(messages)
        self.requests: list[list[dict]] = []
        self.usage = Usage()

    def chat(self, messages: list[dict], tools: list[dict] | None = None, json_mode: bool = False) -> dict:
        self.requests.append(list(messages))
        if not self._messages:
            raise LLMError("script exhausted")
        self.usage.calls += 1
        return self._messages.pop(0)


def tool_call(name: str, args: dict, call_id: str = "c1") -> dict:
    """Build an assistant message that calls one tool (for scripted runs)."""
    return {"role": "assistant", "content": None,
            "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
