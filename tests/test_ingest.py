"""Real ingestion tests: limited real sync of pallets/markupsafe, checked against the GitHub API."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from tests.conftest import LIMIT, SMALL_REPO, gh_closing, git, needs_github, q
from repolore.ingest.sync import closing_numbers

pytestmark = needs_github


def test_sync_stores_real_nodes_of_every_type(small_db, small_stats):
    counts = dict(q(small_db, "SELECT type, COUNT(*) FROM nodes GROUP BY type"))
    for t in ("issue", "pr", "commit", "file", "person", "release"):
        assert counts.get(t, 0) > 0, f"no {t} nodes: {counts}"
    assert counts["pr"] >= LIMIT and counts["commit"] == LIMIT
    bad = q(small_db, "SELECT id FROM nodes WHERE type IN ('issue','pr') AND (title IS NULL OR url NOT LIKE ?)",
            f"https://github.com/{SMALL_REPO}/%")
    assert bad == []
    assert small_stats.api_requests > 0
    # a finished sync leaves no resume checkpoint behind
    assert q(small_db, "SELECT value FROM meta WHERE key='sync_progress'") == []


def test_pr_522_matches_github(small_db, gh):
    row = q(small_db, "SELECT title, meta_json FROM nodes WHERE id='pr:522'")
    assert row, "PR 522 should be within the 40 most recently updated PRs"
    title, meta = row[0][0], json.loads(row[0][1])
    api = gh.get_json(f"/repos/{SMALL_REPO}/pulls/522")
    assert title == api["title"] == "fix performance regression in striptags"
    assert meta["author"] == api["user"]["login"] == "kmagusiak"
    assert meta["merged"] is True and api["merged"] is True
    assert meta["merge_commit"] == api["merge_commit_sha"]
    files = {r[0][5:] for r in q(small_db, "SELECT dst FROM edges WHERE src='pr:522' AND type='touches'")}
    assert files == {f["filename"] for f in gh.paginate(f"/repos/{SMALL_REPO}/pulls/522/files")}
    assert files == {"CHANGES.rst", "src/markupsafe/__init__.py"}
    author = q(small_db, "SELECT src FROM edges WHERE dst='pr:522' AND type='authored'")
    assert author == [("person:kmagusiak",)]


def test_closes_edges_match_github_closing_references(small_db, gh):
    checked = 0
    found = {}
    for (pid,) in q(small_db, "SELECT id FROM nodes WHERE type='pr'"):
        num = int(pid.split(":")[1])
        graph = {int(d.split(":")[1]) for d, m in q(
            small_db, "SELECT dst, meta_json FROM edges WHERE src=? AND type='closes'", pid)
            if "graphql:closingIssuesReferences" in json.loads(m).get("sources", [])}
        expected = gh_closing(gh, SMALL_REPO, num)
        assert graph == expected, f"closing issues differ for {pid}: {graph} vs {expected}"
        if expected:
            found[num] = expected
        checked += 1
    assert checked >= LIMIT
    assert found.get(522) == {521}, found
    assert found.get(516) == {515}, found


def test_closing_keyword_filter_ignores_negations():
    # real sentences from pallets/click PR bodies and comments
    assert closing_numbers("Although it's the same issue this won't fix "
                           "https://github.com/pallets/click/issues/2894", "pallets/click") == set()
    assert closing_numbers("Remove a check added by #1393 trying to fix #1338. fixes #2355",
                           "pallets/click") == {2355}
    assert closing_numbers("fixes #2246\r\nfixes #2292\r\nfixes #2295", "pallets/click") == {2246, 2292, 2295}


def test_commit_modifies_edges_match_github(small_db, gh):
    repo = small_db.parent / "repo"
    rows = q(small_db, "SELECT key FROM nodes WHERE type='commit' ORDER BY created_at DESC LIMIT 10")
    assert len(rows) == 10
    compared = 0
    for (sha,) in rows:
        graph_files = {r[0][5:] for r in q(small_db, "SELECT dst FROM edges WHERE src=? AND type='modifies'",
                                           f"commit:{sha}")}
        api = gh.get_json(f"/repos/{SMALL_REPO}/commits/{sha}")
        api_files = {f["filename"] for f in api["files"]}
        parents = git(repo, "rev-list", "--parents", "-n1", sha).split()
        if len(parents) <= 2:
            assert graph_files == api_files, sha
            compared += 1
        api_login = (api.get("author") or {}).get("login")
        if api_login:
            meta = json.loads(q(small_db, "SELECT meta_json FROM nodes WHERE id=?", f"commit:{sha}")[0][0])
            assert meta["author_login"] == api_login, sha
    assert compared > 0


def test_comments_and_releases_match_github(small_db, gh):
    api_comments = gh.get_json(f"/repos/{SMALL_REPO}/issues/515")["comments"]
    stored = q(small_db, "SELECT COUNT(*) FROM comments WHERE node_id='issue:515' AND kind='issue_comment'")[0][0]
    assert stored == api_comments == 3
    api_rel = {r["tag_name"] for r in gh.paginate(f"/repos/{SMALL_REPO}/releases")}
    stored_rel = {r[0] for r in q(small_db, "SELECT key FROM nodes WHERE type='release'")}
    assert stored_rel == api_rel


def test_interrupted_sync_resumes_from_checkpoint(data_dir, tmp_path):
    """Kill a real sync while it is fetching pull requests, then rerun: finished phases are skipped."""
    env = dict(os.environ, REPOLORE_DATA_DIR=str(tmp_path), PYTHONUNBUFFERED="1")
    log = tmp_path / "sync.log"
    with open(log, "w") as fh:
        proc = subprocess.Popen([sys.executable, "-m", "repolore.ingest", SMALL_REPO, "--limit", "30", "--no-index"],
                                stdout=fh, stderr=subprocess.STDOUT, env=env)
        deadline = time.time() + 600
        while time.time() < deadline and "issues:" not in log.read_text():
            if proc.poll() is not None:
                break
            time.sleep(0.2)
        proc.send_signal(signal.SIGKILL)
        proc.wait()
    assert "issues:" in log.read_text(), log.read_text()
    db = tmp_path / "pallets__markupsafe" / "repolore.db"
    progress = json.loads(q(db, "SELECT value FROM meta WHERE key='sync_progress'")[0][0])
    assert "issues" in progress["done"]

    out = subprocess.run([sys.executable, "-m", "repolore.ingest", SMALL_REPO, "--limit", "30"],
                         capture_output=True, text=True, env=env, timeout=1200)
    assert out.returncode == 0, out.stderr
    assert "resuming interrupted sync" in out.stderr
    assert "issues: already done by the interrupted sync, skipping" in out.stderr
    stats = json.loads(out.stdout)
    assert stats["nodes"]["commit"] == 30 and stats["nodes"]["pr"] >= 30
    assert q(db, "SELECT value FROM meta WHERE key='sync_progress'") == []
    assert q(db, "SELECT COUNT(*) FROM nodes WHERE type IN ('issue','pr') AND title IS NULL")[0][0] == 0
