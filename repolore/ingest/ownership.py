"""Code-ownership documents built from real git blame and commit history.

For every file present at HEAD, compute who wrote the lines currently in the file (git blame,
authors mapped to GitHub logins) and who committed to it (git log --follow). The result is stored
as the body of the file node, linked with person --owns--> file edges, and indexed as a
retrieval chunk, so plain RAG variants can answer "who wrote most of this file" questions.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from ..graph.store import GraphStore
from ..store_db import upsert_edge
from . import gitlocal

TOP = 5


def _who(owner) -> str:
    return str(owner) if owner else "unknown"


def ownership_text(repo: str, path: str, info: dict, head: str) -> str:
    total = info.get("blame_total_lines") or 0
    blame = info.get("blame") or []
    commits = info.get("commits") or []
    ncommits = sum(c["commits"] for c in commits)
    lines = [f"Code ownership of file {path} in {repo} (git blame at commit {head[:10]} on the default branch)."]
    if blame:
        top = blame[0]
        share = round(100 * top["lines"] / max(1, total))
        lines.append(
            f"The GitHub user who wrote the largest share of the lines currently in {path} is {_who(top['owner'])} "
            f"({top['lines']} of {total} lines, {share}%).")
        lines.append("Lines currently in the file by author (git blame): " + "; ".join(
            f"{_who(b['owner'])} (person:{_who(b['owner'])}) {b['lines']} of {total} lines, {round(100 * b['share'])}%"
            for b in blame[:TOP]) + ".")
    elif info.get("blame_error"):
        lines.append(f"git blame unavailable: {info['blame_error']}")
    if commits:
        lines.append(f"Commits touching {path} by author ({ncommits} commits): " + "; ".join(
            f"{_who(c['owner'])} (person:{_who(c['owner'])}) {c['commits']} commits" for c in commits[:TOP]) + ".")
    if info.get("codeowners"):
        lines.append("CODEOWNERS: " + ", ".join(info["codeowners"]) + ".")
    return "\n".join(lines)


def build_ownership(db_path: str | Path, log=print) -> int:
    """Write ownership text into file nodes and person --owns--> file edges. Returns files covered."""
    db_path = Path(db_path)
    store = GraphStore(db_path)
    conn: sqlite3.Connection = store.conn
    repo = store.repo or db_path.parent.name.replace("__", "/")
    head = gitlocal.git(store.clone_path, "rev-parse", "HEAD").strip()
    at_head = set(gitlocal.git(store.clone_path, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
    conn.execute("DELETE FROM edges WHERE type='owns'")
    n = 0
    for row in conn.execute("SELECT id, key FROM nodes WHERE type='file'").fetchall():
        path = row["key"]
        if path not in at_head:
            continue
        info = store.owners(path)
        if not info.get("blame") and not info.get("commits"):
            continue
        text = ownership_text(repo, path, info, head)
        meta = {"ownership": {
            "head": head,
            "blame_total_lines": info.get("blame_total_lines"),
            "top_blame": [{"owner": b["owner"], "lines": b["lines"]} for b in (info.get("blame") or [])[:TOP]],
        }}
        conn.execute("UPDATE nodes SET body=?, meta_json=? WHERE id=?", (text, json.dumps(meta, sort_keys=True), row["id"]))
        total = info.get("blame_total_lines") or 0
        for rank, b in enumerate((info.get("blame") or [])[:TOP], 1):
            pid = f"person:{_who(b['owner'])}"
            if conn.execute("SELECT 1 FROM nodes WHERE id=?", (pid,)).fetchone():
                upsert_edge(conn, pid, row["id"], "owns",
                            {"blame_lines": b["lines"], "blame_total_lines": total, "rank": rank})
        n += 1
    conn.commit()
    store.close()
    log(f"ownership: {n} files")
    return n
