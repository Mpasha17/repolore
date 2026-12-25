"""Run the RepoLore eval: four variants on the same real-history questions.

python -m eval.run_eval --variant dense --repo pallets/click [--limit N] [--sleep S] [--no-judge]

Results are appended to eval/results/raw/<variant>__<owner>__<name>.jsonl after every
question, so an interrupted run resumes where it stopped. Errors are recorded, not hidden,
and errored questions are retried on the next run.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import traceback
from pathlib import Path

from eval.metrics import canon_id, exact_match, hit, judge, recall
from eval.variants import VARIANTS, run_variant
from repolore.agent.tools import Toolbox

ROOT = Path(__file__).parent


def load_items(repo: str | None) -> list[dict]:
    items = json.loads((ROOT / "data" / "questions.json").read_text())["items"]
    return [i for i in items if repo is None or i["repo"] == repo]


def raw_path(variant: str, repo: str) -> Path:
    p = ROOT / "results" / "raw"
    p.mkdir(parents=True, exist_ok=True)
    return p / f"{variant}__{repo.replace('/', '__')}.jsonl"


def read_rows(path: Path) -> dict[str, dict]:
    """Latest row per question id."""
    out: dict[str, dict] = {}
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        if line.strip():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue  # a torn last line from an interrupted write
            out[r["id"]] = r
    return out


def done_ids(path: Path, need_judge: bool) -> set[str]:
    return {k for k, r in read_rows(path).items()
            if not r.get("error") and (not need_judge or "judge_correct" in r)}


def score(tb: Toolbox, item: dict, res: dict, use_judge: bool) -> dict:
    gold = item["gold_ids"]
    cited_raw = [str(c.get("id", "")) for c in res.get("citations") or []]
    existing: dict[str, str | None] = {c: canon_id(tb, c) for c in cited_raw}
    cited = [existing[c] or c for c in cited_raw]
    retrieved = [canon_id(tb, r) or r for r in res.get("retrieved_ids") or []]
    context = [canon_id(tb, r) or r for r in res.get("context_ids") or []]
    row = {
        "cited_ids": cited_raw,
        "cited_existing": {c: existing[c] for c in cited_raw},
        "citation_hit": hit(cited, gold),
        "citation_recall": recall(cited, gold),
        "retrieval_recall": recall(retrieved, gold),
        "retrieval_hit": hit(retrieved, gold),
        "context_recall": recall(context, gold),
        "context_hit": hit(context, gold),
        "exact_match": exact_match(item, res.get("answer_markdown", ""), cited),
    }
    nonexistent = [c for c in cited_raw if existing[c] is None]
    unsupported: list[str] = []
    if use_judge:
        j = judge(tb, item, res.get("answer_markdown", ""), cited_raw, existing)
        row["judge_correct"] = bool(j.get("correct"))
        row["judge_reason"] = j.get("reason")
        sup = {str(c.get("id")): bool(c.get("supports")) for c in j.get("citations") or []}
        for c in cited_raw:
            if existing[c] is not None and sup.get(c) is False:
                unsupported.append(c)
        row["judge_usage"] = j.get("judge_usage")
        row["citations_unsupported"] = unsupported
    row["citations_nonexistent"] = nonexistent
    row["n_citations"] = len(cited_raw)
    row["n_bad_citations"] = len(nonexistent) + len(unsupported)
    row["correct"] = bool(row["exact_match"] or row.get("judge_correct", False))
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", required=True, choices=VARIANTS)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--sleep", type=float, default=float(os.environ.get("REPOLORE_EVAL_SLEEP", "0")),
                    help="seconds to wait between questions (free-tier throttling)")
    ap.add_argument("--ids", default=None, help="comma-separated question ids to run")
    a = ap.parse_args()
    items = load_items(a.repo)
    if a.ids:
        want = set(a.ids.split(","))
        items = [i for i in items if i["id"] in want]
    if a.limit:
        items = items[: a.limit]
    path = raw_path(a.variant, a.repo)
    done = done_ids(path, not a.no_judge)
    previous = read_rows(path)
    tb = Toolbox(a.repo)
    for n, item in enumerate(items, 1):
        if item["id"] in done:
            continue
        t0 = time.perf_counter()
        row = {"id": item["id"], "repo": item["repo"], "category": item["category"], "variant": a.variant,
               "question": item["question"], "gold_ids": item["gold_ids"], "gold_answer": item["gold_answer"]}
        prev = previous.get(item["id"])
        if prev and prev.get("answer_markdown") is not None and (prev.get("judge_error") or prev.get("error")) and not a.no_judge:
            # The answer was produced earlier but judging failed (e.g. provider rate limit):
            # keep the real answer and only rerun scoring/judging.
            res = {k: prev.get(k) for k in ("answer_markdown", "citations", "retrieved_ids", "context_ids",
                                           "usage", "latency_s", "confidence", "steps") if k in prev}
        else:
            try:
                res = run_variant(item["repo"], item["question"], a.variant)
            except Exception as e:  # noqa: BLE001 - recorded, retried on the next run
                row["error"] = f"{type(e).__name__}: {e}"
                row["traceback"] = traceback.format_exc()[-2000:]
                row["latency_s"] = round(time.perf_counter() - t0, 3)
                res = None
        if res is not None:
            row.update({k: res.get(k) for k in ("answer_markdown", "citations", "retrieved_ids", "context_ids",
                                                "usage", "latency_s", "confidence", "steps") if k in res})
            try:
                row.update(score(tb, item, res, not a.no_judge))
            except Exception as e:  # noqa: BLE001 - recorded, judging retried on the next run
                row["judge_error"] = f"{type(e).__name__}: {e}"
                row["error"] = row["judge_error"]
                row["traceback"] = traceback.format_exc()[-2000:]
        with path.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        flag = row.get("error") or ("correct" if row.get("correct") else "wrong")
        print(f"[{a.variant} {a.repo}] {n}/{len(items)} {item['id']}: {flag} "
              f"cite_hit={row.get('citation_hit')} judge={row.get('judge_correct')} {row.get('latency_s')}s", flush=True)
        if a.sleep:
            time.sleep(a.sleep)


if __name__ == "__main__":
    main()
