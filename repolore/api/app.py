"""FastAPI app for RepoLore.

POST /api/repos {repo}                 start a real GitHub sync in the background
GET  /api/repos                        list synced repos
GET  /api/repos/{owner}/{name}/status  sync status and graph stats
POST /api/ask {repo, question}         run the real agent, return the Answer
GET  /api/ask/stream?repo=&question=   Server-Sent Events of the agent's on_event steps
GET  /api/graph?repo=&ids=a,b          cited nodes plus their graph neighbours (for the UI graph view)
GET  /health

The static UI in repolore/web is served at /.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from repolore.agent.tools import RepoNotSynced, data_root, normalize_repo, repo_dir

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="RepoLore", version="0.1.0")

_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None


def _norm(repo: str) -> str:
    try:
        return normalize_repo(repo)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


def _db_stats(repo: str) -> dict[str, Any] | None:
    db = repo_dir(repo) / "repolore.db"
    if not db.exists():
        return None
    try:
        from repolore.graph.store import GraphStore

        st = GraphStore(str(db))
        try:
            stats = st.stats()
        finally:
            st.close()
        stats["vectors_ready"] = (db.parent / "vectors.npz").exists()
        stats["db_bytes"] = db.stat().st_size
        stats["db_modified"] = datetime.fromtimestamp(db.stat().st_mtime, UTC).isoformat(timespec="seconds")
        return stats
    except Exception as e:  # noqa: BLE001 - reported, not hidden
        return {"error": f"{type(e).__name__}: {e}"}


def _run_sync(repo: str, limit: int | None) -> None:
    from repolore.ingest import sync

    try:
        stats = sync(repo, _token(), limit=limit, verbose=False)
        d = stats.to_dict() if hasattr(stats, "to_dict") else dict(getattr(stats, "__dict__", {}) or stats)
        with _jobs_lock:
            _jobs[repo].update(state="done", finished_at=_now(), stats=json.loads(json.dumps(d, default=str)))
    except Exception as e:  # noqa: BLE001 - recorded/reported to the caller
        with _jobs_lock:
            _jobs[repo].update(state="error", finished_at=_now(), error=f"{type(e).__name__}: {e}")
        traceback.print_exc()


class RepoIn(BaseModel):
    repo: str = Field(..., description="owner/name or a GitHub URL")
    limit: int | None = Field(None, ge=1, description="optional cap on issues/PRs/commits fetched")


class AskIn(BaseModel):
    repo: str
    question: str = Field(..., min_length=1)
    max_steps: int = Field(8, ge=1, le=20)


@app.get("/health")
def health() -> dict[str, Any]:
    from repolore.llm import available_providers

    return {
        "status": "ok",
        "data_dir": str(data_root().resolve()),
        "llm_providers_configured": available_providers(),
        "github_token_configured": bool(_token()),
    }


@app.post("/api/repos", status_code=202)
def add_repo(body: RepoIn) -> dict[str, Any]:
    repo = _norm(body.repo)
    with _jobs_lock:
        job = _jobs.get(repo)
        if job and job["state"] == "running":
            return {"repo": repo, **job}
        _jobs[repo] = {"state": "running", "started_at": _now(), "limit": body.limit}
        job = dict(_jobs[repo])
    threading.Thread(target=_run_sync, args=(repo, body.limit), daemon=True, name=f"sync-{repo}").start()
    return {"repo": repo, **job}


@app.get("/api/repos")
def list_repos() -> list[dict[str, Any]]:
    root = data_root()
    out = []
    seen = set()
    if root.exists():
        for d in sorted(root.iterdir()):
            if d.is_dir() and (d / "repolore.db").exists() and "__" in d.name:
                repo = d.name.replace("__", "/", 1)
                seen.add(repo)
                with _jobs_lock:
                    job = dict(_jobs.get(repo) or {})
                out.append({"repo": repo, "synced": True, "job": job or None, "stats": _db_stats(repo)})
    with _jobs_lock:
        for repo, job in _jobs.items():
            if repo not in seen:
                out.append({"repo": repo, "synced": False, "job": dict(job), "stats": None})
    return out


@app.get("/api/repos/{owner}/{name}/status")
def repo_status(owner: str, name: str) -> dict[str, Any]:
    repo = _norm(f"{owner}/{name}")
    stats = _db_stats(repo)
    with _jobs_lock:
        job = dict(_jobs.get(repo) or {})
    if stats is None and not job:
        raise HTTPException(status_code=404, detail=f"{repo} has not been synced")
    state = job.get("state") or ("done" if stats else "unknown")
    return {"repo": repo, "synced": stats is not None, "state": state, "job": job or None, "stats": stats}


def _ask_errors(e: Exception) -> HTTPException:
    from repolore.llm import LLMConfigError, LLMError

    if isinstance(e, RepoNotSynced):
        return HTTPException(status_code=404, detail=str(e))
    if isinstance(e, LLMConfigError):
        return HTTPException(status_code=503, detail=str(e))
    if isinstance(e, ValueError):
        return HTTPException(status_code=400, detail=str(e))
    if isinstance(e, LLMError):
        return HTTPException(status_code=502, detail=str(e))
    return HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")


@app.post("/api/ask")
def ask_endpoint(body: AskIn) -> dict[str, Any]:
    from repolore.agent import ask

    repo = _norm(body.repo)
    try:
        return ask(repo, body.question, max_steps=body.max_steps)
    except Exception as e:  # noqa: BLE001 - recorded/reported to the caller
        raise _ask_errors(e) from None


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str, ensure_ascii=False)}\n\n"


@app.get("/api/ask/stream")
async def ask_stream(repo: str = Query(...), question: str = Query(..., min_length=1),
                     max_steps: int = Query(8, ge=1, le=20)) -> StreamingResponse:
    from repolore.agent import ask

    repo_n = _norm(repo)
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()

    def on_event(ev: dict) -> None:
        loop.call_soon_threadsafe(q.put_nowait, ("event", ev))

    def worker() -> None:
        try:
            ans = ask(repo_n, question, max_steps=max_steps, on_event=on_event)
            loop.call_soon_threadsafe(q.put_nowait, ("result", ans))
        except Exception as e:  # noqa: BLE001 - recorded/reported to the caller
            err = _ask_errors(e)
            loop.call_soon_threadsafe(q.put_nowait, ("error", {"status": err.status_code, "detail": err.detail}))

    threading.Thread(target=worker, daemon=True, name="ask-stream").start()

    async def gen():
        yield _sse("start", {"repo": repo_n, "question": question, "t": time.time()})
        while True:
            try:
                kind, payload = await asyncio.wait_for(q.get(), timeout=15)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            if kind == "event":
                yield _sse(str(payload.get("type") or "step"), payload)
                if payload.get("type") == "done":
                    # the agent emits done with the answer; the result message follows and ends the stream
                    continue
            elif kind == "result":
                yield _sse("result", payload)
                break
            else:
                yield _sse("error", payload)
                break

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/graph")
def graph_view(repo: str = Query(...), ids: str = Query(...), max_neighbors: int = Query(6, ge=0, le=20)) -> dict:
    repo_n = _norm(repo)
    db = repo_dir(repo_n) / "repolore.db"
    if not db.exists():
        raise HTTPException(status_code=404, detail=f"{repo_n} is not synced")
    from repolore.graph.store import GraphStore

    st = GraphStore(str(db))
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    try:
        cited = [i.strip() for i in ids.split(",") if i.strip()][:25]
        resolved = []
        for cid in cited:
            n = st.get_node(cid)
            if n is None:
                continue
            resolved.append(n["id"])
            nodes[n["id"]] = {"id": n["id"], "type": n["type"], "title": n.get("title"), "url": n.get("url"), "cited": True}
        seen_e = set()
        for cid in resolved:
            count = 0
            for nb in st.neighbors(cid):
                n = nb["node"]
                if n["id"] not in nodes:
                    if count >= max_neighbors:
                        continue
                    nodes[n["id"]] = {"id": n["id"], "type": n["type"], "title": n.get("title"),
                                     "url": n.get("url"), "cited": False}
                    count += 1
                src, dst = (cid, n["id"]) if nb["direction"] == "out" else (n["id"], cid)
                key = (src, dst, nb["edge_type"])
                if key not in seen_e:
                    seen_e.add(key)
                    edges.append({"src": src, "dst": dst, "type": nb["edge_type"]})
    finally:
        st.close()
    return {"repo": repo_n, "nodes": list(nodes.values()), "edges": edges}


if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(str(WEB_DIR / "index.html"))
else:  # pragma: no cover

    @app.get("/", include_in_schema=False)
    def index_missing():
        return JSONResponse({"detail": "web UI not installed"}, status_code=404)
