"""Minimal real GitHub API client (REST + GraphQL) with pagination, rate-limit handling and retries."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Any, Iterator

import httpx

API = "https://api.github.com"


class GitHubError(RuntimeError):
    pass


def resolve_token(token: str | None) -> str | None:
    """Explicit token, else GITHUB_TOKEN / GH_TOKEN env, else the local `gh` CLI login if present."""
    if token:
        return token
    for var in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=15)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


class GitHubClient:
    def __init__(self, token: str | None, verbose: bool = True, max_retries: int = 6):
        self.token = resolve_token(token)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "repolore",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self.http = httpx.Client(headers=headers, timeout=60, follow_redirects=True)
        self.verbose = verbose
        self.max_retries = max_retries
        self.requests = 0

    # -- low level -----------------------------------------------------------------
    def log(self, msg: str) -> None:
        if self.verbose:
            print(f"[repolore] {msg}", file=sys.stderr, flush=True)

    def _wait_for_rate_limit(self, resp: httpx.Response) -> bool:
        """Sleep if the response indicates a primary/secondary rate limit. Returns True if we should retry."""
        remaining = resp.headers.get("X-RateLimit-Remaining")
        if resp.status_code in (403, 429):
            retry_after = resp.headers.get("Retry-After")
            if retry_after:
                wait = float(retry_after) + 1
            elif remaining == "0":
                reset = float(resp.headers.get("X-RateLimit-Reset", time.time() + 60))
                wait = max(1.0, reset - time.time() + 2)
            elif "rate limit" in resp.text.lower() or "secondary" in resp.text.lower():
                wait = 60.0
            else:
                return False
            if wait > 3600:
                wait = 3600
            self.log(f"rate limited ({resp.status_code}); sleeping {wait:.0f}s")
            time.sleep(wait)
            return True
        return False

    def request(self, method: str, url: str, **kw: Any) -> httpx.Response:
        if url.startswith("/"):
            url = API + url
        delay = 2.0
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.http.request(method, url, **kw)
                self.requests += 1
            except httpx.HTTPError as exc:
                last_exc = exc
                self.log(f"network error {exc!r}; retry in {delay:.0f}s")
                time.sleep(delay)
                delay *= 2
                continue
            if resp.status_code < 400:
                # Proactively pause when the budget is nearly exhausted.
                rem = resp.headers.get("X-RateLimit-Remaining")
                if rem is not None and rem.isdigit() and int(rem) <= 2:
                    reset = float(resp.headers.get("X-RateLimit-Reset", time.time()))
                    wait = max(0.0, reset - time.time() + 2)
                    if wait > 0:
                        self.log(f"rate limit budget exhausted; sleeping {wait:.0f}s")
                        time.sleep(wait)
                return resp
            if resp.status_code == 404:
                return resp
            if self._wait_for_rate_limit(resp):
                continue
            if resp.status_code >= 500 or resp.status_code in (408, 425):
                self.log(f"server error {resp.status_code}; retry in {delay:.0f}s")
                time.sleep(delay)
                delay *= 2
                continue
            raise GitHubError(f"GitHub API {method} {url} failed: HTTP {resp.status_code}: {resp.text[:300]}")
        raise GitHubError(f"GitHub API {method} {url} failed after retries: {last_exc or 'see log'}")

    # -- REST ----------------------------------------------------------------------
    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        resp = self.request("GET", path, params=params)
        if resp.status_code == 404:
            return None
        return resp.json()

    def paginate(self, path: str, params: dict[str, Any] | None = None, limit: int | None = None) -> Iterator[dict]:
        params = dict(params or {})
        params.setdefault("per_page", 100)
        url: str | None = path
        n = 0
        while url:
            resp = self.request("GET", url, params=params)
            params = None  # next link already carries the query string
            if resp.status_code == 404:
                raise GitHubError(f"GitHub API GET {url} returned 404 (repo missing or no access)")
            for item in resp.json():
                yield item
                n += 1
                if limit is not None and n >= limit:
                    return
            url = resp.links.get("next", {}).get("url")

    # -- GraphQL -------------------------------------------------------------------
    def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        delay = 2.0
        for attempt in range(self.max_retries + 1):
            resp = self.request("POST", "/graphql", json={"query": query, "variables": variables or {}})
            try:
                data = resp.json()
            except ValueError:
                # e.g. an HTML error page from a gateway timeout
                data = {"errors": [{"message": f"non-JSON GraphQL response (HTTP {resp.status_code})"}]}
            errors = data.get("errors") or []
            if errors or data.get("data") is None:
                types = {e.get("type") for e in errors if isinstance(e, dict)}
                msgs = " ".join(str(e.get("message", "")) for e in errors if isinstance(e, dict)).lower()
                if "RATE_LIMITED" in types:
                    reset = float(resp.headers.get("X-RateLimit-Reset", time.time() + 60))
                    wait = max(1.0, reset - time.time() + 2)
                    self.log(f"GraphQL rate limited; sleeping {wait:.0f}s")
                    time.sleep(min(wait, 3600))
                    continue
                transient = (not errors) or any(w in msgs for w in (
                    "timeout", "timed out", "something went wrong", "try again", "non-json", "secondary"))
                if transient and attempt < self.max_retries:
                    self.log(f"transient GraphQL error {errors or data.get('message')}; retry in {delay:.0f}s")
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise GitHubError(f"GraphQL errors: {errors or data}")
            return data["data"]
        raise GitHubError("GraphQL failed after retries")

    def close(self) -> None:
        self.http.close()
