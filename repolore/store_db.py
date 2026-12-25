"""SQLite schema and helpers shared by ingest, graph and retrieval.

One database per repository at `data/<owner>__<name>/repolore.db`.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS nodes (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  key TEXT,
  title TEXT,
  body TEXT,
  url TEXT,
  created_at TEXT,
  meta_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(type);
CREATE INDEX IF NOT EXISTS idx_nodes_type_key ON nodes(type, key);

CREATE TABLE IF NOT EXISTS edges (
  src TEXT NOT NULL,
  dst TEXT NOT NULL,
  type TEXT NOT NULL,
  meta_json TEXT,
  PRIMARY KEY (src, dst, type)
);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst, type);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src, type);
CREATE INDEX IF NOT EXISTS idx_edges_type ON edges(type);

-- Issue comments, PR conversation comments, PR reviews and PR review (inline) comments.
CREATE TABLE IF NOT EXISTS comments (
  id TEXT PRIMARY KEY,          -- e.g. comment:123, review:456, review_comment:789
  node_id TEXT NOT NULL,        -- the issue:/pr: the comment belongs to
  kind TEXT NOT NULL,           -- issue_comment | review | review_comment
  author TEXT,
  body TEXT,
  url TEXT,
  created_at TEXT,
  path TEXT,                    -- file path for inline review comments
  line INTEGER,
  meta_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_comments_node ON comments(node_id);

-- CODEOWNERS rules in file order (last match wins, GitHub semantics).
CREATE TABLE IF NOT EXISTS codeowners (
  idx INTEGER PRIMARY KEY,
  pattern TEXT NOT NULL,
  owners_json TEXT NOT NULL,
  source_path TEXT,
  lineno INTEGER
);

-- Commit author identity -> GitHub login (from the API), used to map blame emails to logins.
CREATE TABLE IF NOT EXISTS identities (
  email TEXT PRIMARY KEY,
  login TEXT,
  name TEXT
);

-- Retrieval chunks; rowid is the stable key shared with chunks_fts and the vector matrix.
CREATE TABLE IF NOT EXISTS chunks (
  rowid INTEGER PRIMARY KEY,
  chunk_id TEXT UNIQUE NOT NULL,
  node_id TEXT NOT NULL,
  type TEXT NOT NULL,
  source TEXT NOT NULL,         -- title | body | comment:<id>
  title TEXT,
  text TEXT NOT NULL,
  url TEXT,
  content_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_node ON chunks(node_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  title, text, tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
"""


def data_root() -> Path:
    return Path(os.environ.get("REPOLORE_DATA_DIR") or os.environ.get("REPOLORE_DATA") or "data")


def split_repo(repo: str) -> tuple[str, str]:
    r = repo.strip()
    for prefix in ("https://github.com/", "http://github.com/", "github.com/", "git@github.com:"):
        if r.startswith(prefix):
            r = r[len(prefix):]
    if r.endswith(".git"):
        r = r[:-4]
    r = r.strip("/")
    parts = r.split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError(f"repo must be 'owner/name', got {repo!r}")
    return parts[0], parts[1]


def repo_dir(repo: str) -> Path:
    owner, name = split_repo(repo)
    return data_root() / f"{owner}__{name}"


def db_path_for(repo: str) -> Path:
    return repo_dir(repo) / "repolore.db"


def connect(db_path: str | Path) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=60)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_node(conn: sqlite3.Connection, id: str, type: str, key: str | None, title: str | None,
                body: str | None, url: str | None, created_at: str | None, meta: dict[str, Any] | None) -> None:
    conn.execute(
        """INSERT INTO nodes(id, type, key, title, body, url, created_at, meta_json)
           VALUES (?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET type=excluded.type, key=excluded.key, title=excluded.title,
             body=excluded.body, url=excluded.url, created_at=excluded.created_at, meta_json=excluded.meta_json""",
        (id, type, key, title, body, url, created_at, json.dumps(meta or {}, sort_keys=True)),
    )


def ensure_node(conn: sqlite3.Connection, id: str, type: str, key: str | None, title: str | None = None,
                url: str | None = None, meta: dict[str, Any] | None = None) -> None:
    """Insert a placeholder node if missing (never overwrites an existing, richer node)."""
    conn.execute(
        """INSERT OR IGNORE INTO nodes(id, type, key, title, body, url, created_at, meta_json)
           VALUES (?,?,?,?,?,?,?,?)""",
        (id, type, key, title, None, url, None, json.dumps(meta or {}, sort_keys=True)),
    )


def upsert_edge(conn: sqlite3.Connection, src: str, dst: str, type: str, meta: dict[str, Any] | None = None) -> None:
    if meta:
        row = conn.execute("SELECT meta_json FROM edges WHERE src=? AND dst=? AND type=?", (src, dst, type)).fetchone()
        if row and row[0]:
            merged = json.loads(row[0])
            for k, v in meta.items():
                if k in merged and isinstance(merged[k], list) and isinstance(v, list):
                    merged[k] = merged[k] + [x for x in v if x not in merged[k]]
                else:
                    merged[k] = v
            meta = merged
    conn.execute(
        """INSERT INTO edges(src, dst, type, meta_json) VALUES (?,?,?,?)
           ON CONFLICT(src, dst, type) DO UPDATE SET meta_json=excluded.meta_json""",
        (src, dst, type, json.dumps(meta or {}, sort_keys=True)),
    )


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, value))


def row_to_node(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["meta"] = json.loads(d.pop("meta_json") or "{}")
    return d
