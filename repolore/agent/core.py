"""Agentic GraphRAG question answering over a synced repo's history.

Flow: plan -> tool loop (JSON-action protocol over real tools) -> answer writer
with inline citations -> citation verification (existence + support) -> Answer.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Any, Callable

from repolore.agent.tools import TOOL_SPECS, ToolError, Toolbox, normalize_repo, run_tool
from repolore.llm import LLM, LLMError, get_llm

NOT_FOUND = "Not found in the history."

# Citation ids the writer may use:
#   issue:N, pr:N, commit:<sha>, file:<path>, person:<login>, label:<name>, release:<tag>
#   file:<path>@<sha>#L<start>-L<end>   (a line range of a file at a commit)
CITE_RE = re.compile(r"\[\[([^\n]+?)\]\]")


def _extract_cites(text: str) -> list[str]:
    """Extract individual citation ids from [[id]], [[a, b]], or [[a], [b]]."""
    out: list[str] = []
    for raw in CITE_RE.findall(text):
        for part in re.split(r"[,;]+", raw):
            cid = part.strip().strip("[]").strip()
            if cid:
                out.append(cid)
    return out
FILE_RANGE_RE = re.compile(r"^file:(?P<path>.+?)@(?P<sha>[0-9a-fA-F]{6,40})(?:#L(?P<s>\d+)(?:-L?(?P<e>\d+))?)?$")

EventFn = Callable[[dict], None]


def _emit(on_event: EventFn | None, ev: dict) -> None:
    if on_event is None:
        return
    try:
        on_event(ev)
    except Exception:
        pass


def _trunc(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[:n] + f" ...[truncated {len(s) - n} chars]"


def _dump(obj: Any, n: int = 6000) -> str:
    return _trunc(json.dumps(obj, ensure_ascii=False, default=str), n)


def _git_ok(tb: Toolbox, args: list[str]) -> bool:
    if tb.clone is None:
        return False
    return subprocess.run(["git", "-C", str(tb.clone), *args], capture_output=True).returncode == 0


# --------------------------------------------------------------------------
# Evidence notebook
# --------------------------------------------------------------------------
class Notebook:
    """Everything the tools actually returned, keyed by citable id."""

    def __init__(self, tb: Toolbox):
        self.tb = tb
        self.items: dict[str, dict] = {}

    def add(self, cid: str, type_: str, title: str, url: str, text: str, tool: str, full: bool = False) -> None:
        if not cid:
            return
        cur = self.items.get(cid)
        text = text or ""
        if cur is None:
            self.items[cid] = {"id": cid, "type": type_, "title": title or "", "url": url, "text": text,
                               "tools": [tool], "full": full}
            return
        if tool not in cur["tools"]:
            cur["tools"].append(tool)
        if title and not cur["title"]:
            cur["title"] = title
        if full and not cur["full"]:
            cur["text"] = text + ("\n" + cur["text"] if cur["text"] and cur["text"] not in text else "")
            cur["full"] = True
        elif text and text not in cur["text"]:
            cur["text"] = (cur["text"] + "\n" + text).strip()

    def url_for(self, cid: str) -> str:
        base = f"https://github.com/{self.tb.repo}"
        m = FILE_RANGE_RE.match(cid)
        if m:
            frag = ""
            if m.group("s"):
                frag = f"#L{m.group('s')}" + (f"-L{m.group('e')}" if m.group("e") and m.group("e") != m.group("s") else "")
            return f"{base}/blob/{m.group('sha')}/{m.group('path')}{frag}"
        kind, _, key = cid.partition(":")
        if kind == "issue":
            return f"{base}/issues/{key}"
        if kind == "pr":
            return f"{base}/pull/{key}"
        if kind == "commit":
            return f"{base}/commit/{key}"
        if kind == "file":
            head = self.tb.head_sha() if self.tb.clone else "HEAD"
            return f"{base}/blob/{head}/{key}"
        if kind == "person":
            return f"https://github.com/{key}"
        if kind == "release":
            return f"{base}/releases/tag/{key}"
        if kind == "label":
            return f"{base}/label/{key}"
        return base

    def node_text(self, n: dict) -> str:
        parts = []
        for k in ("title", "body", "created_at", "state"):
            if n.get(k):
                parts.append(f"{k}: {n[k]}")
        meta = n.get("meta") or n.get("meta_json")
        if meta:
            parts.append("meta: " + _dump(meta, 1500))
        if n.get("files_changed"):
            parts.append("files_changed: " + ", ".join(n["files_changed"]))
        for c in (n.get("comments") or [])[:40]:
            if isinstance(c, dict):
                who = c.get("author") or c.get("user")
                parts.append(f"comment by {who} at {c.get('created_at')}: {_trunc(str(c.get('body') or ''), 1500)}")
        return _trunc("\n".join(str(p) for p in parts), 8000)

    def _add_node_like(self, d: Any, tool: str, full: bool = False) -> None:
        if not isinstance(d, dict):
            return
        nid = d.get("id")
        if not isinstance(nid, str) or ":" not in nid:
            return
        typ = d.get("type") or nid.split(":", 1)[0]
        if full:
            text = self.node_text(d)
        else:
            text = "\n".join(str(d[k]) for k in ("title", "snippet", "subject", "body") if d.get(k))
        self.add(nid, typ, str(d.get("title") or d.get("subject") or ""), d.get("url") or self.url_for(nid), text, tool, full)

    _ID_RE = re.compile(r"^(issue:\d+|pr:\d+|commit:[0-9a-f]{6,40}|file:.+|person:.+|label:.+|release:.+)$")

    def _ids_in(self, obj: Any, tool: str, center: str | None = None) -> None:
        """Rows may only carry ids; fetch those nodes so they are citable with content."""
        ids: set[str] = set()

        def rec(x: Any) -> None:
            if isinstance(x, str) and self._ID_RE.match(x):
                ids.add(x)
            elif isinstance(x, dict):
                for v in x.values():
                    rec(v)
            elif isinstance(x, list):
                for v in x:
                    rec(v)

        rec(obj)
        edge_desc = _dump(obj, 600)
        for nid in ids:
            if nid == center or (nid in self.items and self.items[nid]["full"]):
                continue
            node = self.tb.get_node_raw(nid)
            if node:
                self._add_node_like(node, tool)
                if center:
                    self.add(nid, node.get("type") or nid.split(":")[0], "", self.url_for(nid),
                             f"graph relation with {center}: {edge_desc}", tool)

    def _add_commit_row(self, r: dict, tool: str, extra: str = "") -> None:
        self.add(f"commit:{r['sha']}", "commit", r.get("subject", ""),
                 r.get("url") or self.url_for(f"commit:{r['sha']}"),
                 f"commit {r['sha']} {r.get('date')} by {r.get('author')}: {r.get('subject')}{extra}", tool)

    def ingest(self, tool: str, args: dict, result: Any) -> None:
        if tool == "search" and isinstance(result, list):
            for h in result:
                self._add_node_like(h, tool)
            return
        if tool == "git_log" and isinstance(result, list):
            extra = f" (touched {args.get('path')})" if args.get("path") else ""
            for r in result:
                self._add_commit_row(r, tool, extra)
            return
        if tool == "find_files" and isinstance(result, list):
            for p in result:
                self.add(f"file:{p}", "file", p, self.url_for(f"file:{p}"), f"file path: {p}", tool)
            return
        if tool == "get_node" and isinstance(result, dict):
            node = result.get("node")
            self._add_node_like(node, tool, full=True)
            center = node.get("id") if isinstance(node, dict) else None
            for nb in result.get("neighbors") or []:
                self._neighbor(nb, center, tool)
            return
        if tool == "neighbors" and isinstance(result, dict):
            for nb in result.get("neighbors") or []:
                self._neighbor(nb, args.get("id"), tool)
            return
        if tool == "file_history" and isinstance(result, dict):
            path = result.get("path")
            if path:
                self.add(f"file:{path}", "file", path, self.url_for(f"file:{path}"), f"file path: {path}", tool)
            gh = result.get("graph_history") or []
            if isinstance(gh, dict):
                lines = []
                for c in (gh.get("commits") or [])[:60]:
                    prs = ", ".join(f"{p.get('id')} {p.get('title')!r}" + (
                        " closes " + ", ".join(i.get("id", "") for i in p.get("closes") or []) if p.get("closes") else "")
                        for p in c.get("prs") or [])
                    lines.append(f"{c.get('id')} {c.get('date')} by {c.get('author')}: {c.get('title')}"
                                 + (f" | PR: {prs}" if prs else ""))
                    self._add_node_like({"id": c.get("id"), "type": "commit", "title": c.get("title"), "url": c.get("url"),
                                         "created_at": c.get("date")}, tool)
                    for p in c.get("prs") or []:
                        self._add_node_like(dict(p, type="pr"), tool)
                        for i in p.get("closes") or []:
                            self._add_node_like(dict(i, type="issue"), tool)
                for key in ("prs", "issues", "prs_touching"):
                    for p in gh.get(key) or []:
                        self._add_node_like(p, tool)
                if path:
                    self.add(f"file:{path}", "file", path, self.url_for(f"file:{path}"),
                             f"history of {path} (commits that modified it, newest first):\n" + "\n".join(lines)
                             + "\nPRs touching it: " + ", ".join(f"{p.get('id')} {p.get('title')!r}" for p in (gh.get("prs_touching") or [])[:40]),
                             tool, full=True)
            else:
                for r in gh:
                    if isinstance(r, dict):
                        self._add_node_like(r, tool)
                        self._ids_in(r, tool, f"file:{path}")
            for r in result.get("git_log") or []:
                self._add_commit_row(r, tool, f" (touched {path})")
            return
        if tool == "blame" and isinstance(result, dict):
            path, ref = result.get("path"), result.get("ref")
            by_commit: dict[str, list[dict]] = {}
            for ln in result.get("lines") or []:
                by_commit.setdefault(ln["commit"], []).append(ln)
            for sha, lns in by_commit.items():
                nums = [l["line"] for l in lns]
                code = "\n".join(f"{l['line']}: {l.get('code', '')}" for l in lns)
                first = lns[0]
                self.add(f"commit:{sha}", "commit", first.get("summary", ""),
                         first.get("commit_url") or self.url_for(f"commit:{sha}"),
                         f"commit {sha} by {first.get('author')} on {first.get('date')}: {first.get('summary')}\n"
                         f"git blame shows it last changed {path} lines {min(nums)}-{max(nums)}:\n{code}", tool)
                cid = f"file:{path}@{sha}#L{min(nums)}-L{max(nums)}"
                self.add(cid, "file", f"{path} lines {min(nums)}-{max(nums)} as changed by {sha[:10]}",
                         self.url_for(cid), code, tool)
            if path and ref and result.get("lines"):
                nums = [l["line"] for l in result["lines"]]
                cid = f"file:{path}@{ref}#L{min(nums)}-L{max(nums)}"
                self.add(cid, "file", f"{path} lines {min(nums)}-{max(nums)} at {ref[:10]}", self.url_for(cid),
                         "\n".join(f"{l['line']}: {l.get('code', '')}" for l in result["lines"]), tool)
            return
        if tool == "read_file" and isinstance(result, dict):
            path, ref = result["path"], result["ref"]
            cid = f"file:{path}@{ref}#L{result['start']}-L{result['end']}"
            self.add(cid, "file", f"{path} lines {result['start']}-{result['end']} at {ref[:10]}", result["url"],
                     result.get("content", ""), tool, full=True)
            self.add(f"file:{path}", "file", path, self.url_for(f"file:{path}"), f"file path: {path}", tool)
            return
        if tool == "owners" and isinstance(result, dict):
            path = result.get("path")
            own = result.get("owners")
            self.add(f"file:{path}", "file", path, self.url_for(f"file:{path}"),
                     _owners_summary(path, own), tool, full=True)
            self._ids_in(own, tool, f"file:{path}")
            for c in result.get("top_commits_by_surviving_lines") or []:
                self.add(c["id"], "commit", c.get("subject", ""), self.url_for(c["id"]),
                         f"commit {c['sha']} by {c.get('author')} on {c.get('date')}: {c.get('subject')}; "
                         f"wrote {c.get('lines')} of the lines of {path} that survive at HEAD", tool)
            return

    def _neighbor(self, nb: Any, center: str | None, tool: str) -> None:
        if not isinstance(nb, dict):
            return
        for key in ("node", "neighbor", "dst_node", "src_node", "other"):
            self._add_node_like(nb.get(key), tool)
        self._add_node_like(nb, tool)
        self._ids_in(nb, tool, center)

    def render(self, budget: int = 60000) -> str:
        order = sorted(self.items.values(), key=lambda it: not it["full"])
        out, used = [], 0
        for it in order:
            block = f"### [{it['id']}] {it['title']}\nURL: {it['url']}\n{_trunc(it['text'], 5000 if it['full'] else 1500)}\n"
            if used + len(block) > budget:
                continue
            out.append(block)
            used += len(block)
        return "\n".join(out)

    def index(self) -> str:
        return "\n".join(f"- {it['id']}: {_trunc(it['title'], 120)}" for it in self.items.values())


# --------------------------------------------------------------------------
# Prompts / schemas
# --------------------------------------------------------------------------
def _owners_summary(path: str, own) -> str:
    if not isinstance(own, dict):
        return f"owners({path}) = {_dump(own, 3000)}"
    lines = [f"Ownership data for {path}:"]
    if own.get("codeowners_file"):
        lines.append(f"CODEOWNERS file: {own['codeowners_file']}; matching rule: {_dump(own.get('codeowners_rule'), 300)}; code owners: {own.get('codeowners')}")
    else:
        lines.append("This repository has no CODEOWNERS file, so no one is formally designated as owner.")
    total = own.get("blame_total_lines")
    lines.append(f"git blame at HEAD ({total} lines): share of surviving lines by author:")
    for b in (own.get("blame") or [])[:10]:
        lines.append(f"  {b.get('owner')}: {b.get('lines')} lines ({round(100 * (b.get('share') or 0), 1)}%)")
    lines.append("commits that modified the file, by author:")
    for c in (own.get("commits") or [])[:10]:
        lines.append(f"  {c.get('owner')}: {c.get('commits')} commits")
    lines.append("combined ranking (blame share, commit share, CODEOWNERS):")
    for c in (own.get("ranked") or [])[:10]:
        lines.append(f"  {c.get('owner')}: score {c.get('score')}, blame_lines {c.get('blame_lines')}, commits {c.get('commits')}")
    return "\n".join(lines)


def _tools_doc() -> str:
    return "\n".join(f"- {name}: {spec['description']}" for name, spec in TOOL_SPECS.items())


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "question_type": {"type": "string", "enum": ["why", "who-owns", "when-changed", "regression-hunt", "general"]},
        "sub_goals": {"type": "array", "items": {"type": "string"}},
        "entities": {"type": "object", "properties": {
            "files": {"type": "array", "items": {"type": "string"}},
            "symbols": {"type": "array", "items": {"type": "string"}},
            "refs": {"type": "array", "items": {"type": "string"}},
        }},
        "search_queries": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["question_type", "sub_goals", "search_queries"],
}

ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "actions": {"type": "array", "items": {"type": "object", "properties": {
            "tool": {"type": "string", "enum": list(TOOL_SPECS)},
            "args": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "k": {"type": "integer"},
                    "types": {"type": "array", "items": {"type": "string"}},
                    "id": {"type": "string"},
                    "edge_types": {"type": "array", "items": {"type": "string"}},
                    "direction": {"type": "string"},
                    "path": {"type": "string"},
                    "start": {"type": "integer"},
                    "end": {"type": "integer"},
                    "ref": {"type": "string"},
                    "limit": {"type": "integer"},
                    "grep": {"type": "string"},
                    "pattern": {"type": "string"},
                },
            },
        }, "required": ["tool", "args"]}},
        "done": {"type": "boolean"},
    },
    "required": ["thought", "actions", "done"],
}

WRITE_SCHEMA = {
    "type": "object",
    "properties": {
        "answer_markdown": {"type": "string"},
        "not_found": {"type": "boolean"},
        "quotes": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "quote": {"type": "string"}}, "required": ["id", "quote"]}},
    },
    "required": ["answer_markdown", "not_found", "quotes"],
}

VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "claims": {"type": "array", "items": {"type": "object", "properties": {
            "index": {"type": "integer"},
            "supported": {"type": "boolean"},
            "reason": {"type": "string"},
        }, "required": ["index", "supported", "reason"]}},
    },
    "required": ["claims"],
}

SYSTEM = (
    "You are RepoLore, an expert at explaining a GitHub repository's history from its real issues, "
    "pull requests, commits, reviews and code. You must be accurate: never guess, never rely on outside "
    "memory about the project, and only state what the retrieved evidence shows."
)


def _plan(llm: LLM, repo: str, question: str) -> dict:
    prompt = f"""Repository: {repo}
Question: {question}

Classify the question and plan how to answer it from the repo history.
- question_type: why (design rationale), who-owns (who wrote/maintains code), when-changed (when/which PR or commit changed something), regression-hunt (which change introduced a behaviour and whether it was reverted/fixed), general.
- sub_goals: 2-5 concrete investigation steps.
- entities: file paths, function/option/symbol names, issue/PR numbers mentioned or implied.
- search_queries: 2-4 short search queries to run against issues/PRs/commits.
Return JSON."""
    res = llm.complete([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], json_schema=PLAN_SCHEMA)
    if not isinstance(res, dict):
        raise LLMError("planner returned non-object JSON")
    return res


def _decide(llm: LLM, repo: str, question: str, plan: dict, trace: list[dict], nb: Notebook,
            step: int, max_steps: int, force: bool = False) -> dict:
    trace_txt = "\n".join(
        f"step {t['step']}: {t['tool']}({json.dumps(t['args'], ensure_ascii=False)}) -> {t['result_summary']}" for t in trace
    ) or "(none yet)"
    prompt = f"""Repository: {repo}
Question: {question}
Plan: {json.dumps(plan, ensure_ascii=False)}

Tools:
{_tools_doc()}

Tool calls so far:
{trace_txt}

Evidence collected so far (citable ids in brackets):
{nb.render(8000 if (llm.provider == "groq" or getattr(llm, "tight_context", False)) else 40000) or "(none)"}

You are at step {step} of at most {max_steps}.
Decide the next tool calls (1-3 per step) to fill the gaps, or set done=true when the evidence is sufficient to answer precisely, or when further calls would not help.
Guidance:
- Prefer opening the actual PR/issue (get_node) that explains a change over relying on search snippets.
- If search hits or neighbors show a PR that implemented a change (not only an issue or commit), open that PR with get_node so you can cite both the implementing PR and the motivating issue.
- For code questions, locate the lines (find_files, read_file) and blame them to find the commit, then find the PR that introduced that commit (get_node on the commit shows linked PRs).
- For "was it reverted" questions, look for reverts edges, and use search/git_log with "revert".
- Do not repeat a call with the same arguments.
- If the question names something that does not exist in this repo, confirm with searches and finish.
{"You stopped before investigating. Choose the most useful next tool calls now (done must be false)." if force else ""}
Return JSON: {{"thought": "...", "actions": [{{"tool": "...", "args": {{...}}}}], "done": false}}"""
    res = llm.complete([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], json_schema=ACTION_SCHEMA)
    if not isinstance(res, dict):
        raise LLMError("tool loop returned non-object JSON")
    return res


WRITER_RULES = """Writing rules:
- Answer ONLY from the evidence below. Do not use prior knowledge about the project.
- Every sentence and every bullet point that states a fact (a reason, a person, a date, a PR/issue/commit, a behaviour) must end with one or more citation markers of the form [[id]], using ids exactly as they appear in brackets in the evidence, e.g. [[pr:1234]] [[issue:99]], [[commit:<full sha>]], [[file:src/pkg/mod.py@<sha>#L10-L20]].
- Put each citation in its own [[id]] separated by a space (e.g. [[pr:3858]] [[issue:3822]]), never comma-separated or nested inside one bracket.
- Do not write uncited intro, transition, or summary sentences (such as "Recent changes include:" or "Based on the history..."); every sentence and every list item must carry its own [[id]] citation(s). Use a short markdown heading (## ...) if you want a section title.
- Only cite ids that appear in the evidence. Never invent ids, numbers or quotes.
- Be precise: name PR/issue/commit numbers, authors and dates as given in the evidence. A date called "merged" must be the merged_at value, not created_at. If merged_at is not in the evidence, do not state a merge date. Distinguish who opened a PR from who committed.
- Ownership questions: if the repo has no CODEOWNERS entry for the file, answer from the ownership data that was retrieved: who wrote most of the lines that survive at HEAD (git blame share) and who made most commits to the file, with the ranking numbers, citing the file node and the top commits. Say plainly that there is no CODEOWNERS file/rule if that is what the data shows. Do not say not found when ownership data is present.
- Prefer primary sources (the PR/issue that made a change, with its discussion) over release notes when both are in the evidence, and say which PR introduced the change.
- If the question asks why something was rewritten or changed, name the pull request that made that change when it is in the evidence, as well as the reason.
- If the question asks what changed or what was removed, list the concrete changes or removed APIs from the evidence. Do not stop at naming the commit or pull request.
- If the evidence does not answer the question, set not_found=true and answer_markdown="Not found in the history."
- Keep the answer concise (usually 1-3 short paragraphs or a short list).
- quotes: for each cited id, copy a short verbatim quote from that evidence item that supports your claim.
Return JSON."""


def _write(llm: LLM, repo: str, question: str, plan: dict, nb: Notebook, feedback: str | None = None) -> dict:
    prompt = f"""Repository: {repo}
Question: {question}
Question type: {plan.get("question_type")}

Evidence (citable ids in brackets):
{nb.render(10000 if (llm.provider == "groq" or getattr(llm, "tight_context", False)) else 60000)}

{WRITER_RULES}"""
    if feedback:
        prompt += f"\n\nA previous draft failed verification:\n{feedback}\nRewrite, removing or correcting unsupported claims."
    res = llm.complete([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], json_schema=WRITE_SCHEMA)
    if not isinstance(res, dict):
        raise LLMError("writer returned non-object JSON")
    return res


# --------------------------------------------------------------------------
# Verification
# --------------------------------------------------------------------------
def split_claims(md: str) -> list[str]:
    units: list[str] = []
    for line in md.splitlines():
        if not line.strip():
            units.append("")
            continue
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z(\[*])", line.strip())
        units.extend(p for p in parts if p.strip())
    return units


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


class Verifier:
    def __init__(self, tb: Toolbox, nb: Notebook):
        self.tb = tb
        self.nb = nb

    def canonical(self, cid: str) -> str | None:
        cid = cid.strip()
        m = FILE_RANGE_RE.match(cid)
        if m:
            try:
                sha = self.tb.resolve_ref(m.group("sha"))
            except ToolError:
                return None
            path = m.group("path")
            if not _git_ok(self.tb, ["cat-file", "-e", f"{sha}:{path}"]):
                return None
            if m.group("s"):
                n = len(self.tb.git("show", f"{sha}:{path}").splitlines())
                s = int(m.group("s"))
                e = int(m.group("e") or s)
                if s < 1 or e < s or s > n:
                    return None
            frag = ""
            if m.group("s"):
                frag = f"#L{m.group('s')}" + (f"-L{m.group('e')}" if m.group("e") else "")
            return f"file:{path}@{sha}{frag}"
        return self.tb.resolve_node_id(cid)

    def retrieved(self, cid: str, canon: str) -> bool:
        if cid in self.nb.items or canon in self.nb.items:
            return True
        m = FILE_RANGE_RE.match(canon)
        if m:
            path, sha = m.group("path"), m.group("sha")
            for k in self.nb.items:
                km = FILE_RANGE_RE.match(k)
                if km and km.group("path") == path and sha.startswith(km.group("sha")):
                    return True
                if k == f"file:{path}":
                    return True
            return False
        if canon.startswith("commit:"):
            sha = canon[7:]
            return any(k.startswith("commit:") and (sha.startswith(k[7:]) or k[7:].startswith(sha)) for k in self.nb.items)
        return False

    def evidence_text(self, cid: str, canon: str) -> str:
        texts = []
        for k in {cid, canon}:
            if k in self.nb.items:
                texts.append(self.nb.items[k]["text"])
        if canon.startswith("commit:"):
            sha = canon[7:]
            for k, it in self.nb.items.items():
                if k.startswith("commit:") and k != canon and (sha.startswith(k[7:]) or k[7:].startswith(sha)):
                    texts.append(it["text"])
            if self.tb.clone:
                try:
                    info = self.tb.commit_info(sha)
                    texts.append(f"{info['subject']}\n{info['body']}\nauthor: {info['author']}\ndate: {info['date']}\n"
                                 f"files: {', '.join(info['files'])}")
                except ToolError:
                    pass
        m = FILE_RANGE_RE.match(canon)
        if m:
            path, sha = m.group("path"), m.group("sha")
            for k, it in self.nb.items.items():
                km = FILE_RANGE_RE.match(k)
                if (km and km.group("path") == path) or k == f"file:{path}":
                    texts.append(it["text"])
            try:
                content = self.tb.git("show", f"{sha}:{path}").splitlines()
                if m.group("s"):
                    s = int(m.group("s"))
                    e = int(m.group("e") or s)
                    content = content[s - 1 : e]
                texts.append("\n".join(content))
            except ToolError:
                pass
        elif not self.nb.items.get(canon, {}).get("full"):
            node = self.tb.get_node_raw(canon)
            if node:
                texts.append(self.nb.node_text(node))
        return _trunc("\n".join(t for t in texts if t), 9000)


def _link(nb: Notebook, canon: str) -> str:
    url = nb.url_for(canon)
    m = FILE_RANGE_RE.match(canon)
    if m:
        label = m.group("path").split("/")[-1]
        if m.group("s"):
            label += f"#L{m.group('s')}" + (f"-L{m.group('e')}" if m.group("e") else "")
        label += f"@{m.group('sha')[:7]}"
    elif canon.startswith("pr:"):
        label = f"PR #{canon[3:]}"
    elif canon.startswith("issue:"):
        label = f"#{canon[6:]}"
    elif canon.startswith("commit:"):
        label = canon[7:14]
    else:
        label = canon
    return f"[{label}]({url})"


# --------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------
def ask(repo: str, question: str, max_steps: int = 8, on_event: EventFn | None = None) -> dict:
    t0 = time.perf_counter()
    repo = normalize_repo(repo)
    tb = Toolbox(repo)  # raises RepoNotSynced if there is no real DB
    llm = get_llm()  # raises LLMConfigError if no key
    max_steps = max(1, int(max_steps))
    max_calls = int(os.environ.get("REPOLORE_MAX_LLM_CALLS", str(max_steps + 6)))
    nb = Notebook(tb)
    steps: list[dict] = []
    trace: list[dict] = []

    def step_rec(thought: str, tool: str, args: dict, summary: str) -> dict:
        rec = {"step": len(steps) + 1, "thought": thought, "tool": tool, "args": args, "result_summary": summary}
        steps.append(rec)
        return rec

    # 1. plan
    plan = _plan(llm, repo, question)
    rec = step_rec("Plan the investigation.", "plan", {"question_type": plan.get("question_type")},
                   _dump({"sub_goals": plan.get("sub_goals"), "entities": plan.get("entities")}, 800))
    _emit(on_event, {"type": "plan", "plan": plan, **rec})

    # 2. seed retrieval with the planner's queries (real hybrid search)
    seen: set[str] = set()
    for q in (plan.get("search_queries") or [])[:3]:
        if isinstance(q, str) and q.strip():
            _exec(tb, nb, "search", {"query": q, "k": 8}, trace, step_rec, on_event, seen, "Seed search from the plan.")
    # open the best seed hits so the loop starts from full PR/issue/commit content, not snippets
    opened = 0
    for h in _top_seed_ids(nb):
        if opened >= 4:
            break
        before = len(trace)
        _exec(tb, nb, "get_node", {"id": h}, trace, step_rec, on_event, seen,
              "Open the full content of a top search hit.")
        if len(trace) > before and not trace[-1]["result_summary"].startswith(("error", "duplicate")):
            opened += 1
    # Open PRs that showed up as graph neighbors of those hits but were not opened in full.
    related = [cid for cid, it in nb.items.items() if cid.startswith("pr:") and not it.get("full")]
    opened_rel = 0
    for h in related:
        if opened_rel >= 2:
            break
        before = len(trace)
        _exec(tb, nb, "get_node", {"id": h}, trace, step_rec, on_event, seen,
              "Open a pull request linked from a top search hit.")
        if len(trace) > before and not trace[-1]["result_summary"].startswith(("error", "duplicate")):
            opened_rel += 1
    if re.search(r"\b(removed|deprecat\w*|changelog|release notes)\b", question, re.I) and tb.clone:
        changes = [p for p in tb.find_files("CHANGES.md") if p == "CHANGES.md" or p.endswith("/CHANGES.md")]
        if changes:
            _exec(tb, nb, "read_file", {"path": changes[0], "start": 1, "end": 90}, trace, step_rec, on_event, seen,
                  "Read the changelog for removals and deprecations.")
    for f in ((plan.get("entities") or {}).get("files") or [])[:2]:
        if isinstance(f, str) and f.strip():
            _exec(tb, nb, "find_files", {"pattern": f.strip().split("/")[-1]}, trace, step_rec, on_event, seen,
                  "Locate the file named in the question.")

    # a single file named in the question, used when the model omits the path argument
    default_path = None
    mentioned = [f.strip().lstrip("/") for f in ((plan.get("entities") or {}).get("files") or []) if isinstance(f, str)]
    mentioned += re.findall(r"[\w./-]+\.(?:py|rst|md|toml|cfg|txt|yml|yaml)", question)
    resolved = []
    for f in mentioned:
        for cand in tb.find_files(f.split("/")[-1]) if tb.clone else []:
            if cand == f or cand.endswith("/" + f) or "/" not in f:
                resolved.append(cand)
    if len(set(resolved)) == 1:
        default_path = resolved[0]
    elif mentioned:
        exact = [c for c in resolved if c in mentioned]
        if len(set(exact)) == 1:
            default_path = exact[0]

    # deterministic seeds by question type, using the real graph and git
    if default_path and plan.get("question_type") in ("who-owns", "when-changed", "regression-hunt", "why"):
        if plan.get("question_type") == "who-owns":
            _exec(tb, nb, "owners", {"path": default_path}, trace, step_rec, on_event, seen,
                  "Get ownership data for the file named in the question.")
        _exec(tb, nb, "file_history", {"path": default_path}, trace, step_rec, on_event, seen,
              "Get the change history of the file named in the question.")

    # 3. tool loop
    tool_steps = 0
    while tool_steps < max_steps and llm.calls < max_calls - 2:
        decision = _decide(llm, repo, question, plan, trace, nb, tool_steps + 1, max_steps)
        thought = str(decision.get("thought") or "")
        actions = decision.get("actions") or []
        if decision.get("done") and tool_steps == 0 and plan.get("question_type") != "general" and llm.calls < max_calls - 3:
            # Don't accept "done" before the loop has done any investigating of its own.
            decision = _decide(llm, repo, question, plan, trace, nb, 1, max_steps, force=True)
            thought = str(decision.get("thought") or thought)
            actions = decision.get("actions") or []
        if (decision.get("done") and not actions) or not actions:
            rec = step_rec(thought, "stop", {}, "Evidence judged sufficient." if decision.get("done") else "No further actions.")
            _emit(on_event, {"type": "stop", **rec})
            break
        tool_steps += 1
        for a in actions[:3]:
            if isinstance(a, dict):
                _exec(tb, nb, str(a.get("tool")), a.get("args") or {}, trace, step_rec, on_event, seen, thought,
                        default_path)
        if len(trace) >= 3 and all("duplicate" in t["result_summary"] for t in trace[-3:]):
            break

    # 4. write + verify (one rewrite allowed)
    verifier = Verifier(tb, nb)
    feedback = None
    final: dict | None = None
    for attempt in range(2):
        draft = _write(llm, repo, question, plan, nb, feedback)
        rec = step_rec("Write the answer from the evidence." if attempt == 0 else "Rewrite the answer after verification.",
                       "answer", {"attempt": attempt + 1}, _trunc(str(draft.get("answer_markdown", "")), 500))
        _emit(on_event, {"type": "answer", "draft": draft.get("answer_markdown"), **rec})
        final = _verify(llm, verifier, nb, question, draft)
        rec = step_rec("Verify every citation exists, was retrieved, and supports its claim.", "verify",
                       {"attempt": attempt + 1}, _dump(final["report"], 800))
        _emit(on_event, {"type": "verify", "report": final["report"], **rec})
        if final["ok"] or final["not_found"] or llm.calls >= max_calls:
            break
        feedback = final["feedback"]

    assert final is not None
    usage = llm.usage()
    answer = {
        "question": question,
        "answer_markdown": final["answer_markdown"],
        "citations": final["citations"],
        "steps": steps,
        "confidence": final["confidence"],
        "usage": {"llm_calls": usage["llm_calls"], "latency_s": round(time.perf_counter() - t0, 3),
                  "tokens": usage["tokens"], "provider": usage["provider"], "model": usage["model"],
                  "prompt_tokens": usage["prompt_tokens"], "completion_tokens": usage["completion_tokens"]},
        "question_type": plan.get("question_type"),
        "verification": final["report"],
    }
    _emit(on_event, {"type": "done", "answer": answer})
    return answer


def _top_seed_ids(nb: Notebook) -> list[str]:
    prs = [k for k, it in nb.items.items() if "search" in it["tools"] and k.startswith("pr:")]
    others = [k for k, it in nb.items.items() if "search" in it["tools"] and k.split(":")[0] in ("issue", "commit")]
    ordered: list[str] = []
    # Interleave top PRs and top issues/commits so implementing PRs get opened alongside motivating issues.
    for i in range(max(len(prs), len(others))):
        if i < len(prs):
            ordered.append(prs[i])
        if i < len(others):
            ordered.append(others[i])
    return ordered[:6]


def _summarize(tool: str, result: Any) -> str:
    if isinstance(result, list):
        if tool == "search":
            return f"{len(result)} hits: " + "; ".join(
                f"{h.get('id')} {_trunc(str(h.get('title') or ''), 70)}" for h in result[:8] if isinstance(h, dict))
        if tool == "git_log":
            return f"{len(result)} commits: " + "; ".join(f"{c['sha'][:8]} {c['subject'][:60]}" for c in result[:8])
        if tool == "find_files":
            return f"{len(result)} files: " + ", ".join(result[:15])
        return _dump(result, 400)
    if isinstance(result, dict):
        if tool == "get_node":
            n = result.get("node") or {}
            return f"{n.get('id')} {n.get('title')!r}; {len(result.get('neighbors') or [])} neighbors"
        if tool == "blame":
            cs = sorted({l["commit"][:8] for l in result.get("lines") or []})
            return f"blame {result.get('path')}: {len(result.get('lines') or [])} lines, commits {', '.join(cs[:10])}"
        if tool == "read_file":
            return f"read {result.get('path')}@{str(result.get('ref'))[:8]} L{result.get('start')}-L{result.get('end')}"
        if tool == "file_history":
            return (f"history of {result.get('path')}: {len(result.get('graph_history') or [])} graph rows, "
                    f"{len(result.get('git_log') or [])} commits")
        if tool == "owners":
            return _dump({"owners": result.get("owners"), "top": (result.get("top_commits_by_surviving_lines") or [])[:4]}, 500)
        if tool == "neighbors":
            return f"{len(result.get('neighbors') or [])} neighbors: " + _dump(result.get("neighbors"), 400)
    return _dump(result, 400)


def _exec(tb: Toolbox, nb: Notebook, tool: str, args: Any, trace: list[dict], step_rec, on_event, seen: set[str],
          thought: str, default_path: str | None = None) -> None:
    if not isinstance(args, dict):
        args = {}
    if tool in ("owners", "file_history", "blame", "read_file") and not args.get("path") and default_path:
        args = dict(args, path=default_path)
    if tool == "git_log" and not args.get("path") and default_path and not args.get("grep"):
        args = dict(args, path=default_path)
    key = tool + json.dumps(args, sort_keys=True, default=str)
    if key in seen:
        summary = "duplicate call skipped"
    else:
        seen.add(key)
        try:
            result = run_tool(tb, tool, args)
            if tool == "neighbors":
                result = {"neighbors": result}
            nb.ingest(tool, args, result)
            summary = _summarize(tool, result)
        except Exception as e:
            summary = f"error: {type(e).__name__}: {e}"
    rec = step_rec(thought, tool, args, summary)
    trace.append(rec)
    _emit(on_event, {"type": "tool", **rec})


def _verify(llm: LLM, v: Verifier, nb: Notebook, question: str, draft: dict) -> dict:
    md = str(draft.get("answer_markdown") or "").strip()
    report: dict[str, Any] = {"checked": [], "dropped": [], "invalid_citations": []}
    if draft.get("not_found") or not md or _norm(md).startswith("not found in the history"):
        report["result"] = "not_found"
        return {"ok": True, "not_found": True, "answer_markdown": NOT_FOUND, "citations": [], "confidence": 0.0,
                "report": report, "feedback": ""}

    quotes = {q.get("id"): q.get("quote", "") for q in draft.get("quotes") or [] if isinstance(q, dict)}
    units = split_claims(md)
    canon_map: dict[str, str | None] = {}

    def canon(cid: str) -> str | None:
        if cid not in canon_map:
            canon_map[cid] = v.canonical(cid)
        return canon_map[cid]

    candidates: list[tuple[int, str, list[tuple[str, str]]]] = []
    kept_plain: dict[int, str] = {}
    uncited = 0
    for i, u in enumerate(units):
        if not u:
            kept_plain[i] = u
            continue
        cids = _extract_cites(u)
        if not cids:
            if u.lstrip().startswith("#") or len(re.findall(r"\w+", u)) <= 4:
                kept_plain[i] = u
            else:
                uncited += 1
                report["dropped"].append({"claim": u, "reason": "no citation"})
            continue
        good: list[tuple[str, str]] = []
        bad: list[tuple[str, str]] = []
        for c in cids:
            cn = canon(c)
            if cn is None:
                bad.append((c, "does not exist"))
            elif not v.retrieved(c, cn):
                bad.append((c, "was not retrieved by any tool"))
            else:
                good.append((c, cn))
        for c, why in bad:
            report["invalid_citations"].append({"id": c, "reason": why})
        if not good:
            uncited += 1
            report["dropped"].append({"claim": u, "reason": "no valid citation: " + "; ".join(f"{c} {w}" for c, w in bad)})
            continue
        candidates.append((i, u, good))

    supported: dict[int, bool] = {}
    if candidates:
        blocks = []
        for i, u, good in candidates:
            ev = "\n\n".join(f"[{cn}] {nb.items.get(cn, {}).get('title', '')}\n{v.evidence_text(c, cn)}" for c, cn in good)
            claim = CITE_RE.sub("", u).strip()
            blocks.append(f"CLAIM {i}: {claim}\nCITED EVIDENCE:\n{_trunc(ev, 3500 if (llm.provider == "groq" or getattr(llm, "tight_context", False)) else 12000)}\n")
        prompt = f"""Question asked: {question}

For each claim below, decide whether its cited evidence supports it. Mark supported=false if the evidence does not state or directly imply the claim, if the claim attributes a change to the wrong PR/issue/commit/person, if numbers or dates disagree, or if the claim goes beyond the evidence. Paraphrase is fine. Be strict.

Evidence index (context only; a claim must be supported by its own cited evidence):
{_trunc(nb.index(), 1500 if (llm.provider == "groq" or getattr(llm, "tight_context", False)) else 4000)}

{chr(10).join(blocks)}

Return JSON: {{"claims": [{{"index": <claim number>, "supported": true/false, "reason": "..."}}]}}"""
        res = llm.complete([{"role": "system", "content": "You are a strict fact checker for citations."},
                            {"role": "user", "content": prompt}], json_schema=VERIFY_SCHEMA)
        for c in (res.get("claims") if isinstance(res, dict) else []) or []:
            if isinstance(c, dict) and "index" in c:
                supported[int(c["index"])] = bool(c.get("supported"))
                report["checked"].append({"index": int(c["index"]), "supported": bool(c.get("supported")),
                                          "reason": c.get("reason")})

    out_units: dict[int, str] = dict(kept_plain)
    citations: list[dict] = []
    seen_c: set[str] = set()
    n_ok = 0
    for i, u, good in candidates:
        if not supported.get(i, False):
            reason = next((c["reason"] for c in report["checked"] if c["index"] == i), "not confirmed by verifier")
            report["dropped"].append({"claim": u, "reason": f"unsupported: {reason}"})
            continue
        n_ok += 1
        text = u
        links = []
        good_map = {c: cn for c, cn in good}
        for c, cn in good:
            links.append(_link(nb, cn))
            if cn in seen_c:
                continue
            seen_c.add(cn)
            it = nb.items.get(cn) or nb.items.get(c) or {}
            node = None
            if not it.get("title") and not FILE_RANGE_RE.match(cn):
                node = nb.tb.get_node_raw(cn)
            title = it.get("title") or (node or {}).get("title") or cn
            quote = quotes.get(c) or quotes.get(cn) or ""
            ev = v.evidence_text(c, cn)
            if quote and _norm(quote) not in _norm(ev):
                quote = ""
            if not quote:
                src = (it.get("text") or ev).strip()
                quote = _trunc(src.splitlines()[0] if src else "", 240)
            citations.append({"id": cn, "type": "file" if cn.startswith("file:") else cn.split(":")[0],
                              "title": title, "url": nb.url_for(cn), "quote": quote})
        # Replace mid-sentence [[...]] inline; collect end-of-sentence citations into trailing (...)
        inline_used: set[str] = set()
        def _repl(match: re.Match) -> str:
            after = CITE_RE.sub("", text[match.end():]).strip()
            # If only punctuation remains after this marker, move it to the trailing (...) block.
            if not after or re.fullmatch(r"[.,;:!?)]+", after):
                return ""
            cids_here = [good_map[x] for x in _extract_cites(match.group(0)) if x in good_map]
            if not cids_here:
                return ""
            inline_used.update(cids_here)
            return " ".join(_link(nb, cn) for cn in dict.fromkeys(cids_here))

        text = CITE_RE.sub(_repl, text)
        # Clean up duplicated "PR [PR #123]" -> "[PR #123]" when replaced inline
        text = re.sub(r"\bPR\s+\[PR #", "[PR #", text)
        text = re.sub(r"\s{2,}", " ", text)
        text = re.sub(r"\s+([.,;:!?])", r"\1", text).rstrip()
        trailing = [_link(nb, cn) for _, cn in good if cn not in inline_used]
        if trailing:
            link_txt = " ".join(dict.fromkeys(trailing))
            m = re.search(r"([.!?])$", text)
            if m:
                body = text[: m.start()].rstrip().rstrip(",").rstrip()
                text = body + f" ({link_txt})" + m.group(1)
            else:
                body = text.rstrip(",").rstrip()
                text = f"{body} ({link_txt})"
        out_units[i] = text

    if n_ok == 0:
        report["result"] = "nothing_supported"
        return {"ok": False, "not_found": False, "answer_markdown": NOT_FOUND, "citations": [], "confidence": 0.0,
                "report": report, "feedback": _dump(report["dropped"], 3000)}

    answer_md = "\n".join(out_units[i] for i in sorted(out_units)).strip()
    # Writers sometimes echo raw ids such as pr:3902 in prose. Turn those into numbers.
    answer_md = re.sub(r"(?<![\w/])pr:(\d+)\b", r"#\1", answer_md)
    answer_md = re.sub(r"(?<![\w/])issue:(\d+)\b", r"#\1", answer_md)
    answer_md = re.sub(r"\n{3,}", "\n\n", answer_md)
    dropped = len(report["dropped"])
    ratio = n_ok / max(1, n_ok + dropped)
    conf = round(min(0.95, 0.45 + 0.5 * ratio), 2)
    if dropped:
        answer_md += f"\n\n_{dropped} claim(s) were removed because the retrieved evidence did not support them._"
    report["result"] = "verified" if not dropped else "partially_verified"
    return {"ok": dropped == 0, "not_found": False, "answer_markdown": answer_md, "citations": citations,
            "confidence": conf, "report": report, "feedback": _dump(report["dropped"], 3000)}
