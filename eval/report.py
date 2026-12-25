"""Aggregate eval/results/raw/*.jsonl into eval/results/<variant>__<repo>.json,
eval/results/summary.json and eval/REPORT.md.

python -m eval.report
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path

from eval.run_eval import load_items, raw_path, read_rows
from eval.variants import VARIANTS

ROOT = Path(__file__).parent
RESULTS = ROOT / "results"
REPOS = ["pallets/click", "encode/httpx"]
LABEL = {"dense": "(a) plain dense RAG", "hybrid": "(b) hybrid BM25+dense",
         "hybrid_graph": "(c) hybrid + graph expansion", "agent": "(d) full agent"}


def pct(xs):
    xs = list(xs)
    return round(100.0 * sum(xs) / len(xs), 1) if xs else None


def percentile(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 2)


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 2) if xs else None


def summarize(rows: list[dict]) -> dict:
    ok = [r for r in rows if not r.get("error")]
    judged = [r for r in ok if "judge_correct" in r]
    n_cit = sum(r.get("n_citations", 0) for r in ok)
    n_nonexist = sum(len(r.get("citations_nonexistent") or []) for r in ok)
    n_unsup = sum(len(r.get("citations_unsupported") or []) for r in judged)
    n_cit_judged = sum(r.get("n_citations", 0) for r in judged)
    usage = [r.get("usage") or {} for r in ok]
    by_cat = defaultdict(list)
    for r in ok:
        by_cat[r["category"]].append(r)
    return {
        "n_questions": len(rows),
        "n_answered": len(ok),
        "n_errors": len(rows) - len(ok),
        "errors": [{"id": r["id"], "error": " ".join(str(r.get("error") or "").split())} for r in rows if r.get("error")],
        "gold_citation_hit_rate": pct(bool(r.get("citation_hit")) for r in ok),
        "gold_citation_recall": pct(r.get("citation_recall", 0) for r in ok),
        "retrieval_hit_rate": pct(bool(r.get("retrieval_hit")) for r in ok),
        "retrieval_recall": pct(r.get("retrieval_recall", 0) for r in ok),
        "context_hit_rate": pct(bool(r.get("context_hit")) for r in ok),
        "context_recall": pct(r.get("context_recall", 0) for r in ok),
        "exact_id_match": pct(bool(r.get("exact_match")) for r in ok),
        "judge_correct": pct(bool(r.get("judge_correct")) for r in judged),
        "n_judged": len(judged),
        "correct_either": pct(bool(r.get("correct")) for r in ok),
        "citations_total": n_cit,
        "citations_nonexistent": n_nonexist,
        "citations_unsupported": n_unsup,
        "nonexistent_citation_rate": round(100.0 * n_nonexist / n_cit, 1) if n_cit else None,
        "hallucinated_citation_rate": round(100.0 * (n_nonexist + n_unsup) / n_cit_judged, 1) if n_cit_judged else None,
        "answers_without_citations": sum(1 for r in ok if not r.get("n_citations")),
        "latency_p50_s": percentile([r["latency_s"] for r in ok if r.get("latency_s") is not None], 0.5),
        "latency_p95_s": percentile([r["latency_s"] for r in ok if r.get("latency_s") is not None], 0.95),
        "llm_calls_per_question": mean(u.get("llm_calls") for u in usage),
        "tokens_per_question": mean(u.get("tokens") for u in usage),
        "models": sorted({f"{u.get('provider')}/{u.get('model')}" for u in usage if u.get("model")}),
        "by_category": {c: {"n": len(rs),
                            "judge_correct": pct(bool(r.get("judge_correct")) for r in rs if "judge_correct" in r),
                            "exact_id_match": pct(bool(r.get("exact_match")) for r in rs),
                            "gold_citation_hit_rate": pct(bool(r.get("citation_hit")) for r in rs)}
                        for c, rs in sorted(by_cat.items())},
    }


def fmt(x, suffix=""):
    return "n/a" if x is None else f"{x}{suffix}"


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    summary: dict = {"repos": {}, "overall": {}}
    all_rows: dict[str, list[dict]] = defaultdict(list)
    for repo in REPOS:
        items = load_items(repo)
        ids = {i["id"] for i in items}
        summary["repos"][repo] = {"n_items": len(items), "variants": {}}
        for v in VARIANTS:
            rows_by_id = read_rows(raw_path(v, repo))
            rows = [rows_by_id[i] for i in sorted(rows_by_id) if i in ids]
            missing = sorted(ids - {r["id"] for r in rows})
            s = summarize(rows) if rows else None
            if s is not None:
                s["missing_ids"] = missing
                s["complete"] = not missing and s["n_errors"] == 0
            summary["repos"][repo]["variants"][v] = s
            if rows:
                (RESULTS / f"{v}__{repo.replace('/', '__')}.json").write_text(json.dumps(
                    {"variant": v, "repo": repo, "summary": s, "rows": rows}, indent=1, ensure_ascii=False, default=str))
                all_rows[v].extend(rows)
    for v in VARIANTS:
        summary["overall"][v] = summarize(all_rows[v]) if all_rows[v] else None
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))

    L = ["# RepoLore evaluation report", ""]
    L.append("Every number below is computed by `python -m eval.report` from the raw per-question rows in "
             "`eval/results/raw/`. Questions come from `eval/data/questions.json` (built from real "
             "pallets/click and encode/httpx history; see `eval/data/SPOTCHECK.md`).")
    L.append("")
    L.append("Metrics:")
    L.append("- **Gold citation hit / recall**: the answer cites at least one / the share of the gold ids "
             "(the PR, issue, commit, person or release the question is about).")
    L.append("- **Retrieval hit / recall**: a gold id is among the retrieved nodes (top-10 search hits; for the "
             "agent, ids that appear in its tool arguments and result summaries). **Context** adds the graph "
             "neighbours given to variant (c).")
    L.append("- **Exact id match**: deterministic check that the answer names the gold fact (PR number, reverting "
             "commit or PR, GitHub login, or release version).")
    L.append("- **Judge correct**: an LLM judge, given the gold answer and the gold evidence, decides whether the "
             "answer states the gold fact.")
    L.append("- **Hallucinated citations**: cited ids that do not exist in the repo's graph/git history, plus "
             "existing cited ids the judge marked as not supporting the answer, divided by all citations.")
    L.append("- **Latency** is wall-clock time per question including provider retries/back-off. **LLM calls / "
             "tokens** count only the answering system, not the judge.")
    L.append("")
    for repo in REPOS + ["overall"]:
        block = summary["overall"] if repo == "overall" else summary["repos"][repo]["variants"]
        L.append(f"## {'Both repos' if repo == 'overall' else repo}")
        L.append("")
        L.append("| Variant | Answered | Gold cite hit | Gold cite recall | Retrieval hit | Context hit | Exact id match | Judge correct | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |")
        L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for v in VARIANTS:
            s = block.get(v)
            if not s:
                L.append(f"| {LABEL[v]} | not run | | | | | | | | | | |")
                continue
            n = f"{s['n_answered']}/{s['n_questions']}" + (f" ({s['n_errors']} errors)" if s["n_errors"] else "")
            if s.get("missing_ids"):
                n += f", {len(s['missing_ids'])} not run"
            L.append(
                f"| {LABEL[v]} | {n} | {fmt(s['gold_citation_hit_rate'], '%')} | {fmt(s['gold_citation_recall'], '%')} | "
                f"{fmt(s['retrieval_hit_rate'], '%')} | {fmt(s['context_hit_rate'], '%')} | {fmt(s['exact_id_match'], '%')} | "
                f"{fmt(s['judge_correct'], '%')} | {fmt(s['hallucinated_citation_rate'], '%')} | "
                f"{fmt(s['latency_p50_s'])} / {fmt(s['latency_p95_s'])} | {fmt(s['llm_calls_per_question'])} | "
                f"{fmt(s['tokens_per_question'])} |")
        L.append("")
        models = sorted({m for v in VARIANTS if block.get(v) for m in block[v]["models"]})
        if models:
            L.append(f"Models used: {', '.join(models)}.")
            L.append("")
        L.append("By category (judge correct / exact id match / gold citation hit):")
        L.append("")
        cats = sorted({c for v in VARIANTS if block.get(v) for c in block[v]["by_category"]})
        L.append("| Variant | " + " | ".join(cats) + " |")
        L.append("|---|" + "---|" * len(cats))
        for v in VARIANTS:
            s = block.get(v)
            if not s:
                continue
            cells = []
            for c in cats:
                b = s["by_category"].get(c)
                cells.append("n/a" if not b else f"{fmt(b['judge_correct'], '%')} / {fmt(b['exact_id_match'], '%')} / "
                                                     f"{fmt(b['gold_citation_hit_rate'], '%')} (n={b['n']})")
            L.append(f"| {LABEL[v]} | " + " | ".join(cells) + " |")
        L.append("")
        errs = [(v, e) for v in VARIANTS if block.get(v) for e in block[v]["errors"]]
        if errs:
            L.append("Errors:")
            L.append("")
            for v, e in errs:
                L.append(f"- {LABEL[v]} {e['id']}: {e['error']}")
            L.append("")
    (ROOT / "REPORT.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
