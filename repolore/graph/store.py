"""GraphStore: read API over the RepoLore SQLite graph."""
from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ..store_db import connect, get_meta, row_to_node
from ..ingest import gitlocal
from .codeowners import match_rule

DIRECTIONS = ("both", "out", "in")


class GraphStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        if not self.db_path.exists():
            raise FileNotFoundError(f"RepoLore database not found: {self.db_path}. Run a sync first.")
        self.conn = connect(self.db_path)
        self.clone_path = self.db_path.parent / "repo"

    # -- basics --------------------------------------------------------------------
    @property
    def repo(self) -> str | None:
        return get_meta(self.conn, "repo")

    def get_node(self, id: str) -> dict[str, Any] | None:
        """Return the node dict (id, type, key, title, body, url, created_at, meta) or None.
        Also accepts a bare number ('123' -> issue:123 or pr:123) and a commit sha prefix."""
        row = self.conn.execute("SELECT * FROM nodes WHERE id=?", (id,)).fetchone()
        if row is None and id.isdigit():
            for cand in (f"issue:{id}", f"pr:{id}"):
                row = self.conn.execute("SELECT * FROM nodes WHERE id=?", (cand,)).fetchone()
                if row:
                    break
        if row is None and len(id) >= 6 and all(ch in "0123456789abcdef" for ch in id.lower()):
            rows = self.conn.execute("SELECT * FROM nodes WHERE type='commit' AND key LIKE ?", (id.lower() + "%",)).fetchall()
            if len(rows) == 1:
                row = rows[0]
        node = row_to_node(row)
        if node is not None and node["type"] in ("issue", "pr"):
            node["comments"] = self.comments(node["id"])
        return node

    def comments(self, node_id: str) -> list[dict[str, Any]]:
        out = []
        for r in self.conn.execute("SELECT * FROM comments WHERE node_id=? ORDER BY created_at", (node_id,)):
            d = dict(r)
            d["meta"] = json.loads(d.pop("meta_json") or "{}")
            out.append(d)
        return out

    def nodes_by_type(self, type: str) -> list[dict[str, Any]]:
        return [row_to_node(r) for r in self.conn.execute(
            "SELECT * FROM nodes WHERE type=? ORDER BY created_at DESC, id", (type,))]

    def neighbors(self, id: str, edge_types: list[str] | None = None, direction: str = "both") -> list[dict[str, Any]]:
        """Adjacent nodes. Each item: {node, edge_type, direction ('out': id->node, 'in': node->id), edge_meta}."""
        if direction not in DIRECTIONS:
            raise ValueError(f"direction must be one of {DIRECTIONS}")
        node = self.get_node(id)
        if node is None:
            return []
        id = node["id"]
        res = []
        clauses = []
        if direction in ("out", "both"):
            clauses.append(("out", "src", "dst"))
        if direction in ("in", "both"):
            clauses.append(("in", "dst", "src"))
        for dirn, me, other in clauses:
            sql = f"SELECT e.{other} AS oid, e.type AS etype, e.meta_json FROM edges e WHERE e.{me}=?"
            params: list[Any] = [id]
            if edge_types:
                sql += f" AND e.type IN ({','.join('?' * len(edge_types))})"
                params += list(edge_types)
            for r in self.conn.execute(sql, params):
                n = row_to_node(self.conn.execute("SELECT * FROM nodes WHERE id=?", (r["oid"],)).fetchone())
                if n is None:
                    continue
                res.append({"node": n, "edge_type": r["etype"], "direction": dirn,
                            "edge_meta": json.loads(r["meta_json"] or "{}")})
        return res

    # -- helpers -------------------------------------------------------------------
    def _prs_for_commit(self, commit_id: str) -> list[str]:
        return [r[0] for r in self.conn.execute(
            """SELECT dst FROM edges WHERE src=? AND type='references'
               AND dst LIKE 'pr:%' AND json_extract(meta_json, '$.role')='belongs_to'""", (commit_id,))]

    def _issues_closed_by(self, pr_id: str) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT dst FROM edges WHERE src=? AND type='closes'", (pr_id,))]

    def _login_for_email(self, email: str | None, name: str | None = None) -> str | None:
        if email:
            row = self.conn.execute("SELECT login FROM identities WHERE email=?", (email.lower(),)).fetchone()
            if row and row[0]:
                return row[0]
            import re
            m = re.match(r"^(?:\d+\+)?([\w-]+(?:\[bot\])?)@users\.noreply\.github\.com$", email, re.I)
            if m:
                return m.group(1)
        if name:
            rows = self.conn.execute("SELECT DISTINCT login FROM identities WHERE name=? AND login IS NOT NULL", (name,)).fetchall()
            if len(rows) == 1:
                return rows[0][0]
        return None

    # -- file history --------------------------------------------------------------
    def file_history(self, path: str) -> dict[str, Any]:
        """Commits that modified `path` (newest first) with the PRs behind them and the issues those PRs close."""
        path = path.lstrip("/")
        fid = f"file:{path}"
        rows = self.conn.execute(
            """SELECT n.*, e.meta_json AS edge_meta FROM edges e JOIN nodes n ON n.id=e.src
               WHERE e.dst=? AND e.type='modifies' AND n.type='commit'""", (fid,)).fetchall()
        commits = []
        seen = set()
        for r in rows:
            node = row_to_node(r)
            seen.add(node["id"])
            commits.append((node, json.loads(r["edge_meta"] or "{}")))
        # follow renames: include commits that touched earlier names of this file
        if self.clone_path.exists():
            for c in gitlocal.file_log(self.clone_path, path, follow=True):
                cid = f"commit:{c['sha']}"
                if cid in seen:
                    continue
                node = row_to_node(self.conn.execute("SELECT * FROM nodes WHERE id=?", (cid,)).fetchone())
                if node:
                    seen.add(cid)
                    commits.append((node, {"status": "via_rename"}))
        commits.sort(key=lambda t: (t[0]["meta"].get("commit_date") or t[0]["created_at"] or ""), reverse=True)
        out = []
        prs_all: dict[str, dict] = {}
        issues_all: dict[str, dict] = {}
        for node, emeta in commits:
            prs = []
            for pid in self._prs_for_commit(node["id"]):
                p = row_to_node(self.conn.execute("SELECT * FROM nodes WHERE id=?", (pid,)).fetchone())
                if not p:
                    continue
                issues = []
                for iid in self._issues_closed_by(pid):
                    i = row_to_node(self.conn.execute("SELECT * FROM nodes WHERE id=?", (iid,)).fetchone())
                    if i:
                        issues.append({"id": i["id"], "title": i["title"], "url": i["url"]})
                        issues_all[i["id"]] = issues[-1]
                entry = {"id": p["id"], "title": p["title"], "url": p["url"], "merged": p["meta"].get("merged"),
                         "author": p["meta"].get("author"), "closes": issues}
                prs.append(entry)
                prs_all[p["id"]] = entry
            out.append({
                "id": node["id"], "sha": node["key"], "title": node["title"], "url": node["url"],
                "date": node["meta"].get("commit_date") or node["created_at"],
                "author": node["meta"].get("author_login") or node["meta"].get("author_name"),
                "status": emeta.get("status"), "prs": prs,
            })
        prs_touching = [dict(id=r["id"], title=r["title"], url=r["url"]) for r in self.conn.execute(
            "SELECT n.id, n.title, n.url FROM edges e JOIN nodes n ON n.id=e.src WHERE e.dst=? AND e.type='touches' ORDER BY n.created_at DESC",
            (fid,))]
        return {"path": path, "exists": bool(out) or self.conn.execute("SELECT 1 FROM nodes WHERE id=?", (fid,)).fetchone() is not None,
                "commits": out, "prs": list(prs_all.values()), "issues": list(issues_all.values()),
                "prs_touching": prs_touching}

    # -- blame ---------------------------------------------------------------------
    def blame(self, path: str, start: int | None = None, end: int | None = None, ref: str = "HEAD") -> list[dict[str, Any]]:
        """Real `git blame` on the local clone, with author emails mapped to GitHub logins."""
        if not self.clone_path.exists():
            raise FileNotFoundError(f"local clone missing: {self.clone_path}")
        lines = gitlocal.blame_lines(self.clone_path, path.lstrip("/"), start, end, ref)
        for l in lines:
            l["login"] = self._login_for_email(l.get("email"), l.get("author"))
            l["commit"] = f"commit:{l['sha']}"
        return lines

    def read_file(self, path: str, ref: str = "HEAD") -> str:
        return gitlocal.show_file(self.clone_path, path.lstrip("/"), ref)

    # -- owners --------------------------------------------------------------------
    def owners(self, path: str) -> dict[str, Any]:
        """Who owns `path`: CODEOWNERS rule (if the repo has one), git blame line counts and commit counts,
        combined into a ranking."""
        path = path.lstrip("/")
        rules = [{"pattern": r["pattern"], "owners": json.loads(r["owners_json"]), "source_path": r["source_path"],
                  "lineno": r["lineno"]} for r in self.conn.execute("SELECT * FROM codeowners ORDER BY idx")]
        rule = match_rule(rules, path) if rules else None
        codeowners = [o.lstrip("@") for o in rule["owners"]] if rule else []

        blame_counts: Counter = Counter()
        blame_total = 0
        blame_error = None
        try:
            for l in self.blame(path):
                who = l.get("login") or l.get("email") or l.get("author")
                blame_counts[who] += 1
                blame_total += 1
        except Exception as exc:  # file deleted at HEAD etc.
            blame_error = str(exc)[:300]

        commit_counts: Counter = Counter()
        hist = self.file_history(path)
        for c in hist["commits"]:
            node = self.conn.execute("SELECT meta_json FROM nodes WHERE id=?", (c["id"],)).fetchone()
            meta = json.loads(node[0] or "{}") if node else {}
            who = meta.get("author_login") or self._login_for_email(meta.get("author_email"), meta.get("author_name")) \
                or meta.get("author_email")
            commit_counts[who] += 1
        ncommits = sum(commit_counts.values())

        scores: dict[str, float] = defaultdict(float)
        for who, n in blame_counts.items():
            scores[who] += 0.6 * n / max(1, blame_total)
        for who, n in commit_counts.items():
            scores[who] += 0.4 * n / max(1, ncommits)
        for who in codeowners:
            scores[who] += 1.0
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], str(kv[0])))
        return {
            "path": path,
            "codeowners_file": get_meta(self.conn, "codeowners_path") or None,
            "codeowners_rule": rule,
            "codeowners": codeowners,
            "blame": [{"owner": w, "lines": n, "share": round(n / max(1, blame_total), 4)} for w, n in blame_counts.most_common()],
            "blame_total_lines": blame_total,
            "blame_error": blame_error,
            "commits": [{"owner": w, "commits": n} for w, n in commit_counts.most_common()],
            "ranked": [{"owner": w, "score": round(s, 4), "codeowner": w in codeowners,
                        "blame_lines": blame_counts.get(w, 0), "commits": commit_counts.get(w, 0)} for w, s in ranked],
        }

    def stats(self) -> dict[str, Any]:
        return {
            "nodes": {r[0]: r[1] for r in self.conn.execute("SELECT type, COUNT(*) FROM nodes GROUP BY type")},
            "edges": {r[0]: r[1] for r in self.conn.execute("SELECT type, COUNT(*) FROM edges GROUP BY type")},
            "comments": {r[0]: r[1] for r in self.conn.execute("SELECT kind, COUNT(*) FROM comments GROUP BY kind")},
        }

    def close(self) -> None:
        self.conn.close()
