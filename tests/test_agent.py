"""Real tests for the LLM layer, tools and agent.

No mocks: tool and agent tests run on the real synced pallets/click DB and clone when it is
available, otherwise on the small real pallets/markupsafe sync from tests/conftest.py (as in CI).
LLM tests call the real provider and skip only when no API key is configured.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from tests.conftest import SMALL_REPO

from repolore.agent.tools import RepoNotSynced, Toolbox, repo_dir
from repolore.llm import LLMConfigError, available_providers, get_llm

REPO = "pallets/click"
HAS_KEY = bool(available_providers())
HAS_DB = (repo_dir(REPO) / "repolore.db").exists()

needs_key = pytest.mark.skipif(not HAS_KEY, reason="no LLM API key configured")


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
@pytest.mark.skipif(os.environ.get("GITHUB_ACTIONS") == "true", reason="CI runs only the short real LLM calls")
def test_llm_structured_output_real():
    llm = get_llm()
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
    out = llm.complete([{"role": "user", "content": "How many days are in a week? Answer as JSON {\"n\": ...}."}],
                       json_schema=schema)
    assert isinstance(out, dict) and out["n"] == 7
    u = llm.usage()
    assert u["llm_calls"] >= 1 and u["tokens"] > 0 and u["latency_s"] > 0


@pytest.fixture(scope="module")
def tb(request):
    """Real pallets/click when synced; otherwise the small real pallets/markupsafe sync."""
    if HAS_DB:
        return Toolbox(REPO)
    stats = request.getfixturevalue("small_stats")
    os.environ["REPOLORE_DATA_DIR"] = str(Path(stats.db_path).parent.parent)
    return Toolbox(SMALL_REPO)


def _repo_of(tb) -> str:
    return tb.repo if hasattr(tb, "repo") else REPO


def _main_file(tb) -> str:
    files = tb.find_files("__init__.py")
    src = [f for f in files if f.startswith("src/")] or files
    return src[0]


def _check_answer(tb, ans):
    gh = re.compile(r"^https://github\.com/" + re.escape(_repo_of(tb))
                    + r"/(issues/\d+|pull/\d+|commit/[0-9a-f]{40}|blob/[0-9a-f]{40}/.+|releases/tag/.+)$")
    assert set(ans) >= {"question", "answer_markdown", "citations", "steps", "confidence", "usage"}
    assert ans["usage"]["llm_calls"] >= 3
    assert ans["steps"]
    for c in ans["citations"]:
        assert gh.match(c["url"]), c
        if c["id"].startswith(("issue:", "pr:", "commit:", "person:")) and not c["id"].startswith("commit:"):
            assert tb.get_node_raw(c["id"]) is not None, c
        # every citation URL must appear inline in the answer
        assert c["url"] in ans["answer_markdown"] or ans["answer_markdown"].startswith("Not found"), c


@needs_key
@pytest.mark.skipif(os.environ.get("GITHUB_ACTIONS") == "true", reason="CI runs only the short real LLM calls")
def test_agent_who_owns_main_file(tb):
    from repolore.agent import ask

    path = "src/click/core.py" if _repo_of(tb) == REPO else _main_file(tb)
    events = []
    ans = ask(_repo_of(tb), f"Who owns {path}?", on_event=events.append)
    _check_answer(tb, ans)
    assert events and events[-1]["type"] == "done"
    assert ans["answer_markdown"].strip()


@needs_key
@pytest.mark.skipif(os.environ.get("GITHUB_ACTIONS") == "true", reason="CI runs only the short real LLM calls")
def test_agent_says_not_found_for_absent_topic(tb):
    from repolore.agent import ask

    name = _repo_of(tb).split("/")[1]
    ans = ask(_repo_of(tb), f"Why does {name} use the nonexistent QuantumFlux teleportation backend?")
    _check_answer(tb, ans)
    assert ans["answer_markdown"].startswith("Not found in the history."), ans["answer_markdown"]
