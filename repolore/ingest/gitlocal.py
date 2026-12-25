"""Local git clone helpers (real git, blobless partial clone)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

RS = "\x1e"  # record separator
FS = "\x1f"  # field separator


class GitError(RuntimeError):
    pass


def git_env() -> dict[str, str]:
    """Environment for our git subprocesses. GIT_NO_LAZY_FETCH is dropped: a blobless partial clone
    needs lazy fetches (e.g. during checkout) until prefetch_blobs has downloaded the blobs."""
    env = dict(os.environ)
    env.pop("GIT_NO_LAZY_FETCH", None)
    return env


def git(repo_path: Path, *args: str, check: bool = True, timeout: int = 1800) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True, text=True, errors="replace", timeout=timeout, env=git_env(),
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()[:500]}")
    return proc.stdout


def prefetch_blobs(dest: Path, log=print) -> int:
    """Download all blobs missing from a blobless partial clone in ONE batch fetch.

    Without this, `git blame` lazily fetches missing blobs a few at a time, creating thousands of tiny
    pack files and making blame extremely slow. Returns the number of blobs requested.
    """
    missing = [
        line[1:].strip()
        for line in git(dest, "rev-list", "--objects", "--no-object-names", "--missing=print", "--all").splitlines()
        if line.startswith("?")
    ]
    if not missing:
        return 0
    log(f"prefetching {len(missing)} blobs into {dest}")
    proc = subprocess.run(
        ["git", "-C", str(dest), "fetch", "origin", "--stdin", "--no-tags", "--no-write-fetch-head"],
        input="\n".join(missing) + "\n", capture_output=True, text=True, env=git_env(), timeout=7200,
    )
    if proc.returncode != 0:
        # GitHub refuses to serve some blobs when they are requested by bare object id
        # ("bad revision ... did not send all necessary objects"), e.g. encode/httpx and
        # pallets/markupsafe. Fall back to refetching every ref without the blob filter.
        log(f"batch blob prefetch failed ({proc.stderr.strip().splitlines()[0][:200]}); "
            "refetching all refs without the blob filter")
        proc = subprocess.run(
            ["git", "-C", str(dest), "fetch", "--no-filter", "--refetch", "--tags", "origin",
             "+refs/heads/*:refs/remotes/origin/*"],
            capture_output=True, text=True, env=git_env(), timeout=7200,
        )
        if proc.returncode != 0:
            raise GitError(f"blob prefetch failed: {proc.stderr.strip()[:500]}")
        still = [l for l in git(dest, "rev-list", "--objects", "--no-object-names", "--missing=print", "--all").splitlines()
                 if l.startswith("?")]
        if still:
            raise GitError(f"blob prefetch incomplete: {len(still)} objects still missing after refetch")
    return len(missing)


def ensure_clone(clone_url: str, dest: Path, log=print) -> None:
    """Blobless clone (keeps full commit + tree history), then a batch prefetch of all blobs so that
    `git blame` / `git show` run locally and fast."""
    if (dest / ".git").exists() or (dest / "HEAD").exists():
        log(f"updating local clone {dest}")
        git(dest, "fetch", "--prune", "--tags", "origin", timeout=3600)
        # move the checked-out default branch forward if a working tree exists
        if (dest / ".git").exists():
            git(dest, "merge", "--ff-only", "@{u}", check=False)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        log(f"cloning {clone_url} -> {dest} (blobless)")
        # no checkout yet: checking out needs blobs, which are fetched in one batch below
        proc = subprocess.run(
            ["git", "clone", "--filter=blob:none", "--no-checkout", clone_url, str(dest)],
            capture_output=True, text=True, env=git_env(), timeout=3600,
        )
        if proc.returncode != 0:
            raise GitError(f"git clone failed: {proc.stderr.strip()[:500]}")
        prefetch_blobs(dest, log=log)
        git(dest, "checkout", "-q", default_branch_ref(dest))
        return
    prefetch_blobs(dest, log=log)


def default_branch_ref(dest: Path) -> str:
    out = git(dest, "symbolic-ref", "-q", "HEAD", check=False).strip()
    if out:
        return out
    out = git(dest, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", check=False).strip()
    return out or "HEAD"


def read_commits(dest: Path, since: str | None = None, limit: int | None = None) -> list[dict]:
    """All commits reachable from the default branch, newest first."""
    fmt = RS + FS.join(["%H", "%an", "%ae", "%aI", "%cn", "%ce", "%cI", "%P", "%s", "%b"])
    args = ["log", default_branch_ref(dest), f"--format={fmt}"]
    if since:
        args.append(f"--since={since}")
    if limit:
        args.append(f"-n{limit}")
    out = git(dest, *args)
    commits = []
    for rec in out.split(RS):
        if not rec.strip():
            continue
        parts = rec.split(FS)
        if len(parts) < 10:
            continue
        sha, an, ae, ad, cn, ce, cd, parents, subject, body = parts[:10]
        commits.append({
            "sha": sha.strip(), "author_name": an, "author_email": ae, "author_date": ad,
            "committer_name": cn, "committer_email": ce, "commit_date": cd,
            "parents": parents.split(), "subject": subject, "body": body.strip("\n"),
        })
    return commits


def read_commit_files(dest: Path, since: str | None = None, limit: int | None = None) -> dict[str, list[dict]]:
    """sha -> [{status, path, old_path}] from real git history (rename detection on)."""
    fmt = RS + "%H"
    args = ["log", default_branch_ref(dest), f"--format={fmt}", "--name-status", "-M", "-r", "--root"]
    if since:
        args.append(f"--since={since}")
    if limit:
        args.append(f"-n{limit}")
    out = git(dest, *args)
    result: dict[str, list[dict]] = {}
    for rec in out.split(RS):
        lines = [l for l in rec.split("\n") if l.strip()]
        if not lines:
            continue
        sha = lines[0].strip()
        files = []
        for line in lines[1:]:
            cols = line.split("\t")
            status = cols[0]
            if status.startswith(("R", "C")) and len(cols) >= 3:
                files.append({"status": status[0], "old_path": cols[1], "path": cols[2]})
            elif len(cols) >= 2:
                files.append({"status": status[0], "path": cols[1]})
        result[sha] = files
    return result


def blame_lines(dest: Path, path: str, start: int | None = None, end: int | None = None, ref: str = "HEAD") -> list[dict]:
    args = ["blame", "--line-porcelain"]
    if start is not None:
        args += ["-L", f"{start},{end if end is not None else start}"]
    args += [ref, "--", path]
    out = git(dest, *args)
    lines: list[dict] = []
    cur: dict | None = None
    for line in out.split("\n"):
        if not line:
            continue
        if line.startswith("\t"):
            if cur is not None:
                cur["text"] = line[1:]
                lines.append(cur)
                cur = None
            continue
        parts = line.split(" ")
        if len(parts) >= 3 and len(parts[0]) == 40 and parts[1].isdigit() and parts[2].isdigit():
            cur = {"sha": parts[0], "orig_line": int(parts[1]), "line": int(parts[2])}
        elif cur is not None:
            if line.startswith("author "):
                cur["author"] = line[7:]
            elif line.startswith("author-mail "):
                cur["email"] = line[12:].strip().strip("<>")
            elif line.startswith("summary "):
                cur["summary"] = line[8:]
    return lines


def file_log(dest: Path, path: str, follow: bool = True) -> list[dict]:
    fmt = RS + FS.join(["%H", "%an", "%ae", "%aI", "%s"])
    args = ["log", default_branch_ref(dest), f"--format={fmt}"]
    if follow:
        args.append("--follow")
    args += ["--", path]
    out = git(dest, *args, check=False)
    res = []
    for rec in out.split(RS):
        if not rec.strip():
            continue
        p = rec.split(FS)
        if len(p) < 5:
            continue
        res.append({"sha": p[0].strip(), "author_name": p[1], "author_email": p[2], "date": p[3], "subject": p[4].strip()})
    return res


def show_file(dest: Path, path: str, ref: str = "HEAD") -> str:
    return git(dest, "show", f"{ref}:{path}")


def list_tags(dest: Path) -> dict[str, str]:
    """tag name -> commit sha (peeled)."""
    out = git(dest, "for-each-ref", "refs/tags", "--format=%(refname:short)%1f%(*objectname)%1f%(objectname)")
    tags = {}
    for line in out.split("\n"):
        if not line.strip():
            continue
        name, peeled, obj = line.split(FS)
        tags[name] = peeled or obj
    return tags


def rev_list(dest: Path, rev: str, exclude: str | None = None) -> list[str]:
    args = ["rev-list", rev]
    if exclude:
        args.append(f"^{exclude}")
    return [l.strip() for l in git(dest, *args, check=False).split("\n") if l.strip()]
