"""Build eval questions from REAL GitHub history.

Every item is derived mechanically from data GitHub returns (merged PRs and the issues
they close, revert commits, git blame, release notes). Questions are templates filled
with that real text; nothing is invented. Each gold label carries the GitHub URL it
came from so it can be checked by hand.

Usage: python -m eval.build_eval [--out eval/data/candidates.json]
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from eval.collect import blame, merged_prs
from eval.github import GitHub

REPOS = {
    "pallets/click": {"changelog": "CHANGES.md", "pkg_dirs": ("src/click/", "click/")},
    "encode/httpx": {"changelog": "CHANGELOG.md", "pkg_dirs": ("httpx/",)},
}

BOTS = {"dependabot", "pre-commit-ci", "github-actions", "codecov", "greenkeeper", "pyup-bot"}


def clean_md(s: str) -> str:
    s = s or ""
    s = re.sub(r"\{(?:issue|pr|commit|ghsa)\}`([^`]+)`", r"\1", s)
    s = re.sub(r"\{(?:meth|func|class|attr|data|exc|mod|ref)\}`([^`<]+)(?:<[^>]*>)?`", r"\1", s)
    s = re.sub(r":(?:issue|pr|commit):`([^`]+)`", r"\1", s)
    s = re.sub(r"\{(?:pep|rfc)\}`([^`<]+)(?:<[^>]*>)?`", r"PEP \1", s)
    s = re.sub(r"\{\w+\}`([^`<]+)(?:<[^>]*>)?`", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def strip_refs(s: str) -> str:
    """Remove issue/PR references so the question does not leak the gold ids."""
    s = re.sub(r"\{(?:issue|pr|commit|ghsa)\}`[^`]+`", "", s)
    s = re.sub(r"\(\s*(?:(?:Pull|PR|Issue)\s+)?(?:[\w.-]+/[\w.-]+)?#\d+(?:\s*[,;&]|\s+and)?(?:\s*(?:(?:Pull|PR|Issue)\s+)?(?:[\w.-]+/[\w.-]+)?#\d+)*\s*\)", "", s, flags=re.I)
    s = re.sub(r"\b[\w.-]+/[\w.-]+#\d+", "", s)
    s = re.sub(r"(?<![\w/])#\d+", "", s)
    s = re.sub(r"\bGH-\d+", "", s)
    s = clean_md(s)
    s = re.sub(r"\s+([,.;:])", r"\1", s)
    s = re.sub(r"[,;:](\s*[,.;:])+", ".", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip(" .,;") + ("." if s.strip() else "")


def is_bot(login: str | None) -> bool:
    return not login or login.endswith("[bot]") or login.lower() in BOTS


def src_files(pr: dict, pkg_dirs) -> list[str]:
    fs = [f for f in pr["files"]["nodes"] if f["path"].endswith(".py")
          and f["path"].startswith(tuple(pkg_dirs)) and not f["path"].endswith("__version__.py")]
    fs.sort(key=lambda f: -(f["additions"] + f["deletions"]))
    return [f["path"] for f in fs]


def why_items(gh: GitHub, repo: str, cfg: dict) -> list[dict]:
    out = []
    for pr in merged_prs(gh, repo):
        issues = pr["closingIssuesReferences"]["nodes"]
        if len(issues) != 1:
            continue
        files = src_files(pr, cfg["pkg_dirs"])
        if not files:
            continue
        iss = issues[0]
        title = clean_md(iss["title"]).strip()
        if len(title) < 12 or re.search(r"\b(release|changelog)\b", title, re.I):
            continue
        if re.search(r"#\d+", title):
            continue
        f = files[0]
        q = (f'In {repo}, the file `{f}` was changed by a merged pull request that resolved the issue '
             f'"{title}". Why was `{f}` changed, and what did that pull request do?')
        out.append({
            "repo": repo, "category": "why",
            "question": q,
            "gold_ids": [f"pr:{pr['number']}", f"issue:{iss['number']}"],
            "gold_answer": f"PR #{pr['number']} \"{clean_md(pr['title'])}\" resolved issue #{iss['number']} \"{title}\".",
            "gold_logins": [],
            "sources": [
                {"id": f"pr:{pr['number']}", "url": pr["url"], "title": pr["title"], "merged_at": pr["mergedAt"]},
                {"id": f"issue:{iss['number']}", "url": iss["url"], "title": iss["title"]},
            ],
            "context": {"file": f, "pr_body": (pr["body"] or "")[:1500], "issue_body": (iss["body"] or "")[:1500]},
            "sort_key": pr["mergedAt"] or "",
        })
    out.sort(key=lambda x: x["sort_key"], reverse=True)
    return out


REVERT_RE = re.compile(r"^Revert \"(.+)\"\s*(?:\(#(\d+)\))?\s*$")
REVERTS_SHA = re.compile(r"This reverts commit ([0-9a-f]{7,40})")


def revert_items(gh: GitHub, repo: str) -> list[dict]:
    out, seen = [], set()
    commits = gh.paginate(f"/repos/{repo}/commits", max_pages=40)
    for c in commits:
        msg = c["commit"]["message"]
        first = msg.split("\n")[0].strip()
        m = REVERT_RE.match(first)
        sha_m = REVERTS_SHA.search(msg)
        if not m or not sha_m:
            continue
        orig_subject = m.group(1)
        if orig_subject.startswith("Revert "):
            continue
        try:
            orig = gh.get(f"/repos/{repo}/commits/{sha_m.group(1)}")
        except Exception:
            continue
        if orig["commit"]["message"].split("\n")[0].strip() != orig_subject.strip():
            continue
        if orig_subject in seen:
            continue
        seen.add(orig_subject)
        pr_num = m.group(2)
        gold = [f"commit:{c['sha']}", f"commit:{orig['sha']}"]
        sources = [
            {"id": f"commit:{c['sha']}", "url": c["html_url"], "title": first, "message": msg[:1500]},
            {"id": f"commit:{orig['sha']}", "url": orig["html_url"], "title": orig_subject},
        ]
        if pr_num:
            gold.append(f"pr:{pr_num}")
            sources.append({"id": f"pr:{pr_num}", "url": f"https://github.com/{repo}/pull/{pr_num}"})
        body = msg.split("\n", 1)[1].strip() if "\n" in msg else ""
        reason = "\n".join(l for l in body.splitlines() if not l.startswith("This reverts commit")).strip()
        subj = clean_md(orig_subject).rstrip(".")
        q = f'In {repo}, was the change "{subj}" reverted? If it was, which commit reverted it and what reason was given?'
        out.append({
            "repo": repo, "category": "revert", "question": q, "gold_ids": gold,
            "gold_answer": f"Yes. Commit {c['sha'][:10]} \"{first}\" reverted commit {orig['sha'][:10]}."
                           + (f" Reason recorded: {reason[:500]}" if reason else ""),
            "gold_logins": [], "sources": sources,
            "context": {"revert_message": msg[:1500]},
            "sort_key": c["commit"]["committer"]["date"],
        })
    return out


def owner_items(gh: GitHub, repo: str, cfg: dict, max_files: int = 40) -> list[dict]:
    tree = gh.get(f"/repos/{repo}/git/trees/HEAD", {"recursive": "1"})
    head = gh.get(f"/repos/{repo}/commits/HEAD")["sha"]
    files = [t for t in tree["tree"] if t["type"] == "blob" and t["path"].endswith(".py")
             and t["path"].startswith(tuple(cfg["pkg_dirs"])) and "/test" not in t["path"]
             and t.get("size", 0) > 1500]
    files.sort(key=lambda t: -t.get("size", 0))
    out = []
    for t in files[:max_files]:
        path = t["path"]
        b = blame(gh, repo, path, ref=head)
        obj = b.get("object") or {}
        if "blame" not in obj:
            continue
        cnt: Counter = Counter()
        unknown = 0
        for r in obj["blame"]["ranges"]:
            n = r["endingLine"] - r["startingLine"] + 1
            login = ((r["commit"]["author"] or {}).get("user") or {}).get("login")
            if is_bot(login):
                unknown += n
            else:
                cnt[login] += n
        total = sum(cnt.values()) + unknown
        if not cnt or total == 0:
            continue
        ranked = cnt.most_common()
        top, top_n = ranked[0]
        second_n = ranked[1][1] if len(ranked) > 1 else 0
        if top_n < 1.5 * max(second_n, 1):
            continue  # no clear single top author; skip ambiguous files
        share = top_n / total
        out.append({
            "repo": repo, "category": "owner", "gold_ids": [f"person:{top}", f"file:{path}"],
            "question": (f"In {repo}, which GitHub user wrote the largest share of the lines currently in `{path}` "
                         f"(as of commit {head[:10]} on the default branch)?"),
            "gold_answer": f"{top} ({top_n} of {total} lines, {share:.0%}).",
            "gold_logins": [top],
            "sources": [{"id": f"file:{path}",
                         "url": f"https://github.com/{repo}/blame/{head}/{path}",
                         "blame_lines": {k: v for k, v in ranked[:6]}, "unattributed_or_bot_lines": unknown,
                         "total_lines": total, "ref": head}],
            "context": {},
            "sort_key": str(t.get("size", 0)),
        })
    return out


def release_items(gh: GitHub, repo: str, cfg: dict) -> list[dict]:
    text = gh.get_raw(repo, cfg["changelog"])
    releases = {r["tag_name"]: r for r in gh.paginate(f"/repos/{repo}/releases")}
    tags = {t["name"] for t in gh.paginate(f"/repos/{repo}/tags")}
    out = []
    version = None
    released = False
    prerelease_text: list[str] = []
    in_prerelease = False
    bullets: list[list[str]] = []  # [version, text]
    cur: list[str] | None = None
    for line in text.splitlines():
        if re.match(r"^(?:##\s+|Version\s+)v?\d", line):
            # any version heading ends the previous section; pre-releases (dev/a/b/rc) are not used
            if cur:
                bullets.append(cur)
            cur = None
            version = None
            in_prerelease = bool(re.search(r"\d\.?(?:dev|a|b|rc)\d*\b", line))
        elif in_prerelease:
            prerelease_text.append(line.strip())
        h = re.match(r"^(?:##\s+Version\s+|##\s+|Version\s+)v?(\d+\.\d+(?:\.\d+)?)(?![.\w])(.*)$", line)
        if h and re.search(r"\d(dev|a|b|rc)\d*\b", line):
            h = None
        if h:
            if cur:
                bullets.append(cur)
            cur = None
            version = h.group(1)
            released = "unreleased" not in h.group(2).lower()
            continue
        if version is None or not released:
            continue
        if re.match(r"^[-*]\s+", line):
            if cur:
                bullets.append(cur)
            cur = [version, re.sub(r"^[-*]\s+", "", line)]
        elif cur is not None and line.startswith(("  ", "\t")) and line.strip():
            cur[1] += " " + line.strip()
        elif cur is not None and not line.strip():
            bullets.append(cur)
            cur = None
    if cur:
        bullets.append(cur)
    # map PR/issue refs -> versions
    ref_versions: dict[str, set] = {}
    parsed = []
    for ver, b in bullets:
        refs = set(re.findall(r"\{(?:pr|issue)\}`#?(\d+)`", b)) | set(re.findall(r"(?<![\w/.-])#(\d+)", b))
        parsed.append((ver, b, refs))
        for r in refs:
            ref_versions.setdefault(r, set()).add(ver)
    for ver, b, refs in parsed:
        if not refs or any(len(ref_versions[r]) > 1 for r in refs):
            continue
        if ver not in releases and ver not in tags and f"v{ver}" not in tags:
            continue
        core = re.sub(r"\W+", " ", strip_refs(b)).strip().lower()
        if core and any(core in re.sub(r"\W+", " ", x).lower() for x in prerelease_text):
            continue  # first shipped in a pre-release; "first released version" would be ambiguous
        desc = strip_refs(b)
        if len(desc) < 40 or len(desc) > 400:
            continue
        tag = ver if ver in releases else (ver if ver in tags else f"v{ver}")
        gold = [f"release:{tag}"] + [f"pr:{r}" for r in sorted(refs)]
        src = [{"id": f"release:{tag}",
                "url": releases[ver]["html_url"] if ver in releases else f"https://github.com/{repo}/releases/tag/{tag}"}]
        src.append({"id": f"file:{cfg['changelog']}",
                    "url": f"https://github.com/{repo}/blob/HEAD/{cfg['changelog']}", "bullet": b[:600]})
        out.append({
            "repo": repo, "category": "release", "gold_ids": gold,
            "question": f'In {repo}, which released version first included this change: "{desc}"?',
            "gold_answer": f"{ver}", "gold_logins": [], "sources": src,
            "context": {"refs": sorted(refs)}, "sort_key": ver,
        })
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="eval/data/candidates.json")
    args = ap.parse_args()
    gh = GitHub()
    items = []
    for repo, cfg in REPOS.items():
        for fn in (lambda: why_items(gh, repo, cfg), lambda: revert_items(gh, repo),
                   lambda: owner_items(gh, repo, cfg), lambda: release_items(gh, repo, cfg)):
            got = fn()
            print(repo, got[0]["category"] if got else "-", len(got))
            items.extend(got)
    for i, it in enumerate(items):
        it["id"] = f"{it['repo'].split('/')[1]}-{it['category']}-{i:03d}"
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"items": items}, indent=2, ensure_ascii=False))
    print("total", len(items))


if __name__ == "__main__":
    main()
