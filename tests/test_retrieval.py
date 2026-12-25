"""Real retrieval tests on the limited pallets/markupsafe sync."""
from __future__ import annotations

import json

import numpy as np

from tests.conftest import needs_github, q
from repolore.retrieval import Retriever

pytestmark = needs_github


def test_index_covers_every_chunk(small_db):
    n = q(small_db, "SELECT COUNT(*) FROM chunks")[0][0]
    z = np.load(small_db.parent / "vectors.npz")
    assert n > 0 and len(z["chunk_ids"]) == n
    assert not (small_db.parent / "vectors.partial.npz").exists()


def test_search_finds_striptags_regression_fix(small_db):
    r = Retriever(small_db)
    hits = r.search("performance regression in striptags", k=10)
    ids = [h["id"] for h in hits]
    assert "pr:522" in ids or "issue:521" in ids, ids
    for h in hits:
        assert set(h) >= {"id", "type", "title", "snippet", "url", "score"}
        assert h["url"] is None or h["url"].startswith("https://github.com/")


def test_search_finds_android_ios_wheels(small_db):
    r = Retriever(small_db)
    ids = [h["id"] for h in r.search("build Android and iOS wheels", k=10)]
    assert "issue:515" in ids or "pr:516" in ids, ids


def test_modes_type_filter_and_exact_ref(small_db):
    r = Retriever(small_db)
    assert r.search("escape html", k=5, mode="bm25")
    assert r.search("escape html", k=5, mode="dense")
    hits = r.search("striptags", k=5, types=["commit"])
    assert hits and all(h["type"] == "commit" for h in hits)
    assert r.search("#522", k=3)[0]["id"] == "pr:522"


def test_expand_follows_closes_edge(small_db):
    r = Retriever(small_db)
    ids = {e["id"] for e in r.expand(["pr:522"], hops=1)}
    assert "issue:521" in ids
    ids2 = {e["id"] for e in r.expand(["pr:522"], hops=2)}
    assert ids <= ids2
