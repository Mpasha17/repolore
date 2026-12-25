"""Pick a balanced eval set from candidates, spread over time, and resolve gold ref types."""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from eval.github import GitHub

QUOTA = {
    "pallets/click": {"why": 26, "revert": 5, "owner": 9, "release": 15},
    "encode/httpx": {"why": 24, "revert": 3, "owner": 8, "release": 14},
}


def spread(items: list, n: int) -> list:
    if len(items) <= n:
        return list(items)
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def ref_type(gh: GitHub, repo: str, num: str) -> str:
    d = gh.get(f"/repos/{repo}/issues/{num}")
    return "pr" if "pull_request" in d else "issue"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", default="eval/data/candidates.json")
    ap.add_argument("--out", default="eval/data/selected.json")
    a = ap.parse_args()
    gh = GitHub()
    cands = json.loads(Path(a.candidates).read_text())["items"]
    groups = defaultdict(list)
    for it in cands:
        groups[(it["repo"], it["category"])].append(it)
    chosen = []
    title_count = Counter()
    for (repo, cat), items in groups.items():
        if cat == "why":
            # keep issue titles that are unique across the repo's merged PRs
            tc = Counter(i["sources"][1]["title"].strip().lower() for i in items)
            items = [i for i in items if tc[i["sources"][1]["title"].strip().lower()] == 1]
        chosen += spread(items, QUOTA[repo][cat])
    for it in chosen:
        if it["category"] == "release":
            new = []
            for g in it["gold_ids"]:
                if g.startswith("pr:"):
                    n = g.split(":")[1]
                    t = ref_type(gh, it["repo"], n)
                    new.append(f"{t}:{n}")
                    for s in it["sources"]:
                        pass
                else:
                    new.append(g)
            it["gold_ids"] = new
            for n in it["context"].get("refs", []):
                t = ref_type(gh, it["repo"], n)
                it["sources"].append({"id": f"{t}:{n}", "url": f"https://github.com/{it['repo']}/{'pull' if t == 'pr' else 'issues'}/{n}"})
    for i, it in enumerate(chosen):
        it["id"] = f"{it['repo'].split('/')[1]}-{it['category']}-{i:03d}"
        it.pop("sort_key", None)
    Path(a.out).write_text(json.dumps({"items": chosen}, indent=2, ensure_ascii=False))
    print(Counter((i["repo"], i["category"]) for i in chosen), len(chosen))


if __name__ == "__main__":
    main()
