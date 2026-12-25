"""Real LLM provider tests. No mocks and no canned answers.

These call the configured provider. They skip only when no LLM API key is set.
"""
from __future__ import annotations

import os

import pytest

from repolore.llm import available_providers, get_llm

HAS_KEY = bool(available_providers())
needs_key = pytest.mark.skipif(not HAS_KEY, reason="no LLM API key configured")


def test_get_llm_without_key_raises():
    env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY")}
    import subprocess
    import sys

    code = (
        "from repolore.llm import get_llm, LLMConfigError\n"
        "try:\n"
        "    get_llm()\n"
        "except LLMConfigError as e:\n"
        "    print('ERR', e)\n"
    )
    p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert "ERR" in p.stdout and "API key" in p.stdout


@needs_key
def test_real_completion_returns_text_and_usage():
    llm = get_llm()
    text = llm.complete([{"role": "user", "content": "Reply with the single word pong."}])
    assert isinstance(text, str) and text.strip()
    assert "pong" in text.lower()
    usage = llm.usage()
    assert usage["llm_calls"] >= 1
    assert usage["tokens"] > 0
    assert usage["latency_s"] > 0
    assert usage["provider"] in {"gemini", "groq", "openrouter"}


@needs_key
def test_real_structured_output():
    llm = get_llm()
    schema = {
        "type": "object",
        "properties": {"language": {"type": "string"}, "year": {"type": "integer"}},
        "required": ["language", "year"],
    }
    out = llm.complete(
        [{"role": "user", "content": "Python was first released in 1991. Return JSON with language and year."}],
        json_schema=schema,
    )
    assert isinstance(out, dict)
    assert "python" in str(out["language"]).lower()
    assert int(out["year"]) == 1991
