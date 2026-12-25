"""Small read-only GitHub client used to build the eval set from real repo history.

Uses GITHUB_TOKEN (or GH_TOKEN) when set. Responses are cached on disk under
eval/.cache (gitignored) so rebuilds are cheap and stay within rate limits.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

API = "https://api.github.com"
CACHE = Path(__file__).parent / ".cache"


class GitHub:
    def __init__(self, token: str | None = None, cache: bool = True) -> None:
        self.token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self.client = httpx.Client(headers=headers, timeout=60, follow_redirects=True)
        self.cache = cache
        CACHE.mkdir(exist_ok=True)

    def _cached(self, key: str):
        p = CACHE / (hashlib.sha1(key.encode()).hexdigest() + ".json")
        if self.cache and p.exists():
            return json.loads(p.read_text()), p
        return None, p

    def _request(self, method: str, url: str, **kw) -> httpx.Response:
        r = None
        for attempt in range(6):
            r = self.client.request(method, url, **kw)
            if r.status_code in (403, 429) and ("rate limit" in r.text.lower() or "secondary" in r.text.lower()):
                reset = int(r.headers.get("x-ratelimit-reset", "0") or 0)
                wait = max(5, min(reset - int(time.time()) + 2, 900)) if reset else 30
                time.sleep(wait)
                continue
            if r.status_code >= 500:
                time.sleep(2 * (attempt + 1))
                continue
            return r
        return r

    def get(self, path: str, params: dict | None = None) -> Any:
        url = path if path.startswith("http") else API + path
        key = "GET " + url + json.dumps(params or {}, sort_keys=True)
        hit, p = self._cached(key)
        if hit is not None:
            return hit
        r = self._request("GET", url, params=params)
        r.raise_for_status()
        data = r.json()
        if self.cache:
            p.write_text(json.dumps(data))
        return data

    def get_raw(self, repo: str, path: str, ref: str | None = None) -> str:
        url = f"{API}/repos/{repo}/contents/{path}"
        key = f"RAW {url} {ref}"
        hit, p = self._cached(key)
        if hit is not None:
            return hit["text"]
        r = self._request("GET", url, params={"ref": ref} if ref else None,
                          headers={"Accept": "application/vnd.github.raw"})
        r.raise_for_status()
        if self.cache:
            p.write_text(json.dumps({"text": r.text}))
        return r.text

    def paginate(self, path: str, params: dict | None = None, max_pages: int = 50) -> list:
        out: list = []
        params = dict(params or {})
        params.setdefault("per_page", 100)
        for page in range(1, max_pages + 1):
            params["page"] = page
            batch = self.get(path, params)
            if not batch:
                break
            out.extend(batch)
            if len(batch) < params["per_page"]:
                break
        return out

    def graphql(self, query: str, variables: dict) -> dict:
        key = "GQL " + query + json.dumps(variables, sort_keys=True)
        hit, p = self._cached(key)
        if hit is not None:
            return hit
        r = self._request("POST", API + "/graphql", json={"query": query, "variables": variables})
        r.raise_for_status()
        data = r.json()
        if "errors" in data:
            raise RuntimeError(json.dumps(data["errors"])[:2000])
        if self.cache:
            p.write_text(json.dumps(data))
        return data
