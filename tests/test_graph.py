"""Real graph tests on the limited pallets/markupsafe sync."""
from __future__ import annotations

import json

from tests.conftest import SMALL_REPO, git, needs_github, q
from repolore.graph import GraphStore
from repolore.graph.codeowners import match_rule, parse_codeowners

pytestmark = needs_github


def test_get_node_and_neighbors(small_db):
    store = GraphStore(small_db)
    pr = store.get_node("pr:522")
    assert pr["title"] == "fix performance regression in striptags"
    assert store.get_node("522")["id"] in ("issue:522", "pr:522")
    assert store.get_node("does-not-exist") is None
    closed = {n["node"]["id"] for n in store.neighbors("issue:521", ["closes"], "in")}
    assert "pr:522" in closed
    out = store.neighbors("pr:522", ["closes"], "out")
    assert any(n["node"]["id"] == "issue:521" and n["direction"] == "out" for n in out)
    issue = store.get_node("issue:515")
    assert issue["title"] == "Add Android and iOS wheels"
    assert len(issue["comments"]) == 3


def test_file_history_links_commits_prs_issues(small_db):
    store = GraphStore(small_db)
    hist = store.file_history("src/markupsafe/__init__.py")
    assert hist["exists"] and hist["commits"]
    dates = [c["date"] for c in hist["commits"]]
    assert dates == sorted(dates, reverse=True)
    # every listed commit really changed src/markupsafe/__init__.py or one of its earlier names
    repo = small_db.parent / "repo"
    names = set(git(repo, "log", "--format=", "--name-only", "--follow", "HEAD", "--",
                    "src/markupsafe/__init__.py").split())
    assert "src/markupsafe/__init__.py" in names
    shas = set(git(repo, "log", "--format=%H", "--follow", "HEAD", "--", "src/markupsafe/__init__.py").split())
    for c in hist["commits"]:
        assert c["sha"] in shas, c["sha"]
    # the sync is limited to the 40 newest commits, so only those can be expected in file_history
    synced = {r[0] for r in q(small_db, "SELECT key FROM nodes WHERE type='commit'")}
    assert (shas & synced) <= {c["sha"] for c in hist["commits"]}, "file_history missed synced commits that touched the file"


def test_release_membership(small_db, gh):
    repo = small_db.parent / "repo"
    releases = [r[0] for r in q(small_db, "SELECT id FROM nodes WHERE type='release'")]
    assert releases
    checked = 0
    for rid in releases:
        tagged = [d for (d,) in q(small_db, "SELECT dst FROM edges WHERE src=? AND type='references'", rid)
                  if d.startswith("commit:")]
        if not tagged:
            continue
        sha = tagged[0].split(":", 1)[1]
        tag = rid.split(":", 1)[1]
        assert git(repo, "rev-list", "-n1", tag).strip() == sha
        members = {s.split(":", 1)[1] for (s,) in q(
            small_db, "SELECT src FROM edges WHERE dst=? AND type='part_of_release'", rid)}
        reachable = set(git(repo, "rev-list", sha).split())
        assert members <= reachable, rid
        assert sha in members
        checked += 1
    assert checked > 0


def test_owners_from_blame_and_history(small_db):
    store = GraphStore(small_db)
    owners = store.owners("src/markupsafe/__init__.py")
    repo = small_db.parent / "repo"
    total = len([l for l in git(repo, "blame", "--line-porcelain", "HEAD", "--", "src/markupsafe/__init__.py").splitlines()
                 if l.startswith("\t")])
    assert owners["blame_total_lines"] == total > 0
    assert owners["codeowners_file"] is None  # markupsafe has no CODEOWNERS file
    assert owners["ranked"]
    assert sum(b["lines"] for b in owners["blame"]) == total
    assert any(o["owner"] and "@" not in o["owner"] for o in owners["ranked"])


def test_codeowners_parser_on_real_requests_file(gh):
    import base64
    data = gh.get_json("/repos/psf/requests/contents/.github/CODEOWNERS")
    assert data, "psf/requests CODEOWNERS not found"
    rules = parse_codeowners(base64.b64decode(data["content"]).decode())
    by_pattern = {r["pattern"]: r["owners"] for r in rules}
    assert by_pattern["pyproject.toml"] == ["@nateprewitt", "@sigmavirus24"]
    assert match_rule(rules, "pyproject.toml")["owners"] == ["@nateprewitt", "@sigmavirus24"]
    m = match_rule(rules, ".github/workflows/ci.yml")
    assert m is not None and "@sigmavirus24" in m["owners"]
