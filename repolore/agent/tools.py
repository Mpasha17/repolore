"""Real tools the agent can call: graph/retrieval queries on the synced SQLite DB
and git blame/log/show on the real local clone. Nothing here fabricates data."""
from __future__ import annotations

import datetime as _dt
import importlib
import inspect
import json
import os
import re
import sqlite3
import subprocess
from pathlib import Path
from typing import Any


class RepoNotSynced(RuntimeError):
    pass


class ToolError(RuntimeError):
    pass


def data_root() -> Path:
    return Path(os.environ.get("REPOLORE_DATA_DIR") or os.environ.get("REPOLORE_DATA") or "data")


def normalize_repo(repo: str) -> str:
    r = repo.strip()
    r = re.sub(r"^(https?://)?(www\.)?github\.com/", "", r)
    r = re.sub(r"\.git$", "", r).strip("/")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", r):
        raise ValueError(f"repo must look like owner/name, got {repo!r}")
    return r


def repo_dir(repo: str) -> Path:
    return data_root() / normalize_repo(repo).replace("/", "__")


def _row_to_dict(row: Any) -> Any:
    if row is None or isinstance(row, (str, int, float, bool)):
        return row
    if isinstance(row, sqlite3.Row):
        d = dict(row)
    elif isinstance(row, dict):
        d = dict(row)
    elif hasattr(row, "_asdict"):
        d = row._asdict()
    elif hasattr(row, "__dict__"):
        d = {k: v for k, v in vars(row).items() if not k.startswith("_")}
    else:
        return row
    for k in ("meta_json", "meta"):
        if isinstance(d.get(k), str):
            try:
                d[k] = json.loads(d[k])
            except (ValueError, TypeError):
                pass
    return d


def _jsonable(x: Any) -> Any:
    if isinstance(x, (list, tuple)):
        return [_jsonable(i) for i in x]
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    return _row_to_dict(x)


def _call_compat(fn, /, *args, **kwargs):
    """Call fn, dropping keyword args it does not accept (tolerates small
    signature differences in the data layer)."""
    try:
        sig = inspect.signature(fn)
        accepts_kw = any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values())
        if not accepts_kw:
            kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
    except (TypeError, ValueError):
        pass
    return fn(*args, **kwargs)


def _find_clone(d: Path) -> Path | None:
    if not d.exists():
        return None
    cands = [d / n for n in ("repo", "clone", "git", "repo.git", "src")]
    cands += [d] + sorted(p for p in d.iterdir() if p.is_dir())
    for c in cands:
        if not c.is_dir():
            continue
        if (c / ".git").exists() or ((c / "HEAD").exists() and (c / "objects").is_dir()):
            return c
    return None


class Toolbox:
    """Binds the contract's data layer to one synced repo."""

    def __init__(self, repo: str):
        self.repo = normalize_repo(repo)
        self.dir = repo_dir(self.repo)
        self.db_path = self.dir / "repolore.db"
        if not self.db_path.exists():
            raise RepoNotSynced(
                f"{self.repo} is not synced: {self.db_path} does not exist. Run 'repolore sync {self.repo}' first."
            )
        self.clone = _find_clone(self.dir)
        self._store = None
        self._retriever = None
        self._head: str | None = None
        self._git_cache: dict = {}

    @property
    def store(self):
        if self._store is None:
            mod = importlib.import_module("repolore.graph.store")
            self._store = mod.GraphStore(str(self.db_path))
        return self._store

    @property
    def retriever(self):
        if self._retriever is None:
            mod = importlib.import_module("repolore.retrieval")
            cls = getattr(mod, "Retriever", None)
            if cls is None:
                cls = importlib.import_module("repolore.retrieval.retriever").Retriever
            self._retriever = cls(str(self.db_path))
        return self._retriever

    # -- git ---------------------------------------------------------------
    def git(self, *args: str, check: bool = True) -> str:
        if self.clone is None:
            raise ToolError(f"no local git clone found under {self.dir}; re-run 'repolore sync {self.repo}'")
        key = tuple(args)
        if key in self._git_cache:
            rc, out, err = self._git_cache[key]
        else:
            p = subprocess.run(
                ["git", "-C", str(self.clone), *args], capture_output=True, text=True, errors="replace"
            )
            rc, out, err = p.returncode, p.stdout, p.stderr
            if rc == 0:
                self._git_cache[key] = (rc, out, err)
        class p:  # noqa: N801 - tiny result holder
            returncode, stdout, stderr = rc, out, err
        if check and p.returncode != 0:
            raise ToolError(p.stderr.strip()[:500] or f"git {' '.join(args)} failed")
        return p.stdout

    def head_sha(self) -> str:
        if self._head is None:
            self._head = self.git("rev-parse", "HEAD").strip()
        return self._head

    def resolve_ref(self, ref: str | None) -> str:
        if not ref or ref in ("HEAD", "head"):
            return self.head_sha()
        ref = ref.strip()
        if ref.startswith("commit:"):
            ref = ref[7:]
        out = self.git("rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False).strip()
        if not out:
            raise ToolError(f"unknown git ref {ref!r}")
        return out

    # -- node helpers ------------------------------------------------------
    def get_node_raw(self, node_id: str) -> dict | None:
        try:
            n = _jsonable(self.store.get_node(node_id))
        except Exception:
            return None
        return n if isinstance(n, dict) and n else None

    def resolve_node_id(self, node_id: str) -> str | None:
        """Map spellings like #123, PR 123, short sha to a real node id."""
        nid = str(node_id or "").strip()
        if not nid:
            return None
        if self.get_node_raw(nid):
            return nid
        m = re.fullmatch(r"(?:#|issue\s*#?\s*|pr\s*#?\s*|pull\s*#?\s*|gh-)?(\d+)", nid, re.I)
        if m:
            num = m.group(1)
            for cand in (f"pr:{num}", f"issue:{num}"):
                if self.get_node_raw(cand):
                    return cand
        m = re.fullmatch(r"(?:commit:)?([0-9a-f]{6,40})", nid, re.I)
        if m:
            sha = m.group(1).lower()
            full = ""
            if self.clone:
                full = self.git("rev-parse", "--verify", "--quiet", sha + "^{commit}", check=False).strip()
            for cand in ([f"commit:{full}"] if full else []) + [f"commit:{sha}"]:
                if self.get_node_raw(cand):
                    return cand
            if full:
                return f"commit:{full}"  # real commit even if not stored as a graph node
        if nid.startswith("file:") or "/" in nid or nid.endswith((".py", ".rst", ".md", ".toml", ".txt")):
            path = nid[5:] if nid.startswith("file:") else nid
            if self.get_node_raw(f"file:{path}"):
                return f"file:{path}"
            if self.clone and self.git("cat-file", "-e", f"HEAD:{path}", check=False) == "" and \
                    subprocess.run(["git", "-C", str(self.clone), "cat-file", "-e", f"HEAD:{path}"]).returncode == 0:
                return f"file:{path}"
        login = nid.lstrip("@")
        if not nid.startswith("person:") and self.get_node_raw(f"person:{login}"):
            return f"person:{login}"
        return None

    def commit_info(self, sha: str) -> dict:
        out = self.git("show", "-s", "--format=%H%x1f%an%x1f%aI%x1f%s%x1f%b", sha)
        full, an, date, subj, body = (out.split("\x1f") + [""] * 5)[:5]
        files = self.git("show", "--format=", "--name-only", sha).split()
        return {"sha": full.strip(), "author": an, "date": date, "subject": subj, "body": body.strip(), "files": files}

    # -- tools -------------------------------------------------------------
    def search(self, query: str, k: int = 10, types: list[str] | None = None) -> list[dict]:
        k = max(1, min(int(k or 10), 25))
        hits = _call_compat(self.retriever.search, query, k=k, types=types or None)
        return _jsonable(list(hits))

    def get_node(self, id: str) -> dict:
        rid = self.resolve_node_id(id)
        if rid is None:
            raise ToolError(f"no node {id!r} in the synced history of {self.repo}")
        node = self.get_node_raw(rid)
        if node is None and rid.startswith("commit:"):
            info = self.commit_info(rid[7:])
            node = {
                "id": rid, "type": "commit", "key": info["sha"], "title": info["subject"],
                "body": info["body"], "created_at": info["date"],
                "url": f"https://github.com/{self.repo}/commit/{info['sha']}",
                "meta": {"author": info["author"], "files": info["files"][:50]},
            }
        elif node and node.get("type") == "commit" and self.clone:
            try:
                info = self.commit_info(rid.split(":", 1)[1])
                node = dict(node)
                node["files_changed"] = info["files"][:80]
                if not node.get("body"):
                    node["body"] = info["body"]
            except ToolError:
                pass
        return {"node": node, "neighbors": self.neighbors(rid)}

    def neighbors(self, id: str, edge_types: list[str] | None = None, direction: str = "both") -> list[dict]:
        rid = self.resolve_node_id(id) or id
        rows = _call_compat(self.store.neighbors, rid, edge_types=edge_types or None, direction=direction or "both")
        out = []
        for r in _jsonable(list(rows))[:60]:
            out.append(r if isinstance(r, dict) else {"value": r})
        return out

    def file_history(self, path: str) -> dict:
        path = path.strip().lstrip("/")
        hist = _jsonable(self.store.file_history(path))
        if isinstance(hist, dict):
            rows = hist
        else:
            rows = {"commits": list(hist or [])}
        return {"path": path, "graph_history": rows, "git_log": self.git_log(path, limit=40)}

    def git_log(self, path: str | None = None, limit: int = 30, grep: str | None = None, ref: str | None = None) -> list[dict]:
        limit = max(1, min(int(limit or 30), 100))
        args = ["log", f"-n{limit}", "--date=short", "--format=%H%x1f%ad%x1f%an%x1f%s"]
        if grep:
            args += ["-i", f"--grep={grep}"]
        args.append(self.resolve_ref(ref) if ref else "HEAD")
        if path:
            args += ["--follow", "--", path.strip().lstrip("/")]
        out = self.git(*args)
        res = []
        for line in out.splitlines():
            parts = line.split("\x1f")
            if len(parts) == 4:
                res.append({"sha": parts[0], "date": parts[1], "author": parts[2], "subject": parts[3],
                            "id": f"commit:{parts[0]}", "url": f"https://github.com/{self.repo}/commit/{parts[0]}"})
        return res

    def blame(self, path: str, start: int | None = None, end: int | None = None, ref: str | None = None) -> dict:
        path = path.strip().lstrip("/")
        sha = self.resolve_ref(ref)
        args = ["blame", "--line-porcelain", sha]
        if start:
            s = int(start)
            e = int(end or s)
            args += ["-L", f"{s},{e}"]
        args += ["--", path]
        out = self.git(*args)
        lines: list[dict] = []
        cur: dict = {}
        for line in out.splitlines():
            m = re.match(r"^([0-9a-f]{40}) \d+ (\d+)", line)
            if m:
                cur = {"commit": m.group(1), "line": int(m.group(2))}
            elif line.startswith("author "):
                cur["author"] = line[7:]
            elif line.startswith("author-time "):
                cur["time"] = int(line[12:])
            elif line.startswith("summary "):
                cur["summary"] = line[8:]
            elif line.startswith("\t"):
                cur["code"] = line[1:]
                lines.append(cur)
        for ln in lines:
            if "time" in ln:
                ln["date"] = _dt.datetime.fromtimestamp(ln.pop("time"), _dt.UTC).date().isoformat()
            ln["commit_url"] = f"https://github.com/{self.repo}/commit/{ln['commit']}"
        return {"path": path, "ref": sha, "lines": lines}

    def read_file(self, path: str, ref: str | None = None, start: int | None = None, end: int | None = None) -> dict:
        path = path.strip().lstrip("/")
        sha = self.resolve_ref(ref)
        text = self.git("show", f"{sha}:{path}")
        all_lines = text.splitlines()
        s = max(1, int(start)) if start else 1
        e = min(len(all_lines), int(end)) if end else len(all_lines)
        if not start and not end and len(all_lines) > 400:
            e = 400
        chunk = all_lines[s - 1 : e]
        numbered = "\n".join(f"{i}: {ln}" for i, ln in enumerate(chunk, start=s))
        return {"path": path, "ref": sha, "start": s, "end": e, "total_lines": len(all_lines), "content": numbered,
                "url": f"https://github.com/{self.repo}/blob/{sha}/{path}#L{s}-L{e}"}

    def owners(self, path: str) -> dict:
        path = path.strip().lstrip("/")
        res = _jsonable(self.store.owners(path))
        counts: dict[str, int] = {}
        try:
            for ln in self.blame(path)["lines"]:
                counts[ln["commit"]] = counts.get(ln["commit"], 0) + 1
        except ToolError:
            pass
        commits = []
        for sha, n in sorted(counts.items(), key=lambda kv: -kv[1])[:8]:
            try:
                info = self.commit_info(sha)
                commits.append({"sha": sha, "id": f"commit:{sha}", "lines": n, "author": info["author"],
                                "date": info["date"], "subject": info["subject"]})
            except ToolError:
                pass
        return {"path": path, "owners": res, "top_commits_by_surviving_lines": commits}

    def find_files(self, pattern: str) -> list[str]:
        files = self.git("ls-tree", "-r", "--name-only", "HEAD").splitlines()
        pat = pattern.strip().lower()
        return [f for f in files if pat in f.lower()][:30]


TOOL_SPECS: dict[str, dict] = {
    "search": {
        "description": "Hybrid keyword+semantic search over issues, PRs, commits, files and people. args: query (str), k (int, default 10), types (optional list from issue, pr, commit, file, person, label, release).",
        "args": {"query": str, "k": int, "types": list},
    },
    "get_node": {
        "description": "Full content of one node plus its graph neighbors. args: id (e.g. 'pr:123', 'issue:45', '#123', 'commit:<sha>', 'file:src/click/core.py', 'person:login').",
        "args": {"id": str},
    },
    "neighbors": {
        "description": "Graph neighbors of a node. args: id, edge_types (optional list from closes, references, modifies, authored, reviewed, labeled, touches, reverts, part_of_release), direction ('in', 'out', 'both').",
        "args": {"id": str, "edge_types": list, "direction": str},
    },
    "file_history": {
        "description": "History of a file: PRs/commits that touched it (graph) plus git log --follow. args: path.",
        "args": {"path": str},
    },
    "blame": {
        "description": "git blame for a line range of a file: which commit last changed each line. args: path, start (int line), end (int line), ref (optional).",
        "args": {"path": str, "start": int, "end": int, "ref": str},
    },
    "read_file": {
        "description": "Read a file (optionally a line range) at a git ref, with line numbers. args: path, ref (optional sha/tag), start, end.",
        "args": {"path": str, "ref": str, "start": int, "end": int},
    },
    "git_log": {
        "description": "git log, optionally for a path or with a commit-message grep. args: path (optional), limit, grep (optional), ref (optional).",
        "args": {"path": str, "limit": int, "grep": str, "ref": str},
    },
    "owners": {
        "description": "Who owns/maintains a file: CODEOWNERS and contribution data from the graph, plus the commits that wrote most surviving lines. args: path.",
        "args": {"path": str},
    },
    "find_files": {
        "description": "List files in the repo at HEAD whose path contains a substring. args: pattern.",
        "args": {"pattern": str},
    },
}

_REQUIRED = {"search": "query", "get_node": "id", "neighbors": "id", "file_history": "path",
             "blame": "path", "read_file": "path", "owners": "path", "find_files": "pattern"}


def run_tool(tb: Toolbox, name: str, args: dict) -> Any:
    if name not in TOOL_SPECS:
        raise ToolError(f"unknown tool {name!r}; available: {', '.join(TOOL_SPECS)}")
    fn = getattr(tb, name)
    spec = TOOL_SPECS[name]["args"]
    clean: dict[str, Any] = {}
    for k, v in (args or {}).items():
        if k not in spec or v is None or v == "":
            continue
        t = spec[k]
        try:
            if t is int:
                v = int(v)
            elif t is list and isinstance(v, str):
                v = [v]
            elif t is str and not isinstance(v, str):
                v = str(v)
        except (TypeError, ValueError):
            continue
        clean[k] = v
    if name in _REQUIRED and _REQUIRED[name] not in clean:
        raise ToolError(f"{name} needs argument {_REQUIRED[name]!r}")
    return fn(**clean)
