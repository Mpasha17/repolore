"""python -m repolore.ingest owner/name [--limit N] [--since ISO] [--data-dir DIR] [--no-index]"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .sync import sync


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m repolore.ingest", description="Sync a GitHub repo into RepoLore.")
    ap.add_argument("repo", help="owner/name")
    ap.add_argument("--limit", type=int, default=None, help="cap issues, PRs and commits (each)")
    ap.add_argument("--since", default=None, help="ISO date/datetime for incremental sync")
    ap.add_argument("--data-dir", default=None, help="data directory (default: ./data or $REPOLORE_DATA)")
    ap.add_argument("--no-index", action="store_true", help="skip building the retrieval index")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    if a.data_dir:
        os.environ["REPOLORE_DATA_DIR"] = a.data_dir
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    stats = sync(a.repo, token, since=a.since, limit=a.limit, verbose=not a.quiet, build_index=not a.no_index)
    json.dump(stats.to_dict(), sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
