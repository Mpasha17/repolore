"""Sync a real GitHub repository (API + local git clone) into the RepoLore SQLite graph."""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Callable

from ..store_db import (
    connect, db_path_for, ensure_node, get_meta, repo_dir, set_meta, split_repo, upsert_edge, upsert_node,
)
from . import gitlocal
from .github import GitHubClient, GitHubError


@dataclass
class SyncStats:
    repo: str
    db_path: str
    clone_path: str
    since: str | None = None
    limit: int | None = None
    nodes: dict[str, int] = field(default_factory=dict)
    edges: dict[str, int] = field(default_factory=dict)
    comments: dict[str, int] = field(default_factory=dict)
    fetched: dict[str, int] = field(default_factory=dict)
    api_requests: int = 0
    elapsed_s: float = 0.0
    synced_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


ISSUE_FIELDS = """
number title body url state stateReason createdAt updatedAt closedAt
author { login __typename }
labels(first: 30) { nodes { name } }
comments(first: 100) {
  pageInfo { hasNextPage endCursor }
  nodes { databaseId body url createdAt updatedAt author { login __typename } }
}
"""

PR_FIELDS = """
number title body url state merged mergedAt createdAt updatedAt closedAt
mergeCommit { oid }
baseRefName headRefName
author { login __typename }
labels(first: 30) { nodes { name } }
closingIssuesReferences(first: 30) { nodes { number repository { nameWithOwner } } }
files(first: 100) { pageInfo { hasNextPage endCursor } nodes { path additions deletions } }
commits(last: 1) { nodes { commit { oid committedDate } } }
comments(first: 100) {
  pageInfo { hasNextPage endCursor }
  nodes { databaseId body url createdAt updatedAt author { login __typename } }
}
reviews(first: 100) {
  pageInfo { hasNextPage endCursor }
  nodes { databaseId body url state submittedAt author { login __typename } }
}
reviewThreads(first: 50) {
  pageInfo { hasNextPage endCursor }
  nodes {
    path line
    comments(first: 100) {
      pageInfo { hasNextPage }
      nodes { databaseId body url createdAt updatedAt path line originalLine author { login __typename } }
    }
  }
}
"""

Q_ISSUES = """
query($owner:String!, $name:String!, $cursor:String, $since:DateTime) {
  repository(owner:$owner, name:$name) {
    issues(first: 50, after: $cursor, filterBy: {since: $since}, orderBy: {field: UPDATED_AT, direction: DESC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes { %s }
    }
  }
}
""" % ISSUE_FIELDS

Q_PRS = """
query($owner:String!, $name:String!, $cursor:String) {
  repository(owner:$owner, name:$name) {
    pullRequests(first: 20, after: $cursor, orderBy: {field: UPDATED_AT, direction: DESC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes { %s }
    }
  }
}
""" % PR_FIELDS

Q_HISTORY = """
query($owner:String!, $name:String!, $cursor:String, $since:GitTimestamp) {
  repository(owner:$owner, name:$name) {
    defaultBranchRef {
      target {
        ... on Commit {
          history(first: 100, after: $cursor, since: $since) {
            pageInfo { hasNextPage endCursor }
            nodes {
              oid
              author { name email user { login } }
              committer { name email user { login } }
              associatedPullRequests(first: 5) { nodes { number } }
            }
          }
        }
      }
    }
  }
}
"""

Q_ISSUE_COMMENTS_MORE = """
query($owner:String!, $name:String!, $number:Int!, $cursor:String) {
  repository(owner:$owner, name:$name) {
    issueOrPullRequest(number:$number) {
      ... on Issue { comments(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor } nodes { databaseId body url createdAt updatedAt author { login __typename } } } }
      ... on PullRequest { comments(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor } nodes { databaseId body url createdAt updatedAt author { login __typename } } } }
    }
  }
}
"""

Q_REVIEWS_MORE = """
query($owner:String!, $name:String!, $number:Int!, $cursor:String) {
  repository(owner:$owner, name:$name) {
    pullRequest(number:$number) {
      reviews(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor } nodes { databaseId body url state submittedAt author { login __typename } } }
    }
  }
}
"""

Q_THREADS_MORE = """
query($owner:String!, $name:String!, $number:Int!, $cursor:String) {
  repository(owner:$owner, name:$name) {
    pullRequest(number:$number) {
      reviewThreads(first: 50, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes { path line comments(first: 100) { pageInfo { hasNextPage } nodes { databaseId body url createdAt updatedAt path line originalLine author { login __typename } } } }
      }
    }
  }
}
"""

Q_FILES_MORE = """
query($owner:String!, $name:String!, $number:Int!, $cursor:String) {
  repository(owner:$owner, name:$name) {
    pullRequest(number:$number) {
      files(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor } nodes { path additions deletions } }
    }
  }
}
"""

_KW = r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)"
RE_CLOSES = re.compile(r"\b" + _KW + r"\b[:\s]+(?:(?P<repo>[\w.-]+/[\w.-]+))?#(?P<num>\d+)", re.I)
RE_CLOSES_URL = re.compile(
    r"\b" + _KW + r"\b[:\s]+https?://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/issues/(?P<num>\d+)", re.I)
RE_REF = re.compile(r"(?<![\w/&])#(?P<num>\d+)\b")
RE_REF_URL = re.compile(r"https?://github\.com/(?P<owner>[\w.-]+)/(?P<name>[\w.-]+)/(?:issues|pull)/(?P<num>\d+)")
RE_GH_SHORT = re.compile(r"(?<![\w/])(?P<repo>[\w.-]+/[\w.-]+)#(?P<num>\d+)")
RE_REVERT_SHA = re.compile(r"[Tt]his reverts commit (?P<sha>[0-9a-f]{7,40})")
RE_REVERT_PR = re.compile(r"[Rr]everts? (?:[\w.-]+/[\w.-]+)?#(?P<num>\d+)")
RE_MERGE_PR = re.compile(r"^Merge pull request #(?P<num>\d+)", re.M)
RE_SQUASH_PR = re.compile(r"\(#(?P<num>\d+)\)\s*$")
RE_NOREPLY = re.compile(r"^(?:\d+\+)?(?P<login>[\w-]+(?:\[bot\])?)@users\.noreply\.github\.com$", re.I)


def _login(actor: dict | None) -> str | None:
    if not actor:
        return None
    login = actor.get("login")
    if login and actor.get("__typename") == "Bot" and not login.endswith("[bot]"):
        # GraphQL returns bot logins without the "[bot]" suffix REST uses.
        login = f"{login}[bot]"
    return login


def _iso_git_ts(since: str | None) -> str | None:
    if not since:
        return None
    s_ = since.strip()
    if len(s_) == 10:
        s_ += "T00:00:00Z"
    return s_


class _Sync:
    def __init__(self, repo: str, token: str | None, since: str | None, limit: int | None, verbose: bool,
                 build_index: bool):
        self.owner, self.name = split_repo(repo)
        self.repo = f"{self.owner}/{self.name}"
        self.since = since
        self.limit = limit
        self.build_index = build_index
        self.gh = GitHubClient(token, verbose=verbose)
        self.log: Callable[[str], None] = self.gh.log
        self.dir = repo_dir(self.repo)
        self.db_path = db_path_for(self.repo)
        self.clone_path = self.dir / "repo"
        self.conn = connect(self.db_path)
        self.fetched: dict[str, int] = {}
        self.base_url = f"https://github.com/{self.repo}"

    def person(self, login: str | None) -> str | None:
        if not login:
            return None
        pid = f"person:{login}"
        ensure_node(self.conn, pid, "person", login, login, f"https://github.com/{login.replace('[bot]', '')}")
        return pid

    def target_id(self, num: int) -> str | None:
        """Map a #number to issue:N or pr:N if that node exists in the graph."""
        for cand in (f"issue:{num}", f"pr:{num}"):
            if self.conn.execute("SELECT 1 FROM nodes WHERE id=?", (cand,)).fetchone():
                return cand
        return None

    def label(self, name: str) -> str:
        lid = f"label:{name}"
        ensure_node(self.conn, lid, "label", name, name, f"{self.base_url}/labels/{name}")
        return lid

    def repo_info(self) -> dict:
        info = self.gh.get_json(f"/repos/{self.repo}")
        if not info:
            raise GitHubError(f"repository {self.repo} not found on GitHub (or token lacks access)")
        return info

    def sync_labels(self) -> None:
        n = 0
        for lab in self.gh.paginate(f"/repos/{self.repo}/labels"):
            lid = f"label:{lab['name']}"
            upsert_node(self.conn, lid, "label", lab["name"], lab["name"], lab.get("description"),
                        f"{self.base_url}/labels/{lab['name']}", None,
                        {"color": lab.get("color"), "default": lab.get("default")})
            n += 1
        self.fetched["labels"] = n
        self.conn.commit()

    def _more_comments(self, number: int, cursor: str) -> list[dict]:
        out = []
        while cursor:
            d = self.gh.graphql(Q_ISSUE_COMMENTS_MORE, {"owner": self.owner, "name": self.name, "number": number, "cursor": cursor})
            c = d["repository"]["issueOrPullRequest"]["comments"]
            out += c["nodes"]
            cursor = c["pageInfo"]["endCursor"] if c["pageInfo"]["hasNextPage"] else None
        return out

    def _store_conversation_comments(self, node_id: str, number: int, comments: dict) -> int:
        nodes = list(comments["nodes"])
        if comments["pageInfo"]["hasNextPage"]:
            nodes += self._more_comments(number, comments["pageInfo"]["endCursor"])
        for c in nodes:
            if c is None:
                continue
            login = _login(c.get("author"))
            self.conn.execute(
                """INSERT INTO comments(id, node_id, kind, author, body, url, created_at, path, line, meta_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET body=excluded.body, author=excluded.author, meta_json=excluded.meta_json""",
                (f"comment:{c['databaseId']}", node_id, "issue_comment", login, c.get("body") or "", c.get("url"),
                 c.get("createdAt"), None, None, json.dumps({"updated_at": c.get("updatedAt")})),
            )
            self.person(login)
        return len(nodes)

    def sync_issues(self) -> list[dict]:
        cursor = None
        issues: list[dict] = []
        ncomments = 0
        while True:
            d = self.gh.graphql(Q_ISSUES, {"owner": self.owner, "name": self.name, "cursor": cursor,
                                           "since": _iso_git_ts(self.since)})
            conn_ = d["repository"]["issues"]
            for it in conn_["nodes"]:
                issues.append(it)
                if self.limit and len(issues) >= self.limit:
                    break
            if (self.limit and len(issues) >= self.limit) or not conn_["pageInfo"]["hasNextPage"]:
                break
            cursor = conn_["pageInfo"]["endCursor"]
        for it in issues:
            nid = f"issue:{it['number']}"
            login = _login(it.get("author"))
            labels = [l["name"] for l in it["labels"]["nodes"]]
            upsert_node(self.conn, nid, "issue", str(it["number"]), it["title"], it.get("body") or "", it["url"],
                        it["createdAt"], {"state": it["state"], "state_reason": it.get("stateReason"),
                                          "updated_at": it["updatedAt"], "closed_at": it.get("closedAt"),
                                          "author": login, "labels": labels})
            pid = self.person(login)
            if pid:
                upsert_edge(self.conn, pid, nid, "authored")
            for l in labels:
                upsert_edge(self.conn, nid, self.label(l), "labeled")
            ncomments += self._store_conversation_comments(nid, it["number"], it["comments"])
        self.fetched["issues"] = len(issues)
        self.fetched["issue_comments"] = ncomments
        self.conn.commit()
        self.log(f"issues: {len(issues)} ({ncomments} comments)")
        return issues

    def sync_pulls(self) -> list[dict]:
        cursor = None
        prs: list[dict] = []
        since_dt = _iso_git_ts(self.since)
        stop = False
        while not stop:
            d = self.gh.graphql(Q_PRS, {"owner": self.owner, "name": self.name, "cursor": cursor})
            conn_ = d["repository"]["pullRequests"]
            for pr in conn_["nodes"]:
                if since_dt and pr["updatedAt"] < since_dt:
                    stop = True
                    break
                prs.append(pr)
                if self.limit and len(prs) >= self.limit:
                    stop = True
                    break
            if not conn_["pageInfo"]["hasNextPage"]:
                break
            cursor = conn_["pageInfo"]["endCursor"]
        ncomments = nreviews = ninline = 0
        for pr in prs:
            nid = f"pr:{pr['number']}"
            login = _login(pr.get("author"))
            labels = [l["name"] for l in pr["labels"]["nodes"]]
            files = list(pr["files"]["nodes"] or [])
            fcur = pr["files"]["pageInfo"]["endCursor"] if pr["files"]["pageInfo"]["hasNextPage"] else None
            while fcur:
                fd = self.gh.graphql(Q_FILES_MORE, {"owner": self.owner, "name": self.name, "number": pr["number"], "cursor": fcur})
                fc = fd["repository"]["pullRequest"]["files"]
                files += fc["nodes"]
                fcur = fc["pageInfo"]["endCursor"] if fc["pageInfo"]["hasNextPage"] else None
            closing = [{"number": n["number"], "repo": n["repository"]["nameWithOwner"]}
                       for n in pr["closingIssuesReferences"]["nodes"]]
            last_commit = None
            if pr["commits"]["nodes"]:
                last_commit = pr["commits"]["nodes"][0]["commit"]
            upsert_node(self.conn, nid, "pr", str(pr["number"]), pr["title"], pr.get("body") or "", pr["url"],
                        pr["createdAt"], {"state": pr["state"], "merged": pr["merged"], "merged_at": pr.get("mergedAt"),
                                          "merge_commit": (pr.get("mergeCommit") or {}).get("oid"),
                                          "updated_at": pr["updatedAt"], "closed_at": pr.get("closedAt"),
                                          "author": login, "labels": labels, "base": pr.get("baseRefName"),
                                          "head": pr.get("headRefName"), "closing_issues": closing,
                                          "files": [f["path"] for f in files],
                                          "last_commit": last_commit["oid"] if last_commit else None})
            pid = self.person(login)
            if pid:
                upsert_edge(self.conn, pid, nid, "authored")
            for l in labels:
                upsert_edge(self.conn, nid, self.label(l), "labeled")
            for f in files:
                fid = f"file:{f['path']}"
                ensure_node(self.conn, fid, "file", f["path"], f["path"], f"{self.base_url}/blob/HEAD/{f['path']}")
                upsert_edge(self.conn, nid, fid, "touches", {"additions": f.get("additions"), "deletions": f.get("deletions")})
            for ci in closing:
                if ci["repo"].lower() == self.repo.lower():
                    iid = f"issue:{ci['number']}"
                    ensure_node(self.conn, iid, "issue", str(ci["number"]), None, f"{self.base_url}/issues/{ci['number']}")
                    upsert_edge(self.conn, nid, iid, "closes", {"sources": ["graphql:closingIssuesReferences"]})
            ncomments += self._store_conversation_comments(nid, pr["number"], pr["comments"])

            reviews = list(pr["reviews"]["nodes"])
            rcur = pr["reviews"]["pageInfo"]["endCursor"] if pr["reviews"]["pageInfo"]["hasNextPage"] else None
            while rcur:
                rd = self.gh.graphql(Q_REVIEWS_MORE, {"owner": self.owner, "name": self.name, "number": pr["number"], "cursor": rcur})
                rc = rd["repository"]["pullRequest"]["reviews"]
                reviews += rc["nodes"]
                rcur = rc["pageInfo"]["endCursor"] if rc["pageInfo"]["hasNextPage"] else None
            for rv in reviews:
                if rv is None:
                    continue
                rlogin = _login(rv.get("author"))
                self.conn.execute(
                    """INSERT INTO comments(id, node_id, kind, author, body, url, created_at, path, line, meta_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET body=excluded.body, author=excluded.author, meta_json=excluded.meta_json""",
                    (f"review:{rv['databaseId']}", nid, "review", rlogin, rv.get("body") or "", rv.get("url"),
                     rv.get("submittedAt"), None, None, json.dumps({"state": rv.get("state")})),
                )
                rpid = self.person(rlogin)
                if rpid:
                    upsert_edge(self.conn, rpid, nid, "reviewed", {"states": [rv.get("state")]})
                nreviews += 1

            threads = list(pr["reviewThreads"]["nodes"])
            tcur = pr["reviewThreads"]["pageInfo"]["endCursor"] if pr["reviewThreads"]["pageInfo"]["hasNextPage"] else None
            while tcur:
                td = self.gh.graphql(Q_THREADS_MORE, {"owner": self.owner, "name": self.name, "number": pr["number"], "cursor": tcur})
                tc = td["repository"]["pullRequest"]["reviewThreads"]
                threads += tc["nodes"]
                tcur = tc["pageInfo"]["endCursor"] if tc["pageInfo"]["hasNextPage"] else None
            for th in threads:
                for rc in th["comments"]["nodes"]:
                    if rc is None:
                        continue
                    clogin = _login(rc.get("author"))
                    path = rc.get("path") or th.get("path")
                    self.conn.execute(
                        """INSERT INTO comments(id, node_id, kind, author, body, url, created_at, path, line, meta_json)
                           VALUES (?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET body=excluded.body, author=excluded.author, meta_json=excluded.meta_json""",
                        (f"review_comment:{rc['databaseId']}", nid, "review_comment", clogin, rc.get("body") or "",
                         rc.get("url"), rc.get("createdAt"), path, rc.get("line") or rc.get("originalLine"),
                         json.dumps({"updated_at": rc.get("updatedAt")})),
                    )
                    cpid = self.person(clogin)
                    if cpid:
                        upsert_edge(self.conn, cpid, nid, "reviewed", {"inline": True})
                    if path:
                        fid = f"file:{path}"
                        ensure_node(self.conn, fid, "file", path, path, f"{self.base_url}/blob/HEAD/{path}")
                    ninline += 1
        self.fetched["pull_requests"] = len(prs)
        self.fetched["pr_conversation_comments"] = ncomments
        self.fetched["pr_reviews"] = nreviews
        self.fetched["pr_review_comments"] = ninline
        self.conn.commit()
        self.log(f"pull requests: {len(prs)} ({ncomments} comments, {nreviews} reviews, {ninline} review comments)")
        return prs

    def sync_commits(self) -> None:
        gitlocal.ensure_clone(f"https://github.com/{self.repo}.git", self.clone_path, log=self.log)
        commits = gitlocal.read_commits(self.clone_path, since=self.since, limit=self.limit)
        files = gitlocal.read_commit_files(self.clone_path, since=self.since, limit=self.limit)
        gh_meta: dict[str, dict] = {}
        cursor = None
        n = 0
        while True:
            d = self.gh.graphql(Q_HISTORY, {"owner": self.owner, "name": self.name, "cursor": cursor,
                                            "since": _iso_git_ts(self.since)})
            ref = d["repository"]["defaultBranchRef"]
            if not ref:
                break
            hist = ref["target"]["history"]
            for c in hist["nodes"]:
                gh_meta[c["oid"]] = c
                n += 1
                if self.limit and n >= self.limit:
                    break
            if (self.limit and n >= self.limit) or not hist["pageInfo"]["hasNextPage"]:
                break
            cursor = hist["pageInfo"]["endCursor"]
        nmod = 0
        for c in commits:
            sha = c["sha"]
            cid = f"commit:{sha}"
            gm = gh_meta.get(sha, {})
            alogin = ((gm.get("author") or {}).get("user") or {}).get("login")
            clogin = ((gm.get("committer") or {}).get("user") or {}).get("login")
            if not alogin:
                m = RE_NOREPLY.match(c["author_email"] or "")
                if m:
                    alogin = m.group("login")
            assoc = [p["number"] for p in ((gm.get("associatedPullRequests") or {}).get("nodes") or [])]
            message = c["subject"] + (("\n\n" + c["body"]) if c["body"] else "")
            cfiles = files.get(sha, [])
            upsert_node(self.conn, cid, "commit", sha, c["subject"], message, f"{self.base_url}/commit/{sha}",
                        c["author_date"], {"author_name": c["author_name"], "author_email": c["author_email"],
                                           "author_login": alogin, "committer_name": c["committer_name"],
                                           "committer_email": c["committer_email"], "committer_login": clogin,
                                           "commit_date": c["commit_date"], "parents": c["parents"],
                                           "associated_prs": assoc,
                                           "files": [f["path"] for f in cfiles]})
            if c["author_email"]:
                self.conn.execute(
                    """INSERT INTO identities(email, login, name) VALUES (?,?,?)
                       ON CONFLICT(email) DO UPDATE SET login=COALESCE(excluded.login, identities.login), name=excluded.name""",
                    (c["author_email"].lower(), alogin, c["author_name"]))
            pid = self.person(alogin)
            if pid:
                upsert_edge(self.conn, pid, cid, "authored")
            for f in cfiles:
                fid = f"file:{f['path']}"
                ensure_node(self.conn, fid, "file", f["path"], f["path"], f"{self.base_url}/blob/HEAD/{f['path']}")
                meta = {"status": f["status"]}
                if f.get("old_path"):
                    meta["old_path"] = f["old_path"]
                    ensure_node(self.conn, f"file:{f['old_path']}", "file", f["old_path"], f["old_path"],
                                f"{self.base_url}/blob/HEAD/{f['old_path']}")
                upsert_edge(self.conn, cid, fid, "modifies", meta)
                nmod += 1
        self.fetched["commits"] = len(commits)
        self.fetched["commit_file_changes"] = nmod
        self.conn.commit()
        self.log(f"commits: {len(commits)} ({nmod} file changes)")

    def sync_releases(self) -> None:
        n = 0
        for rel in self.gh.paginate(f"/repos/{self.repo}/releases"):
            rid = f"release:{rel['tag_name']}"
            upsert_node(self.conn, rid, "release", rel["tag_name"], rel.get("name") or rel["tag_name"],
                        rel.get("body") or "", rel["html_url"], rel.get("published_at") or rel.get("created_at"),
                        {"draft": rel.get("draft"), "prerelease": rel.get("prerelease"),
                         "target_commitish": rel.get("target_commitish"),
                         "author": (rel.get("author") or {}).get("login")})
            n += 1
        self.fetched["releases"] = n
        self.conn.commit()

    def sync_codeowners(self) -> None:
        self.conn.execute("DELETE FROM codeowners")
        found = None
        for path in ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS"):
            data = self.gh.get_json(f"/repos/{self.repo}/contents/{path}")
            if data and isinstance(data, dict) and data.get("content") is not None:
                found = (path, base64.b64decode(data["content"]).decode("utf-8", "replace"))
                break
        nrules = 0
        if found:
            from ..graph.codeowners import parse_codeowners
            rules = parse_codeowners(found[1])
            for i, r in enumerate(rules):
                self.conn.execute("INSERT INTO codeowners(idx, pattern, owners_json, source_path, lineno) VALUES (?,?,?,?,?)",
                                  (i, r["pattern"], json.dumps(r["owners"]), found[0], r["lineno"]))
                nrules += 1
        set_meta(self.conn, "codeowners_path", found[0] if found else "")
        self.fetched["codeowners_rules"] = nrules
        self.conn.commit()

    def link_references(self) -> None:
        """references / closes edges from #N mentions in bodies, comments and commit messages."""
        texts: list[tuple[str, str]] = []
        for row in self.conn.execute("SELECT id, type, title, body FROM nodes WHERE type IN ('issue','pr','commit','release')"):
            texts.append((row["id"], f"{row['title'] or ''}\n{row['body'] or ''}"))
        for row in self.conn.execute("SELECT id, node_id, body FROM comments"):
            texts.append((row["node_id"], row["body"] or ""))
        own = self.repo.lower()
        for src, text in texts:
            if not text or ("#" not in text and "github.com" not in text):
                continue
            closing: set[int] = set()
            for rx in (RE_CLOSES, RE_CLOSES_URL):
                for m in rx.finditer(text):
                    if m.group("repo") and m.group("repo").lower() != own:
                        continue
                    closing.add(int(m.group("num")))
            refs: set[int] = set()
            for m in RE_REF.finditer(text):
                refs.add(int(m.group("num")))
            for m in RE_REF_URL.finditer(text):
                if f"{m.group('owner')}/{m.group('name')}".lower() == own:
                    refs.add(int(m.group("num")))
            for m in RE_GH_SHORT.finditer(text):
                if m.group("repo").lower() == own:
                    refs.add(int(m.group("num")))
            for num in closing | refs:
                dst = self.target_id(num)
                if not dst or dst == src:
                    continue
                if num in closing and src.startswith("pr:") and dst.startswith("issue:"):
                    upsert_edge(self.conn, src, dst, "closes", {"sources": ["text"]})
                upsert_edge(self.conn, src, dst, "references", {"via": "text"})
        self.conn.commit()

    def link_commits_to_prs(self) -> None:
        """commit -> pr 'references' edges (meta role=belongs_to) from GitHub associatedPullRequests,
        merge commit SHAs and merge/squash commit message conventions."""
        merge_commits: dict[str, list[str]] = {}
        for row in self.conn.execute("SELECT id, meta_json FROM nodes WHERE type='pr'"):
            mc = json.loads(row["meta_json"] or "{}").get("merge_commit")
            if mc:
                merge_commits.setdefault(mc, []).append(row["id"])
        for row in self.conn.execute("SELECT id, key, title, meta_json FROM nodes WHERE type='commit'").fetchall():
            meta = json.loads(row["meta_json"] or "{}")
            links: dict[str, str] = {}
            for n in meta.get("associated_prs") or []:
                links[f"pr:{n}"] = "associated"
            for pid in merge_commits.get(row["key"], []):
                links[pid] = "merge_commit"
            m = RE_MERGE_PR.search(row["title"] or "")
            if m:
                links.setdefault(f"pr:{m.group('num')}", "merge_message")
            m = RE_SQUASH_PR.search(row["title"] or "")
            if m:
                links.setdefault(f"pr:{m.group('num')}", "squash_message")
            for pid, how in links.items():
                if self.conn.execute("SELECT 1 FROM nodes WHERE id=? AND type='pr'", (pid,)).fetchone():
                    upsert_edge(self.conn, row["id"], pid, "references", {"role": "belongs_to", "via": [how]})
        self.conn.commit()

    def link_reverts(self) -> None:
        for row in self.conn.execute("SELECT id, type, title, body FROM nodes WHERE type IN ('commit','pr')").fetchall():
            text = f"{row['title'] or ''}\n{row['body'] or ''}"
            for m in RE_REVERT_SHA.finditer(text):
                sha = m.group("sha")
                tgt = self.conn.execute("SELECT id FROM nodes WHERE type='commit' AND key LIKE ?", (sha + "%",)).fetchall()
                if len(tgt) == 1:
                    upsert_edge(self.conn, row["id"], tgt[0]["id"], "reverts")
            if (row["title"] or "").lower().startswith("revert"):
                for m in RE_REVERT_PR.finditer(text):
                    dst = self.target_id(int(m.group("num")))
                    if dst and dst != row["id"]:
                        upsert_edge(self.conn, row["id"], dst, "reverts")
        self.conn.commit()

    def link_releases(self) -> None:
        tags = gitlocal.list_tags(self.clone_path)
        rels = []
        for row in self.conn.execute("SELECT id, key, created_at FROM nodes WHERE type='release'").fetchall():
            sha = tags.get(row["key"])
            if sha:
                rels.append((row["created_at"] or "", row["id"], row["key"], sha))
        rels.sort()
        known = {r["key"] for r in self.conn.execute("SELECT key FROM nodes WHERE type='commit'")}
        prev_sha = None
        for _, rid, tag, sha in rels:
            if sha in known:
                upsert_edge(self.conn, rid, f"commit:{sha}", "references", {"role": "tagged_commit"})
            for c in gitlocal.rev_list(self.clone_path, sha, prev_sha):
                if c in known:
                    upsert_edge(self.conn, f"commit:{c}", rid, "part_of_release")
            prev_sha = sha
        self.conn.commit()

    def fill_placeholders(self) -> None:
        """Fill issue/PR nodes that were only created as placeholders (linked from a PR but outside a
        --limit/--since window)."""
        rows = self.conn.execute(
            "SELECT id, type, key FROM nodes WHERE type IN ('issue','pr') AND title IS NULL").fetchall()
        for row in rows:
            num = int(row["key"])
            if row["type"] == "issue":
                d = self.gh.graphql(
                    "query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){issue(number:$number){%s}}}" % ISSUE_FIELDS,
                    {"owner": self.owner, "name": self.name, "number": num})
                it = d["repository"]["issue"]
                if not it:
                    continue
                nid = row["id"]
                login = _login(it.get("author"))
                labels = [l["name"] for l in it["labels"]["nodes"]]
                upsert_node(self.conn, nid, "issue", str(num), it["title"], it.get("body") or "", it["url"], it["createdAt"],
                            {"state": it["state"], "state_reason": it.get("stateReason"), "updated_at": it["updatedAt"],
                             "closed_at": it.get("closedAt"), "author": login, "labels": labels})
                pid = self.person(login)
                if pid:
                    upsert_edge(self.conn, pid, nid, "authored")
                for l in labels:
                    upsert_edge(self.conn, nid, self.label(l), "labeled")
                self._store_conversation_comments(nid, num, it["comments"])
            else:
                pr = self.gh.get_json(f"/repos/{self.repo}/pulls/{num}")
                if pr:
                    upsert_node(self.conn, row["id"], "pr", str(num), pr["title"], pr.get("body") or "", pr["html_url"],
                                pr["created_at"], {"state": pr["state"].upper(), "merged": bool(pr.get("merged_at")),
                                                   "merged_at": pr.get("merged_at"), "merge_commit": pr.get("merge_commit_sha"),
                                                   "author": (pr.get("user") or {}).get("login")})
        self.fetched["placeholders_filled"] = len(rows)
        self.conn.commit()

    def run(self) -> SyncStats:
        t0 = time.time()
        started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        info = self.repo_info()
        set_meta(self.conn, "repo", self.repo)
        set_meta(self.conn, "default_branch", info.get("default_branch") or "main")
        self.sync_labels()
        self.sync_issues()
        self.sync_pulls()
        self.sync_commits()
        self.sync_releases()
        self.sync_codeowners()
        self.fill_placeholders()
        self.link_references()
        self.link_commits_to_prs()
        self.link_reverts()
        self.link_releases()
        if self.build_index:
            from ..retrieval.retriever import build_index
            self.fetched["chunks"] = build_index(self.conn, self.db_path, log=self.log)
        stats = SyncStats(repo=self.repo, db_path=str(self.db_path), clone_path=str(self.clone_path),
                          since=self.since, limit=self.limit)
        stats.nodes = {r[0]: r[1] for r in self.conn.execute("SELECT type, COUNT(*) FROM nodes GROUP BY type")}
        stats.edges = {r[0]: r[1] for r in self.conn.execute("SELECT type, COUNT(*) FROM edges GROUP BY type")}
        stats.comments = {r[0]: r[1] for r in self.conn.execute("SELECT kind, COUNT(*) FROM comments GROUP BY kind")}
        stats.fetched = self.fetched
        stats.api_requests = self.gh.requests
        stats.elapsed_s = round(time.time() - t0, 1)
        stats.synced_at = started
        set_meta(self.conn, "last_sync_started", started)
        set_meta(self.conn, "last_sync_stats", json.dumps(stats.to_dict()))
        self.conn.commit()
        self.conn.close()
        self.gh.close()
        return stats


def sync(repo: str, token: str | None, since: str | None = None, limit: int | None = None,
         verbose: bool = True, build_index: bool = True) -> SyncStats:
    """Pull REAL data for ``repo`` ('owner/name') from the GitHub API and a local git clone into
    ``data/<owner>__<name>/repolore.db``.

    since: ISO date/datetime; only issues/PRs updated (and commits committed) since then are re-fetched.
    limit: cap on the number of issues, pull requests and commits (each, most recently updated first).
    token: GitHub token; if None, GITHUB_TOKEN/GH_TOKEN or the local ``gh`` login is used. Without any token
    GitHub allows only 60 requests/hour, which is not enough for a full sync.
    """
    return _Sync(repo, token, since, limit, verbose, build_index).run()
