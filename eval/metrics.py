"""Scoring for the RepoLore eval. Gold labels come from eval/data/questions.json (real history)."""
from __future__ import annotations

import re
import subprocess
from typing import Any

from repolore.agent.tools import Toolbox
from repolore.llm import get_llm


def canon_id(tb: Toolbox, cid: str) -> str | None:
    """Resolve a cited id to a real node id, or None if it does not exist."""
    cid = (cid or "").strip()
    if not cid:
        return None
    base = cid
    m = re.match(r"^(file:[^@#]+)", cid)
    if m:
        base = m.group(1)
    n = tb.store.get_node(base)
    if n:
        return n["id"] if not base.startswith("file:") else base
    if base.startswith("commit:") and tb.clone:
        sha = base.split(":", 1)[1]
        if re.fullmatch(r"[0-9a-fA-F]{6,40}", sha):
            p = subprocess.run(["git", "-C", str(tb.clone), "cat-file", "-e", f"{sha}^{{commit}}"],
                               capture_output=True, check=False)
            if p.returncode == 0:
                full = subprocess.run(["git", "-C", str(tb.clone), "rev-parse", sha], capture_output=True, text=True, check=False)
                return "commit:" + full.stdout.strip()
    r = tb.resolve_node_id(base)
    return r


def same_id(a: str, b: str) -> bool:
    if a == b:
        return True
    if a.startswith("commit:") and b.startswith("commit:"):
        x, y = a[7:], b[7:]
        return len(x) >= 7 and len(y) >= 7 and (x.startswith(y) or y.startswith(x))
    if a.startswith("release:") and b.startswith("release:"):
        return a[8:].lstrip("v") == b[8:].lstrip("v")
    if a.startswith("person:") and b.startswith("person:"):
        return a[7:].lower().lstrip("@") == b[7:].lower().lstrip("@")
    return False


def matches_any(cid: str, gold: list[str]) -> bool:
    return any(same_id(cid, g) for g in gold)


def recall(ids: list[str], gold: list[str]) -> float:
    if not gold:
        return 0.0
    return sum(1 for g in gold if any(same_id(i, g) for i in ids)) / len(gold)


def hit(ids: list[str], gold: list[str]) -> bool:
    return any(matches_any(i, gold) for i in ids)


def exact_match(item: dict, answer: str, cited: list[str]) -> bool:
    """Deterministic check that the answer names the gold fact."""
    text = answer or ""
    low = text.lower()
    cat = item["category"]
    if cat == "why":
        pr = next(g for g in item["gold_ids"] if g.startswith("pr:")).split(":")[1]
        return bool(re.search(rf"(?<![\d]){pr}(?![\d])", text)) or matches_any(f"pr:{pr}", cited)
    if cat == "revert":
        sha = next(g for g in item["gold_ids"] if g.startswith("commit:")).split(":")[1]
        prs = [g.split(":")[1] for g in item["gold_ids"] if g.startswith("pr:")]
        found = sha[:7] in low or any(matches_any(c, [f"commit:{sha}"]) for c in cited)
        found = found or any(re.search(rf"(?<![\d]){p}(?![\d])", text) for p in prs)
        return bool(found) and "revert" in low
    if cat == "owner":
        login = item["gold_logins"][0].lower()
        return login in low or matches_any(f"person:{login}", [c.lower() for c in cited])
    if cat == "release":
        v = re.escape(item["gold_answer"])
        return bool(re.search(rf"(?<![\d.])v?{v}(?![\d])", text))
    return False


JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "correct": {"type": "boolean"},
        "reason": {"type": "string"},
        "citations": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "supports": {"type": "boolean"}}, "required": ["id", "supports"]}},
    },
    "required": ["correct", "reason", "citations"],
}


def _evidence(tb: Toolbox, cid: str, limit: int = 2500) -> str:
    n = tb.store.get_node(cid)
    if n is None and cid.startswith("file:") and "@" in cid:
        n = tb.store.get_node(cid.split("@")[0])
    if n is None:
        if cid.startswith("commit:") and tb.clone:
            p = subprocess.run(["git", "-C", str(tb.clone), "show", "-s", "--format=%H%n%an %ad%n%B", cid[7:]],
                               capture_output=True, text=True, check=False)
            return p.stdout[:limit]
        return ""
    txt = f"{n.get('title') or ''}\n{n.get('body') or ''}"
    for c in (n.get("comments") or [])[:6]:
        txt += f"\ncomment: {(c.get('body') or '')[:400]}"
    return txt[:limit]


def judge(tb: Toolbox, item: dict, answer: str, cited: list[str], existing: dict[str, str | None]) -> dict[str, Any]:
    """LLM judge: is the answer correct given the gold evidence, and does each existing cited node support the answer?"""
    llm = get_llm()
    gold_ev = []
    for g in item["gold_ids"]:
        gold_ev.append(f"[{g}]\n{_evidence(tb, g, 1800)}")
    cited_ev = []
    for c in cited:
        real = existing.get(c)
        if real:
            cited_ev.append(f"[{c}]\n{_evidence(tb, c if tb.store.get_node(c) else real, 1500)}")
    prompt = f"""Question: {item['question']}

Gold answer (derived from the repository history): {item['gold_answer']}
Gold evidence ids: {', '.join(item['gold_ids'])}

Gold evidence:
{chr(10).join(gold_ev)}

Answer to judge:
{answer}

Evidence of the ids cited by the answer:
{chr(10).join(cited_ev) or '(no existing cited ids)'}

Tasks:
1. correct: true only if the answer states the gold fact (the right PR/issue and the reason, the reverting commit, the right person, or the right release) and does not contradict the gold evidence. An answer that says it could not find the information is not correct.
2. For each cited id listed above, supports: true if that evidence is relevant to and supports what the answer claims about it.
Return JSON."""
    res = llm.complete([{"role": "system", "content": "You are a strict grader of answers about repository history."},
                        {"role": "user", "content": prompt}], json_schema=JUDGE_SCHEMA)
    u = llm.usage()
    if not isinstance(res, dict):
        res = {"correct": False, "reason": "judge returned non-JSON", "citations": []}
    res["judge_usage"] = {"llm_calls": u["llm_calls"], "tokens": u["tokens"], "model": u["model"], "provider": u["provider"]}
    return res
