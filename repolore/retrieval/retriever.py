"""Hybrid retrieval: SQLite FTS5 BM25 + local dense embeddings (fastembed), fused with RRF, plus graph expansion."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, TypedDict

import numpy as np

from ..store_db import connect, get_meta, row_to_node, set_meta

EMBED_MODEL = os.environ.get("REPOLORE_EMBED_MODEL", "BAAI/bge-small-en-v1.5")
RRF_K = 60
CHUNK_CHARS = 1500
CHUNK_OVERLAP = 200

_model = None


class Hit(TypedDict):
    id: str
    type: str
    title: str | None
    snippet: str
    url: str | None
    score: float


def get_model():
    """Load the real local embedding model once (downloaded from Hugging Face on first use)."""
    global _model
    if _model is None:
        from fastembed import TextEmbedding
        cache = os.environ.get("REPOLORE_MODEL_CACHE") or str(Path.home() / ".cache" / "repolore" / "fastembed")
        _model = TextEmbedding(model_name=EMBED_MODEL, cache_dir=cache)
    return _model


def embed(texts: list[str], batch_size: int = 64) -> np.ndarray:
    if not texts:
        return np.zeros((0, 384), dtype=np.float32)
    model = get_model()
    vecs = np.array(list(model.embed(texts, batch_size=batch_size)), dtype=np.float32)
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return vecs / norms


# --------------------------------------------------------------------------------------
# Chunking
# --------------------------------------------------------------------------------------

def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    paras = re.split(r"\n\s*\n", text)
    chunks: list[str] = []
    cur = ""
    for p in paras:
        p = p.strip()
        if not p:
            continue
        while len(p) > size:  # very long paragraph: split on lines, then hard split
            if cur:
                chunks.append(cur)
                cur = ""
            cut = p.rfind("\n", 0, size)
            if cut < size // 2:
                cut = p.rfind(" ", 0, size)
            if cut < size // 2:
                cut = size
            chunks.append(p[:cut].strip())
            p = p[max(cut - overlap, 1):].strip() if cut < len(p) else ""
        if not p:
            continue
        if len(cur) + len(p) + 2 <= size:
            cur = f"{cur}\n\n{p}" if cur else p
        else:
            if cur:
                chunks.append(cur)
            cur = p
    if cur:
        chunks.append(cur)
    return chunks


def _hash(*parts: str) -> str:
    h = hashlib.sha1()
    for p in parts:
        h.update((p or "").encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def build_index(conn: sqlite3.Connection, db_path: str | Path, log=print, embed_vectors: bool = True) -> int:
    """(Re)build chunks + FTS5 + dense vectors incrementally: unchanged chunks keep their embeddings."""
    db_path = Path(db_path)
    desired: dict[str, dict] = {}

    def add(chunk_id: str, node_id: str, type_: str, source: str, title: str | None, text: str, url: str | None):
        text = (text or "").strip()
        if not text:
            return
        desired[chunk_id] = {"chunk_id": chunk_id, "node_id": node_id, "type": type_, "source": source,
                             "title": title, "text": text, "url": url, "content_hash": _hash(title or "", text)}

    for n in conn.execute("SELECT id, type, key, title, body, url, meta_json FROM nodes").fetchall():
        title = n["title"] or n["key"] or n["id"]
        if n["type"] == "file":
            add(f"{n['id']}#path", n["id"], "file", "title", n["key"], n["key"], n["url"])
            if n["body"]:
                # Code-ownership document (git blame + commit history), see ingest/ownership.py.
                add(f"{n['id']}#ownership", n["id"], "file", "ownership", f"Code ownership of {n['key']}",
                    n["body"], n["url"])
            continue
        if n["type"] == "person":
            continue
        if n["type"] == "label":
            add(f"{n['id']}#label", n["id"], "label", "title", title, f"label {title}: {n['body'] or ''}", n["url"])
            continue
        prefix = {"issue": "Issue", "pr": "Pull request", "commit": "Commit", "release": "Release"}.get(n["type"], n["type"])
        head = f"{prefix} {n['key'] if n['type'] in ('issue', 'pr') else (n['key'] or '')[:10]}: {title}"
        body = n["body"] or ""
        if n["type"] == "commit":
            add(f"{n['id']}#0", n["id"], "commit", "body", title, body or title, n["url"])
            continue
        pieces = chunk_text(body)
        if not pieces:
            add(f"{n['id']}#0", n["id"], n["type"], "title", title, head, n["url"])
        for i, piece in enumerate(pieces):
            add(f"{n['id']}#{i}", n["id"], n["type"], "body", title, f"{head}\n\n{piece}", n["url"])

    titles = {r["id"]: (r["title"], r["type"], r["key"]) for r in conn.execute("SELECT id, title, type, key FROM nodes")}
    for c in conn.execute("SELECT id, node_id, kind, author, body, url, path, line FROM comments").fetchall():
        body = (c["body"] or "").strip()
        if len(body) < 3:
            continue  # empty approvals etc.
        ptitle, ptype, pkey = titles.get(c["node_id"], (None, None, None))
        kind = {"issue_comment": "Comment", "review": "Review", "review_comment": "Review comment"}[c["kind"]]
        where = f" on {c['path']}" + (f":{c['line']}" if c["line"] else "") if c["path"] else ""
        head = f"{kind} by {c['author'] or 'unknown'}{where} on {c['node_id']} ({ptitle or ''})"
        for i, piece in enumerate(chunk_text(body)):
            add(f"{c['node_id']}#{c['id']}#{i}", c["node_id"], ptype or "issue", f"comment:{c['id']}", ptitle,
                f"{head}\n\n{piece}", c["url"])

    existing = {r["chunk_id"]: dict(r) for r in conn.execute("SELECT rowid, chunk_id, content_hash FROM chunks")}
    removed = [cid for cid in existing if cid not in desired]
    for cid in removed:
        rowid = existing[cid]["rowid"]
        conn.execute("DELETE FROM chunks WHERE rowid=?", (rowid,))
        conn.execute("DELETE FROM chunks_fts WHERE rowid=?", (rowid,))
    changed = 0
    for cid, d in desired.items():
        old = existing.get(cid)
        if old and old["content_hash"] == d["content_hash"]:
            continue
        if old:
            conn.execute("DELETE FROM chunks WHERE rowid=?", (old["rowid"],))
            conn.execute("DELETE FROM chunks_fts WHERE rowid=?", (old["rowid"],))
        cur = conn.execute(
            "INSERT INTO chunks(chunk_id, node_id, type, source, title, text, url, content_hash) VALUES (?,?,?,?,?,?,?,?)",
            (d["chunk_id"], d["node_id"], d["type"], d["source"], d["title"], d["text"], d["url"], d["content_hash"]))
        conn.execute("INSERT INTO chunks_fts(rowid, title, text) VALUES (?,?,?)", (cur.lastrowid, d["title"] or "", d["text"]))
        changed += 1
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    log(f"chunks: {total} ({changed} new/changed, {len(removed)} removed)")
    if embed_vectors:
        _update_vectors(conn, db_path, log)
    return total


def _vectors_path(db_path: Path) -> Path:
    return db_path.parent / "vectors.npz"


def _partial_vectors_path(db_path: Path) -> Path:
    return db_path.parent / "vectors.partial.npz"


def _save_vectors(path: Path, ids: list[str], hashes: list[str], mat: np.ndarray) -> None:
    tmp = path.with_name(path.name + ".tmp.npz")
    np.savez(tmp, chunk_ids=np.array(ids), hashes=np.array(hashes), vectors=mat, model=np.array(EMBED_MODEL))
    tmp.replace(path)


def _update_vectors(conn: sqlite3.Connection, db_path: Path, log=print) -> None:
    vp = _vectors_path(db_path)
    old_ids: list[str] = []
    old_hashes: list[str] = []
    old_vecs = None
    model_used = None
    reuse: dict[str, tuple[str, np.ndarray]] = {}
    # vectors.npz is the finished index; vectors.partial.npz holds checkpoints of an interrupted run.
    for src in (vp, _partial_vectors_path(db_path)):
        if not src.exists():
            continue
        try:
            z = np.load(src, allow_pickle=False)
        except Exception as exc:  # truncated checkpoint: ignore it, recompute
            log(f"ignoring unreadable {src.name}: {exc}")
            continue
        model_used = str(z["model"]) if "model" in z else None
        if model_used != EMBED_MODEL:
            continue
        # NpzFile.__getitem__ re-reads and decompresses the whole array on every access,
        # so read each array once instead of once per chunk (which used gigabytes of RAM).
        src_ids, src_hashes, src_vecs = z["chunk_ids"], z["hashes"], z["vectors"]
        for i, cid in enumerate(src_ids):
            reuse.setdefault(str(cid), (str(src_hashes[i]), src_vecs[i]))
    rows = conn.execute("SELECT chunk_id, content_hash, text FROM chunks ORDER BY rowid").fetchall()
    ids, hashes, vecs, todo_idx, todo_txt = [], [], [], [], []
    for r in rows:
        ids.append(r["chunk_id"])
        hashes.append(r["content_hash"])
        hit = reuse.get(r["chunk_id"])
        if hit and hit[0] == r["content_hash"]:
            vecs.append(hit[1])
        else:
            vecs.append(None)
            todo_idx.append(len(vecs) - 1)
            todo_txt.append(r["text"])
    if todo_txt:
        log(f"embedding {len(todo_txt)} chunks with {EMBED_MODEL} (local CPU)")
        # Embed in slices and checkpoint after each slice so an interrupted run resumes
        # from the last checkpoint instead of re-embedding everything.
        step = int(os.environ.get("REPOLORE_EMBED_CHECKPOINT", "512"))
        partial = _partial_vectors_path(db_path)
        for start in range(0, len(todo_txt), step):
            part = embed(todo_txt[start:start + step])
            for j, v in enumerate(part):
                vecs[todo_idx[start + j]] = v
            done = min(start + step, len(todo_txt))
            if done < len(todo_txt):
                have = [i for i, v in enumerate(vecs) if v is not None]
                _save_vectors(partial, [ids[i] for i in have], [hashes[i] for i in have],
                              np.vstack([np.asarray(vecs[i], dtype=np.float32) for i in have]))
                log(f"embedded {done}/{len(todo_txt)} chunks (checkpoint saved)")
    dim = len(vecs[0]) if vecs else 384
    mat = np.vstack([np.asarray(v, dtype=np.float32) for v in vecs]) if vecs else np.zeros((0, dim), dtype=np.float32)
    _save_vectors(vp, ids, hashes, mat)
    _partial_vectors_path(db_path).unlink(missing_ok=True)
    set_meta(conn, "embed_model", EMBED_MODEL)
    conn.commit()


# --------------------------------------------------------------------------------------
# Search
# --------------------------------------------------------------------------------------

_TOKEN = re.compile(r"[A-Za-z0-9_]+")
_STOP = set("""a an the and or of to in on for with is are was were be been by at as it its this that these those
from why how what who which when where do does did can could should would will not no yes into than then there
their them they we you i me my our your he she his her about after before over under again more most other some
such only own same so too very just also any all each""".split())


def _fts_query(query: str) -> str | None:
    toks = [t for t in _TOKEN.findall(query)]
    terms = []
    for t in toks:
        if t.lower() in _STOP or len(t) < 2:
            continue
        if t not in terms:
            terms.append(t)
    if not terms:
        terms = toks
    if not terms:
        return None
    return " OR ".join(f'"{t}"' for t in terms)


def _snippet(text: str, query: str, width: int = 320) -> str:
    terms = [t.lower() for t in _TOKEN.findall(query) if t.lower() not in _STOP and len(t) > 1]
    low = text.lower()
    pos = -1
    for t in terms:
        p = low.find(t)
        if p != -1 and (pos == -1 or p < pos):
            pos = p
    start = max(0, pos - width // 3) if pos > 0 else 0
    snip = text[start:start + width].strip()
    if start > 0:
        snip = "..." + snip
    if start + width < len(text):
        snip += "..."
    return snip


class Retriever:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        if not self.db_path.exists():
            raise FileNotFoundError(f"RepoLore database not found: {self.db_path}. Run a sync first.")
        self.conn = connect(self.db_path)
        self._vecs: np.ndarray | None = None
        self._vec_ids: list[str] = []
        self._ensure_index()

    def _ensure_index(self) -> None:
        n_chunks = self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        vp = _vectors_path(self.db_path)
        stale = False
        if vp.exists():
            # an interrupted sync can leave chunks committed but vectors.npz from an older, smaller index
            try:
                stale = len(np.load(vp, allow_pickle=False)["chunk_ids"]) != n_chunks
            except Exception:
                stale = True
        if n_chunks == 0 or not vp.exists() or stale:
            build_index(self.conn, self.db_path, log=lambda m: None)
        self._load_vectors()

    def _load_vectors(self) -> None:
        vp = _vectors_path(self.db_path)
        if vp.exists():
            z = np.load(vp, allow_pickle=False)
            self._vec_ids = [str(x) for x in z["chunk_ids"]]
            self._vecs = z["vectors"]
        else:
            self._vec_ids, self._vecs = [], None

    def _type_filter(self, types: Iterable[str] | None) -> tuple[str, list]:
        if not types:
            return "", []
        types = list(types)
        return f" AND c.type IN ({','.join('?' * len(types))})", types

    def bm25(self, query: str, k: int = 50, types: Iterable[str] | None = None) -> list[dict]:
        fq = _fts_query(query)
        if not fq:
            return []
        tf, tp = self._type_filter(types)
        sql = f"""SELECT c.chunk_id, c.node_id, c.type, c.title, c.text, c.url, c.source,
                         bm25(chunks_fts, 2.0, 1.0) AS rank
                  FROM chunks_fts JOIN chunks c ON c.rowid = chunks_fts.rowid
                  WHERE chunks_fts MATCH ?{tf} ORDER BY rank LIMIT ?"""
        try:
            rows = self.conn.execute(sql, [fq, *tp, k]).fetchall()
        except sqlite3.OperationalError:
            return []
        return [dict(r) | {"bm25": -r["rank"]} for r in rows]

    def dense(self, query: str, k: int = 50, types: Iterable[str] | None = None) -> list[dict]:
        if self._vecs is None or len(self._vec_ids) == 0:
            return []
        q = embed([query])[0]
        sims = self._vecs @ q
        order = np.argsort(-sims)
        typeset = set(types) if types else None
        out = []
        meta = {r["chunk_id"]: r for r in self.conn.execute(
            "SELECT chunk_id, node_id, type, title, text, url, source FROM chunks")}
        for i in order:
            cid = self._vec_ids[int(i)]
            r = meta.get(cid)
            if r is None:
                continue
            if typeset and r["type"] not in typeset:
                continue
            out.append(dict(r) | {"cosine": float(sims[int(i)])})
            if len(out) >= k:
                break
        return out

    def search(self, query: str, k: int = 10, types: list[str] | None = None, mode: str = "hybrid") -> list[Hit]:
        """Hybrid BM25 + dense retrieval fused with reciprocal rank fusion, deduplicated by node.
        mode: 'hybrid' (default), 'bm25' or 'dense' (useful for eval comparisons)."""
        pool = max(50, k * 5)
        lists: list[list[dict]] = []
        if mode in ("hybrid", "bm25"):
            lists.append(self.bm25(query, pool, types))
        if mode in ("hybrid", "dense"):
            lists.append(self.dense(query, pool, types))
        scores: dict[str, float] = {}
        best: dict[str, dict] = {}
        detail: dict[str, dict] = {}
        for li, lst in enumerate(lists):
            seen_nodes: set[str] = set()
            rank = 0
            for ch in lst:
                nid = ch["node_id"]
                if nid in seen_nodes:
                    continue  # count each node once per ranked list (best chunk)
                seen_nodes.add(nid)
                rank += 1
                scores[nid] = scores.get(nid, 0.0) + 1.0 / (RRF_K + rank)
                if nid not in best:
                    best[nid] = ch
                detail.setdefault(nid, {})[("bm25_rank" if (mode == "bm25" or (mode == "hybrid" and li == 0)) else "dense_rank")] = rank
        # exact number lookups: "#123", "pr 123", "issue 123", a sha
        for nid in self._exact_refs(query, types):
            scores[nid] = scores.get(nid, 0.0) + 1.0 / (RRF_K + 1)
            if nid not in best:
                n = row_to_node(self.conn.execute("SELECT * FROM nodes WHERE id=?", (nid,)).fetchone())
                if n:
                    best[nid] = {"node_id": nid, "type": n["type"], "title": n["title"], "text": n["body"] or n["title"] or "",
                                 "url": n["url"], "source": "exact"}
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])[:k]
        hits: list[Hit] = []
        for nid, sc in ranked:
            ch = best[nid]
            node = self.conn.execute("SELECT title, url, type FROM nodes WHERE id=?", (nid,)).fetchone()
            hits.append({
                "id": nid,
                "type": node["type"] if node else ch["type"],
                "title": node["title"] if node else ch["title"],
                "snippet": _snippet(ch["text"], query),
                "url": ch["url"] or (node["url"] if node else None),
                "score": round(sc, 6),
            })
        return hits

    def _exact_refs(self, query: str, types: list[str] | None) -> list[str]:
        ids = []
        for m in re.finditer(r"(?:(?P<kind>pr|pull|issue)\s*)?#(?P<num>\d+)\b|\b(?P<kind2>pr|pull request|issue)\s*#?(?P<num2>\d+)\b", query, re.I):
            num = m.group("num") or m.group("num2")
            kind = (m.group("kind") or m.group("kind2") or "").lower()
            cands = [f"issue:{num}", f"pr:{num}"]
            if kind.startswith("pr") or kind.startswith("pull"):
                cands = [f"pr:{num}"]
            elif kind == "issue":
                cands = [f"issue:{num}"]
            for c in cands:
                row = self.conn.execute("SELECT id, type FROM nodes WHERE id=?", (c,)).fetchone()
                if row and (not types or row["type"] in types):
                    ids.append(c)
                    break
        for m in re.finditer(r"\b[0-9a-f]{7,40}\b", query):
            rows = self.conn.execute("SELECT id FROM nodes WHERE type='commit' AND key LIKE ?", (m.group(0) + "%",)).fetchall()
            if len(rows) == 1 and (not types or "commit" in types):
                ids.append(rows[0]["id"])
        return ids

    def expand(self, ids: list[str], hops: int = 1, edge_types: list[str] | None = None,
               max_nodes: int = 200) -> list[dict[str, Any]]:
        """Graph expansion: nodes within `hops` edges of `ids` (excluding the seeds), breadth-first.
        Each item: {id, type, title, url, hop, via: [{from, edge_type, direction}]}."""
        frontier = []
        for i in ids:
            row = self.conn.execute("SELECT id FROM nodes WHERE id=?", (i,)).fetchone()
            if row:
                frontier.append(row["id"])
            elif str(i).isdigit():
                for c in (f"issue:{i}", f"pr:{i}"):
                    if self.conn.execute("SELECT 1 FROM nodes WHERE id=?", (c,)).fetchone():
                        frontier.append(c)
                        break
        seen = set(frontier)
        out: dict[str, dict] = {}
        for hop in range(1, hops + 1):
            nxt = []
            for nid in frontier:
                sql_out = "SELECT dst AS other, type FROM edges WHERE src=?"
                sql_in = "SELECT src AS other, type FROM edges WHERE dst=?"
                params: list[Any] = [nid]
                extra = ""
                if edge_types:
                    extra = f" AND type IN ({','.join('?' * len(edge_types))})"
                    params = [nid, *edge_types]
                for dirn, sql in (("out", sql_out + extra), ("in", sql_in + extra)):
                    for r in self.conn.execute(sql, params):
                        o = r["other"]
                        via = {"from": nid, "edge_type": r["type"], "direction": dirn}
                        if o in out:
                            out[o]["via"].append(via)
                            continue
                        if o in seen:
                            continue
                        n = row_to_node(self.conn.execute("SELECT * FROM nodes WHERE id=?", (o,)).fetchone())
                        if n is None:
                            continue
                        seen.add(o)
                        out[o] = {"id": o, "type": n["type"], "title": n["title"], "url": n["url"], "hop": hop, "via": [via]}
                        nxt.append(o)
                        if len(out) >= max_nodes:
                            return list(out.values())
            frontier = nxt
            if not frontier:
                break
        return list(out.values())
