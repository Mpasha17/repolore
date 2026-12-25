"""Real LLM providers for RepoLore: Gemini, Groq and OpenRouter.

get_llm() picks a provider from the environment (GEMINI_API_KEY, then
GROQ_API_KEY, then OPENROUTER_API_KEY, unless REPOLORE_LLM_PROVIDER forces one).
With no key it raises LLMConfigError; it never returns a canned answer.
"""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from typing import Any

import httpx

Message = dict[str, str]


class LLMError(RuntimeError):
    """A provider call failed."""


class LLMConfigError(LLMError):
    """No usable provider/key is configured."""


class LLMRateLimitError(LLMError):
    """The provider kept rate limiting after all retries."""


def _strip_fences(text: str) -> str:
    t = text.strip()
    m = re.match(r"^\x60\x60\x60(?:json)?\s*(.*?)\s*\x60\x60\x60$", t, re.S)
    return m.group(1) if m else t


def parse_json(text: str) -> Any:
    """Parse JSON from model text, tolerating code fences and prose around it."""
    t = _strip_fences(text)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = t.find(opener)
        while start != -1:
            depth, in_str, esc = 0, False, False
            for i in range(start, len(t)):
                ch = t[i]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(t[start : i + 1])
                        except json.JSONDecodeError:
                            break
            start = t.find(opener, start + 1)
    raise LLMError(f"model did not return valid JSON: {text[:300]!r}")


class _Retryable(Exception):
    def __init__(self, status: int, detail: str, retry_after: float | None = None):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail
        self.retry_after = retry_after


def _is_network_error(e: Exception) -> bool:
    if isinstance(e, (httpx.TransportError, TimeoutError, ConnectionError)):
        return True
    return type(e).__name__ in {"ConnectError", "ReadTimeout", "RemoteProtocolError", "ServerError"}


def _retry_after(headers) -> float | None:
    if not headers:
        return None
    val = headers.get("retry-after")
    if val:
        try:
            return min(90.0, float(val))
        except ValueError:
            return None
    return None


class LLM:
    """Base class. Subclasses implement _call."""

    provider = "base"

    def __init__(self, model: str, api_key: str, timeout: float = 60.0, max_retries: int = 4):
        if not api_key:
            raise LLMConfigError(f"No API key for provider {self.provider}.")
        self.model = model
        self._api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self._lock = threading.Lock()
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.latency_s = 0.0
        self.retries = 0

    def usage(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "llm_calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "tokens": self.prompt_tokens + self.completion_tokens,
            "latency_s": round(self.latency_s, 3),
            "retries": self.retries,
        }

    def _record(self, prompt_tokens: int, completion_tokens: int, latency: float) -> None:
        with self._lock:
            self.calls += 1
            self.prompt_tokens += int(prompt_tokens or 0)
            self.completion_tokens += int(completion_tokens or 0)
            self.latency_s += latency

    def complete(
        self,
        messages: list[Message],
        json_schema: dict | None = None,
        temperature: float = 0,
    ) -> str | dict:
        """Return model text, or parsed JSON when json_schema is given."""
        attempt = 0
        json_retries = 0
        while True:
            t0 = time.perf_counter()
            try:
                text, p_tok, c_tok = self._call(messages, json_schema, temperature)
                self._record(p_tok, c_tok, time.perf_counter() - t0)
                if hasattr(self, "_model_failures"):
                    self._model_failures[self.model] = 0
            except _Retryable as e:
                self._record(0, 0, time.perf_counter() - t0)
                attempt += 1
                if attempt > self.max_retries:
                    cls = LLMRateLimitError if e.status == 429 else LLMError
                    raise cls(
                        f"{self.provider} ({self.model}) failed after {attempt} attempts: "
                        f"HTTP {e.status}: {e.detail[:300]}"
                    ) from None
                delay = e.retry_after if e.retry_after is not None else min(25.0, 2.0 ** attempt)
                with self._lock:
                    self.retries += 1
                time.sleep(delay + random.uniform(0, 0.5))
                continue
            except LLMError:
                self._record(0, 0, time.perf_counter() - t0)
                raise
            except Exception as e:  # network errors etc.
                self._record(0, 0, time.perf_counter() - t0)
                if _is_network_error(e) and attempt < self.max_retries:
                    attempt += 1
                    with self._lock:
                        self.retries += 1
                    time.sleep(min(25.0, 2.0 ** attempt) + random.uniform(0, 0.5))
                    continue
                raise LLMError(f"{self.provider} ({self.model}) call failed: {type(e).__name__}: {e}") from e
            if json_schema is None:
                return text
            try:
                return parse_json(text)
            except LLMError:
                if json_retries < 2:
                    json_retries += 1
                    continue
                raise

    def _call(self, messages, json_schema, temperature) -> tuple[str, int, int]:
        raise NotImplementedError


class GeminiLLM(LLM):
    provider = "gemini"
    _FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3.6-flash")

    def __init__(self, model: str | None = None, api_key: str | None = None, **kw):
        from google import genai
        from google.genai import types

        pinned = model or os.environ.get("REPOLORE_LLM_MODEL")
        super().__init__(pinned or self._FALLBACK_MODELS[0],
                         api_key or os.environ.get("GEMINI_API_KEY", ""), **kw)
        self._pinned_model = bool(pinned)
        self._exhausted_models: set[str] = set()
        self._model_failures: dict[str, int] = {}
        # Free-tier 429/503 bursts need more attempts than a single model switch.
        if "max_retries" not in kw:
            self.max_retries = 8
        self._client = genai.Client(
            api_key=self._api_key,
            http_options=types.HttpOptions(timeout=int(self.timeout * 1000)),
        )
        self._thinking = True

    def _call(self, messages, json_schema, temperature):
        from google.genai import errors, types

        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = []
        for m in messages:
            if m["role"] == "system":
                continue
            role = "model" if m["role"] == "assistant" else "user"
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=m["content"])]))
        cfg: dict[str, Any] = {"temperature": temperature}
        if system:
            cfg["system_instruction"] = system
        if json_schema is not None:
            cfg["response_mime_type"] = "application/json"
            cfg["response_json_schema"] = json_schema
        if self._thinking:
            # Decision/extraction calls: keep thinking short for latency.
            try:
                cfg["thinking_config"] = types.ThinkingConfig(thinking_level=os.environ.get("REPOLORE_GEMINI_THINKING", "low"))
            except Exception:
                self._thinking = False
        try:
            resp = self._client.models.generate_content(
                model=self.model, contents=contents, config=types.GenerateContentConfig(**cfg)
            )
        except errors.APIError as e:
            code = int(getattr(e, "code", 0) or 0)
            msg = str(getattr(e, "message", e))
            if code in (429, 503, 504) and not self._pinned_model:
                self._model_failures[self.model] = self._model_failures.get(self.model, 0) + 1
                preferred = self._FALLBACK_MODELS[0]
                # A single failure on the preferred model is often transient. Retry it
                # before moving to the fallback, which may itself be out of quota.
                if self.model == preferred and self._model_failures[self.model] < 2:
                    raise _Retryable(code, msg, retry_after=3.0) from None
                self._exhausted_models.add(self.model)
                for cand in self._FALLBACK_MODELS:
                    if cand not in self._exhausted_models:
                        self.model = cand
                        raise _Retryable(code, msg, retry_after=1.0) from None
                # Both flash models failed this round. Return to gemini-3.5-flash-lite
                # after a pause; a later attempt can succeed once a burst clears.
                self._exhausted_models.clear()
                self.model = preferred
                raise _Retryable(code, msg, retry_after=6.0) from None
            if code == 429 or code >= 500:
                raise _Retryable(code, msg) from None
            if code == 400 and "thinking" in msg.lower() and "thinking_config" in cfg:
                self._thinking = False
                cfg.pop("thinking_config", None)
                resp = self._client.models.generate_content(
                    model=self.model, contents=contents, config=types.GenerateContentConfig(**cfg)
                )
            else:
                raise LLMError(f"gemini ({self.model}) HTTP {code}: {msg}") from None
        text = resp.text or ""
        if not text:
            fr = resp.candidates[0].finish_reason if resp.candidates else None
            raise LLMError(f"gemini ({self.model}) returned no text (finish_reason={fr})")
        um = resp.usage_metadata
        p = getattr(um, "prompt_token_count", 0) or 0
        c = (getattr(um, "candidates_token_count", 0) or 0) + (getattr(um, "thoughts_token_count", 0) or 0)
        return text, p, c


class _OpenAICompatLLM(LLM):
    base_url = ""

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

    def _call(self, messages, json_schema, temperature):
        msgs = [{"role": m["role"], "content": m["content"]} for m in messages]
        body: dict[str, Any] = {"model": self.model, "messages": msgs, "temperature": temperature}
        if json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "response", "schema": json_schema},
            }
        with httpx.Client(timeout=self.timeout) as client:
            r = client.post(f"{self.base_url}/chat/completions", headers=self._headers(), json=body)
            if r.status_code == 400 and json_schema is not None and (
                "schema" in r.text.lower()
                or "response_format" in r.text.lower()
                or "json_validate_failed" in r.text.lower()
                or "tool_use_failed" in r.text.lower()
            ):
                # Model without json_schema support or strict validation failure: fall back to JSON mode, then plain prompt.
                body["response_format"] = {"type": "json_object"}
                body["messages"] = msgs + [{
                    "role": "system",
                    "content": "Respond with a single JSON object matching this schema: " + json.dumps(json_schema),
                }]
                r = client.post(f"{self.base_url}/chat/completions", headers=self._headers(), json=body)
                if r.status_code == 400 and ("json_validate_failed" in r.text.lower() or "tool_use_failed" in r.text.lower()):
                    body.pop("response_format", None)
                    r = client.post(f"{self.base_url}/chat/completions", headers=self._headers(), json=body)
        if r.status_code == 429 or r.status_code >= 500:
            raise _Retryable(r.status_code, r.text, _retry_after(r.headers))
        if r.status_code == 402:
            raise LLMError(f"{self.provider} ({self.model}) HTTP 402: insufficient credit. {r.text[:200]}")
        if r.status_code >= 400:
            raise LLMError(f"{self.provider} ({self.model}) HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        if not data.get("choices"):
            raise LLMError(f"{self.provider} returned no choices: {json.dumps(data)[:300]}")
        text = data["choices"][0]["message"].get("content") or ""
        usage = data.get("usage") or {}
        return text, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)


class GroqLLM(_OpenAICompatLLM):
    provider = "groq"
    base_url = "https://api.groq.com/openai/v1"

    def __init__(self, model: str | None = None, api_key: str | None = None, **kw):
        super().__init__(model or os.environ.get("REPOLORE_LLM_MODEL") or "qwen/qwen3.8-27b",
                         api_key or os.environ.get("GROQ_API_KEY", ""), **kw)


class OpenRouterLLM(_OpenAICompatLLM):
    provider = "openrouter"
    base_url = "https://openrouter.ai/api/v1"

    def __init__(self, model: str | None = None, api_key: str | None = None, **kw):
        super().__init__(model or os.environ.get("REPOLORE_LLM_MODEL") or "openai/gpt-oss-20b",
                         api_key or os.environ.get("OPENROUTER_API_KEY", ""), **kw)



class FallbackLLM(LLM):
    """Try the primary real provider, then the next configured real provider.

    Used only when the caller did not force a provider. It never returns a canned answer.
    """

    def __init__(self, primary: LLM, secondary: LLM):
        self.primary = primary
        self.secondary = secondary
        self.provider = primary.provider
        self.model = primary.model
        self._active = primary
        self.tight_context = secondary.provider == "groq"

    @property
    def calls(self) -> int:
        return self.primary.calls + self.secondary.calls

    def usage(self) -> dict[str, Any]:
        a = self.primary.usage()
        b = self.secondary.usage()
        return {
            "provider": self._active.provider,
            "model": self._active.model,
            "llm_calls": a["llm_calls"] + b["llm_calls"],
            "prompt_tokens": a["prompt_tokens"] + b["prompt_tokens"],
            "completion_tokens": a["completion_tokens"] + b["completion_tokens"],
            "tokens": a["tokens"] + b["tokens"],
            "latency_s": round(a["latency_s"] + b["latency_s"], 3),
            "retries": a["retries"] + b["retries"],
        }

    def complete(self, messages, json_schema=None, temperature: float = 0):
        if self._active is self.secondary:
            return self.secondary.complete(messages, json_schema, temperature)
        try:
            out = self.primary.complete(messages, json_schema, temperature)
            self._active = self.primary
            self.provider = self.primary.provider
            self.model = self.primary.model
            return out
        except LLMError:
            out = self.secondary.complete(messages, json_schema, temperature)
            self._active = self.secondary
            self.provider = self.secondary.provider
            self.model = self.secondary.model
            return out


_PROVIDERS = {"gemini": GeminiLLM, "groq": GroqLLM, "openrouter": OpenRouterLLM}
_KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY"}


def available_providers() -> list[str]:
    return [p for p in ("gemini", "groq", "openrouter") if os.environ.get(_KEYS[p])]


def get_llm(provider: str | None = None, model: str | None = None) -> LLM:
    """Pick a real provider from env. Raises LLMConfigError when no key is set."""
    forced = provider or os.environ.get("REPOLORE_LLM_PROVIDER")
    if forced:
        forced = forced.lower()
        if forced not in _PROVIDERS:
            raise LLMConfigError(f"Unknown LLM provider {forced!r}; choose gemini, groq or openrouter.")
        if not os.environ.get(_KEYS[forced]):
            raise LLMConfigError(f"LLM provider {forced} selected but {_KEYS[forced]} is not set.")
        return _PROVIDERS[forced](model=model)
    avail = available_providers()
    if not avail:
        raise LLMConfigError(
            "No LLM API key found. Set GEMINI_API_KEY, GROQ_API_KEY or OPENROUTER_API_KEY. "
            "RepoLore does not produce answers without a real model."
        )
    primary = _PROVIDERS[avail[0]](model=model)
    if len(avail) == 1:
        return primary
    # If Gemini is out of quota, continue on the next real provider (Groq).
    if isinstance(primary, GeminiLLM):
        primary.max_retries = min(primary.max_retries, 4)
    secondary = _PROVIDERS[avail[1]](model=None if avail[1] != avail[0] else model)
    return FallbackLLM(primary, secondary)
