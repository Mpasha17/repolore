"""Real tests for the LLM layer, tools and agent.

No mocks: tool tests run on the real synced pallets/click DB and clone, and LLM tests
call the real provider. LLM tests skip only when no API key is configured; data tests
skip only when pallets/click has not been synced.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from repolore.agent.tools import RepoNotSynced, Toolbox, repo_dir
from repolore.llm import LLMConfigError, available_providers, get_llm

REPO = "pallets/click"
HAS_KEY = bool(available_providers())
HAS_DB = (repo_dir(REPO) / "repolore.db").exists()

needs_key = pytest.mark.skipif(not HAS_KEY, reason="no LLM API key configured")
needs_db = pytest.mark.skipif(not HAS_DB, reason="pallets/click not synced (run: repolore sync pallets/click)")

GH = re.compile(r"^https://github\.com/pallets/click/(issues/\d+|pull/\d+|commit/[0-9a-f]{40}|blob/[0-9a-f]{40}/.+)$")


def test_no_key_is_a_clear_error():
    env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "XAI_API_KEY")}
    code = "from repolore.llm import get_llm, LLMConfigError\ntry:\n    get_llm()\nexcept LLMConfigError as e:\n    print('ERR', e)\n"
    p = subprocess.run([os.sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert "ERR" in p.stdout and "API key" in p.stdout


def test_unsynced_repo_is_a_clear_error(tmp_path, monkeypatch=None):
    old = os.environ.get("REPOLORE_DATA_DIR")
    os.environ["REPOLORE_DATA_DIR"] = str(tmp_path)
    try:
        with pytest.raises(RepoNotSynced):
            Toolbox("pallets/nothing-synced-here")
    finally:
        if old is None:
            os.environ.pop("REPOLORE_DATA_DIR", None)
        else:
            os.environ["REPOLORE_DATA_DIR"] = old


@needs_key
def test_llm_structured_output_real():
    llm = get_llm()
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
    out = llm.complete([{"role": "user", "content": "How many days are in a week? Answer as JSON {\"n\": ...}."}],
                       json_schema=schema)
    assert isinstance(out, dict) and out["n"] == 7
    u = llm.usage()
    assert u["llm_calls"] >= 1 and u["tokens"] > 0 and u["latency_s"] > 0


@pytest.fixture(scope="module")
def tb():
    if not HAS_DB:
        pytest.skip("pallets/click not synced")
    return Toolbox(REPO)


@needs_db
def test_tools_on_real_click(tb):
    assert tb.clone is not None and (tb.clone / ".git").exists() or (tb.clone / "HEAD").exists()
    hits = tb.search("sentinel value UNSET", k=5)
    assert hits and all("id" in h and "url" in h for h in hits)
    node = tb.get_node("file:src/click/core.py")
    assert node["node"]["id"] == "file:src/click/core.py"
    files = tb.find_files("core.py")
    assert "src/click/core.py" in files
    log = tb.git_log("src/click/core.py", limit=5)
    assert len(log) == 5 and all(len(c["sha"]) == 40 for c in log)
    rf = tb.read_file("src/click/core.py", start=1, end=5)
    assert rf["content"].startswith("1: ") and rf["ref"] == tb.head_sha()
    bl = tb.blame("src/click/core.py", 1, 5)
    assert len(bl["lines"]) == 5 and all(len(l["commit"]) == 40 for l in bl["lines"])
    fh = tb.file_history("src/click/core.py")
    assert fh["git_log"]
    ow = tb.owners("src/click/core.py")
    assert ow["owners"]


def _check_answer(tb, ans):
    assert set(ans) >= {"question", "answer_markdown", "citations", "steps", "confidence", "usage"}
    assert ans["usage"]["llm_calls"] >= 3
    assert ans["steps"]
    for c in ans["citations"]:
        assert GH.match(c["url"]), c
        if c["id"].startswith(("issue:", "pr:", "commit:", "person:")) and not c["id"].startswith("commit:"):
            assert tb.get_node_raw(c["id"]) is not None, c
        # every citation URL must appear inline in the answer
        assert c["url"] in ans["answer_markdown"] or ans["answer_markdown"].startswith("Not found"), c


@needs_key
@needs_db
def test_agent_who_owns_core(tb):
    from repolore.agent import ask

    events = []
    ans = ask(REPO, "Who owns src/click/core.py?", on_event=events.append)
    _check_answer(tb, ans)
    assert events and events[-1]["type"] == "done"
    assert ans["answer_markdown"].strip()


@needs_key
@needs_db
def test_agent_says_not_found_for_absent_topic(tb):
    from repolore.agent import ask

    ans = ask(REPO, "Why does click use the nonexistent QuantumFlux teleportation backend?")
    _check_answer(tb, ans)
    assert ans["answer_markdown"].startswith("Not found in the history."), ans["answer_markdown"]
