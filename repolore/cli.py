"""RepoLore command line: repolore sync owner/name, repolore ask owner/name "question"."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys


def _github_token() -> str | None:
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok
    try:
        p = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _sync(args) -> int:
    from repolore.agent.tools import normalize_repo

    repo = normalize_repo(args.repo)
    try:
        from repolore.ingest import sync
    except ImportError:
        try:
            from repolore.ingest.sync import sync
        except ImportError as e:
            print(f"error: the ingest module is not available: {e}", file=sys.stderr)
            return 2
    stats = sync(repo, _github_token(), since=args.since, limit=args.limit)
    if hasattr(stats, "__dict__") and not isinstance(stats, dict):
        stats = {k: v for k, v in vars(stats).items() if not k.startswith("_")}
    print(json.dumps(stats, indent=2, default=str))
    return 0


def _ask(args) -> int:
    from repolore.agent import ask
    from repolore.agent.tools import RepoNotSynced
    from repolore.llm import LLMError

    events: list[dict] = []

    def on_event(ev: dict) -> None:
        events.append(ev)
        if args.verbose and ev.get("type") != "done":
            print(f"[{ev.get('step')}] {ev.get('tool')}: {ev.get('result_summary')}", file=sys.stderr, flush=True)

    try:
        ans = ask(args.repo, args.question, max_steps=args.max_steps, on_event=on_event)
    except (RepoNotSynced, LLMError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(ans, indent=2, ensure_ascii=False, default=str))
        return 0
    print(ans["answer_markdown"])
    print()
    if ans["citations"]:
        print("Citations:")
        for c in ans["citations"]:
            title = f" - {c['title']}" if c.get("title") and c["title"] != c["id"] else ""
            print(f"  - {c['id']}{title}\n    {c['url']}")
            if c.get("quote"):
                print(f"    \"{c['quote'][:200]}\"")
        print()
    print(f"Confidence: {ans['confidence']}  (type: {ans.get('question_type')})")
    u = ans["usage"]
    print(f"LLM: {u.get('provider')}/{u.get('model')}  calls: {u['llm_calls']}  tokens: {u['tokens']}  latency: {u['latency_s']}s")
    if not args.no_trace:
        print("\nSteps:")
        for s in ans["steps"]:
            a = json.dumps(s["args"], ensure_ascii=False) if s["args"] else ""
            print(f"  {s['step']:>2}. {s['tool']} {a}")
            if s.get("thought") and s["tool"] not in ("plan",):
                print(f"      thought: {s['thought'][:200]}")
            print(f"      -> {s['result_summary'][:300]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="repolore", description="Agentic GraphRAG over a GitHub repo's history.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync", help="sync a repo's real history from GitHub into data/<owner>__<name>/")
    s.add_argument("repo")
    s.add_argument("--since", default=None)
    s.add_argument("--limit", type=int, default=None)
    s.set_defaults(fn=_sync)
    a = sub.add_parser("ask", help="ask a question about a synced repo")
    a.add_argument("repo")
    a.add_argument("question")
    a.add_argument("--max-steps", type=int, default=8)
    a.add_argument("--json", action="store_true", help="print the full Answer as JSON")
    a.add_argument("--no-trace", action="store_true", help="hide the step trace")
    a.add_argument("-v", "--verbose", action="store_true", help="stream steps to stderr as they happen")
    a.set_defaults(fn=_ask)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
