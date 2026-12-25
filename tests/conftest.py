"""Shared fixtures for the real data-layer tests.

The fixture syncs a small real public repository (pallets/markupsafe, limited to the 40 most
recently updated issues, pull requests and commits) from the real GitHub API and a real git clone
into a temporary directory. Nothing is mocked.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
from pathlib import Path

import pytest

from repolore.ingest import sync
from repolore.ingest.github import GitHubClient, resolve_token

SMALL_REPO = "pallets/markupsafe"
LIMIT = 40


def github_token_available() -> bool:
    return resolve_token(None) is not None


needs_github = pytest.mark.skipif(not github_token_available(), reason="no GitHub token available")


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("repolore-data")
    os.environ["REPOLORE_DATA_DIR"] = str(d)
    return d


@pytest.fixture(scope="session")
def small_stats(data_dir):
    if not github_token_available():
        pytest.skip("no GitHub token available")
    return sync(SMALL_REPO, None, limit=LIMIT, verbose=False)


@pytest.fixture(scope="session")
def small_db(small_stats) -> Path:
    return Path(small_stats.db_path)


@pytest.fixture(scope="session")
def gh() -> GitHubClient:
    if not github_token_available():
        pytest.skip("no GitHub token available")
    return GitHubClient(None, verbose=False)


def q(db: Path, sql: str, *args):
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def gh_closing(gh: GitHubClient, repo: str, number: int) -> set[int]:
    owner, name = repo.split("/")
    d = gh.graphql(
        "query($o:String!,$n:String!,$p:Int!){repository(owner:$o,name:$n){pullRequest(number:$p){"
        "closingIssuesReferences(first:50){nodes{number}}}}}", {"o": owner, "n": name, "p": number})
    return {n["number"] for n in d["repository"]["pullRequest"]["closingIssuesReferences"]["nodes"]}
