"""The four systems compared by the eval, all on the real synced repo data.

(a) dense        : dense-vector retrieval only + one LLM answer
(b) hybrid       : BM25 + dense (RRF) + one LLM answer
(c) hybrid_graph : hybrid + 1-hop graph expansion + one LLM answer
(d) agent        : the full RepoLore agent (planner, tool loop, citation verifier)

(a)-(c) share the same answer prompt; only the retrieved context differs.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from repolore.agent.tools import Toolbox
from repolore.llm import get_llm

K = 10
MAX_EXPANDED = 15
BODY_CHARS = 1800
# Graph neighbours that carry history (who changed what, which PR closed which issue) come first;
# person/label/file hubs are added after them.
EXPAND_PRIORITY = {"pr": 0, "issue": 0, "commit": 1, "release": 1, "file": 2, "person": 3, "label": 4}

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "answer_markdown": {"type": "string"},
        "citations": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "quote": {"type": "string"}}, "required": ["id", "quote"]}},
    },
    "required": ["answer_markdown", "citations"],
}

SYSTEM = """You answer questions about the history of a GitHub repository using ONLY the evidence provided.
Rules:
- Use only the evidence. Do not use prior knowledge about the project.
- Cite evidence ids exactly as shown in square brackets, e.g. pr:123, issue:45, commit:<sha>, file:path, person:login, release:1.2.3.
- Put citation markers inline as [[id]] after the claims they support, and list every cited id in citations with a short verbatim quote.
- If the evidence does not answer the question, say so plainly.
- Be concise."""

ID_RE = re.compile(r"(?<![\w/])(?:issue:\d+|pr:\d+|commit:[0-9a-fA-F]{6,40}|file:[^\s;,\)\]\"']+|person:[\w.-]+|release:[\w.-]+)")


def _node_block(tb: Toolbox, nid: str, snippet: str | None = None, via: str | None = None) -> str:
    n = tb.store.get_node(nid) or {}
    body = (n.get("body") or "")[:BODY_CHARS]
    comments = n.get("comments") or []
    ctext = "\n".join(f"  comment by {c.get('author') or '?'}: {(c.get('body') or '')[:500]}"
                      for c in comments[:4])
    head = f"[{nid}] ({n.get('type', '?')}) {n.get('title') or ''}"
    if via:
        head += f"  <graph neighbour: {via}>"
    parts = [head]
    if body:
        parts.append(body)
    elif snippet:
        parts.append(snippet)
    if ctext:
        parts.append(ctext)
    return "\n".join(parts)


def retrieve(tb: Toolbox, question: str, variant: str) -> tuple[list[str], list[dict]]:
    mode = "dense" if variant == "dense" else "hybrid"
    hits = tb.retriever.search(question, k=K, mode=mode)
    ids = [h["id"] for h in hits]
    extra: list[dict] = []
    if variant == "hybrid_graph":
        nbs = [nb for nb in tb.retriever.expand(ids, hops=1) if nb["id"] not in ids]
        order = sorted(range(len(nbs)), key=lambda i: (EXPAND_PRIORITY.get(nbs[i].get("type"), 5), i))
        extra = [nbs[i] for i in order[:MAX_EXPANDED]]
    return ids, extra


def run_rag(repo: str, question: str, variant: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    tb = Toolbox(repo)
    llm = get_llm()
    ids, extra = retrieve(tb, question, variant)
    blocks = [_node_block(tb, i) for i in ids]
    for nb in extra:
        via = ", ".join(f"{v['edge_type']} {v['from']}" for v in nb.get("via", [])[:3])
        blocks.append(_node_block(tb, nb["id"], via=via))
    context_ids = ids + [nb["id"] for nb in extra]
    prompt = f"Repository: {repo}\nQuestion: {question}\n\nEvidence:\n" + "\n\n".join(blocks)
    out = llm.complete([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                       json_schema=ANSWER_SCHEMA)
    if not isinstance(out, dict):
        out = {"answer_markdown": str(out), "citations": []}
    cites = []
    seen = set()
    for c in out.get("citations") or []:
        cid = str(c.get("id", "")).strip().strip("[]")
        if cid and cid not in seen:
            seen.add(cid)
            cites.append({"id": cid, "quote": c.get("quote", "")})
    for m in re.findall(r"\[\[([^\]]+)\]\]", out.get("answer_markdown", "")):
        cid = m.strip()
        if cid and cid not in seen:
            seen.add(cid)
            cites.append({"id": cid, "quote": ""})
    u = llm.usage()
    return {
        "answer_markdown": out.get("answer_markdown", ""),
        "citations": cites,
        "retrieved_ids": ids,
        "context_ids": context_ids,
        "usage": {"llm_calls": u["llm_calls"], "tokens": u["tokens"], "prompt_tokens": u["prompt_tokens"],
                  "completion_tokens": u["completion_tokens"], "provider": u["provider"], "model": u["model"]},
        "latency_s": round(time.perf_counter() - t0, 3),
    }


def run_agent(repo: str, question: str) -> dict[str, Any]:
    """Full agent. retrieved_ids = every node id that appears in the agent's tool arguments or
    tool result summaries (an approximation of what the agent saw; the notebook is internal)."""
    from repolore.agent import ask

    t0 = time.perf_counter()
    a = ask(repo, question)
    retrieved: list[str] = []
    for s in a.get("steps", []):
        blob = json.dumps(s.get("args") or {}, default=str) + " " + str(s.get("result_summary") or "")
        for m in ID_RE.findall(blob):
            m = m.rstrip(".")
            if m not in retrieved:
                retrieved.append(m)
    return {
        "answer_markdown": a.get("answer_markdown", ""),
        "citations": a.get("citations", []),
        "retrieved_ids": retrieved,
        "context_ids": retrieved,
        "steps": a.get("steps", []),
        "confidence": a.get("confidence"),
        "usage": a.get("usage", {}),
        "latency_s": round(time.perf_counter() - t0, 3),
    }


def run_variant(repo: str, question: str, variant: str) -> dict[str, Any]:
    if variant == "agent":
        return run_agent(repo, question)
    return run_rag(repo, question, variant)


VARIANTS = ["dense", "hybrid", "hybrid_graph", "agent"]
