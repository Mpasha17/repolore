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
    assert api_rel <= stored_rel
    # Releases published only as git tags are stored too (moving series tags such as 1.x are not releases).
    clone = small_db.parent / "repo"
    tags = {t for t in git(clone, "tag").split() if not t.endswith(".x")}
    assert stored_rel == api_rel | tags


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


def test_tag_only_releases_are_real_git_tags(small_db, gh):
    """Every release node is a real GitHub release or a real git tag, and tag-only releases link their commits."""
    api_rel = {r["tag_name"] for r in gh.paginate(f"/repos/{SMALL_REPO}/releases")}
    clone = small_db.parent / "repo"
    tags = set(git(clone, "tag").split())
    rows = q(small_db, "SELECT key, meta_json FROM nodes WHERE type='release'")
    tag_only = {k for k, m in rows if '"git_tag"' in (m or "")}
    assert tag_only, "pallets/markupsafe has releases that exist only as git tags"
    assert tag_only == (tags - api_rel) - {t for t in tags if t.endswith(".x")}
    for k, m in rows:
        assert k in api_rel or k in tags
    for k in tag_only:
        sha = git(clone, "rev-list", "-n", "1", k).strip()
        meta = json.loads(dict(rows)[k])
        assert meta["tagged_commit"] == sha
        # The limited sync stores only the 40 most recent commits; a tag whose commits are all older
        # than that window has no stored commit to link.
        window = git(clone, "rev-list", k).split()
        stored = {r[0] for r in q(small_db, "SELECT key FROM nodes WHERE type='commit'")}
        linked = q(small_db, "SELECT COUNT(*) FROM edges WHERE type='part_of_release' AND dst=?", f"release:{k}")[0][0]
        if set(window) & stored:
            assert linked >= 1, k


def test_ownership_documents_match_git_blame(small_db):
    """File ownership documents come from real git blame and name the top blame author."""
    clone = small_db.parent / "repo"
    path = "src/markupsafe/__init__.py"
    body = q(small_db, "SELECT body FROM nodes WHERE id=?", f"file:{path}")[0][0]
    assert body and "git blame" in body
    out = git(clone, "blame", "--line-porcelain", "HEAD", "--", path)
    emails = [l[len("author-mail "):].strip().strip("<>").lower() for l in out.splitlines() if l.startswith("author-mail ")]
    idents = dict(q(small_db, "SELECT email, login FROM identities"))
    counts = {}
    for e in emails:
        who = idents.get(e) or e
        counts[who] = counts.get(who, 0) + 1
    top = max(counts.items(), key=lambda kv: kv[1])[0]
    assert f"largest share of the lines currently in {path} is {top} (" in body, body
    owns = q(small_db, "SELECT src FROM edges WHERE type='owns' AND dst=? ORDER BY json_extract(meta_json, '$.rank')", f"file:{path}")
    assert owns and owns[0][0] == f"person:{top}"
    chunks = q(small_db, "SELECT text FROM chunks WHERE node_id=? AND source='ownership'", f"file:{path}")
    assert chunks and chunks[0][0] == body
