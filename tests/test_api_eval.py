"""Real tests for the API, web UI and eval set.

No mocks: the API tests sync a small real public repository (pallets/markupsafe, limited to the
40 most recently updated issues, pull requests and commits) from GitHub into a temporary data
directory, and the ask tests call the real LLM. Sync tests skip without a GitHub token; LLM tests
skip without an LLM API key.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from repolore.ingest.github import resolve_token
from repolore.llm import available_providers

ROOT = Path(__file__).resolve().parent.parent
SMALL_REPO = "pallets/markupsafe"

needs_github = pytest.mark.skipif(resolve_token(None) is None, reason="no GitHub token available")
needs_key = pytest.mark.skipif(not available_providers(), reason="no LLM API key configured (GEMINI_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY)")


def test_eval_set_every_gold_label_has_a_source_url():
    items = json.loads((ROOT / "eval" / "data" / "questions.json").read_text())["items"]
    assert len(items) >= 100
    ids = [i["id"] for i in items]
    assert len(ids) == len(set(ids))
    for i in items:
        sourced = {s.get("id") for s in i["sources"] if str(s.get("url", "")).startswith("https://github.com/")}
        for g in i["gold_ids"]:
            assert g in sourced, f"{i['id']}: gold {g} has no source URL"
        assert i["question"] and i["gold_answer"]


def test_eval_metrics_exact_match_rules():
    from eval.metrics import exact_match, same_id

    why = {"category": "why", "gold_ids": ["pr:3137", "issue:3136"]}
    assert exact_match(why, "PR #3137 hid UNSET values.", [])
    assert not exact_match(why, "PR #31370 did it.", [])
    owner = {"category": "owner", "gold_ids": ["person:davidism"], "gold_logins": ["davidism"]}
    assert exact_match(owner, "davidism wrote most lines", [])
    rel = {"category": "release", "gold_ids": ["release:8.1.7"], "gold_answer": "8.1.7"}
    assert exact_match(rel, "It shipped in 8.1.7.", [])
    assert not exact_match(rel, "It shipped in 8.1.70.", [])
    assert same_id("commit:d0368817", "commit:d036881798e34289a49b18a5c550c7cf687e5a7a")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("repolore-api-data")
    old = os.environ.get("REPOLORE_DATA_DIR")
    os.environ["REPOLORE_DATA_DIR"] = str(data_dir)
    from repolore.api.app import app

    with TestClient(app) as c:
        yield c
    if old is None:
        os.environ.pop("REPOLORE_DATA_DIR", None)
    else:
        os.environ["REPOLORE_DATA_DIR"] = old


def test_health_and_ui(client):
    h = client.get("/health")
    assert h.status_code == 200 and h.json()["status"] == "ok"
    page = client.get("/")
    assert page.status_code == 200 and "RepoLore" in page.text
    assert client.get("/static/app.js").status_code == 200


def test_bad_repo_and_unsynced_repo(client):
    assert client.post("/api/repos", json={"repo": "not a repo"}).status_code == 400
    assert client.get("/api/repos/nobody/nothing/status").status_code == 404
    r = client.post("/api/ask", json={"repo": "nobody/nothing", "question": "why?"})
    assert r.status_code == 404


def _wait_synced(client, repo, timeout=600):
    owner, name = repo.split("/")
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = client.get(f"/api/repos/{owner}/{name}/status").json()
        if s["state"] in ("done", "error"):
            return s
        time.sleep(2)
    raise AssertionError(f"sync of {repo} did not finish in {timeout}s")


@pytest.fixture(scope="module")
def synced(client):
    if resolve_token(None) is None:
        pytest.skip("no GitHub token available")
    r = client.post("/api/repos", json={"repo": f"https://github.com/{SMALL_REPO}", "limit": 40})
    assert r.status_code == 202 and r.json()["repo"] == SMALL_REPO
    s = _wait_synced(client, SMALL_REPO)
    assert s["state"] == "done", s
    return s


@needs_github
def test_background_sync_builds_real_graph(client, synced):
    nodes = synced["stats"]["nodes"]
    assert nodes.get("issue", 0) + nodes.get("pr", 0) > 0
    assert nodes.get("commit", 0) > 0
    repos = {r["repo"]: r for r in client.get("/api/repos").json()}
    assert repos[SMALL_REPO]["synced"] is True


@needs_github
def test_graph_view_returns_real_neighbours(client, synced):
    import sqlite3

    from repolore.agent.tools import repo_dir

    conn = sqlite3.connect(repo_dir(SMALL_REPO) / "repolore.db")
    nid = conn.execute("SELECT id FROM nodes WHERE type='pr' ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    conn.close()
    g = client.get("/api/graph", params={"repo": SMALL_REPO, "ids": nid}).json()
    assert any(n["id"] == nid and n["cited"] for n in g["nodes"])
    assert all(n["url"].startswith("https://github.com/") for n in g["nodes"] if n["url"])


@needs_github
@needs_key
@pytest.mark.skipif(os.environ.get("GITHUB_ACTIONS") == "true", reason="CI runs only the short real LLM calls")
def test_ask_returns_cited_answer(client, synced):
    r = client.post("/api/ask", json={"repo": SMALL_REPO, "question": "Who are the main contributors to src/markupsafe/__init__.py?"})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["answer_markdown"]
    assert a["usage"]["llm_calls"] >= 1
    for c in a["citations"]:
        assert c["url"].startswith("https://github.com/"), c


@needs_github
@needs_key
@pytest.mark.skipif(os.environ.get("GITHUB_ACTIONS") == "true", reason="CI runs only the short real LLM calls")
def test_ask_stream_sends_steps_then_result(client, synced):
    events = []
    with client.stream("GET", "/api/ask/stream", params={"repo": SMALL_REPO, "question": "What changed in the most recent commits?"}) as resp:
        assert resp.status_code == 200
        current = None
        for line in resp.iter_lines():
            if line.startswith("event: "):
                current = line[7:]
            elif line.startswith("data: ") and current:
                events.append((current, json.loads(line[6:])))
    kinds = [e for e, _ in events]
    assert kinds[0] == "start"
    assert "result" in kinds or "error" in kinds, kinds
    assert any(k in ("plan", "tool") for k in kinds), kinds
