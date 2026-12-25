"""CODEOWNERS parsing and matching with GitHub semantics (last matching rule wins)."""
from __future__ import annotations

import re


def parse_codeowners(text: str) -> list[dict]:
    rules = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # strip inline comments preceded by whitespace
        line = re.split(r"\s+#", line, maxsplit=1)[0].strip()
        parts = line.split()
        if len(parts) < 2:
            continue
        rules.append({"pattern": parts[0], "owners": parts[1:], "lineno": lineno})
    return rules


def _pattern_to_regex(pattern: str) -> re.Pattern:
    p = pattern
    anchored_root = p.startswith("/")
    if anchored_root:
        p = p[1:]
    dir_only = p.endswith("/")
    if dir_only:
        p = p[:-1]
    has_slash = "/" in p
    out = ""
    i = 0
    while i < len(p):
        c = p[i]
        if c == "*":
            if p[i:i + 2] == "**":
                out += ".*"
                i += 2
                continue
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        else:
            out += re.escape(c)
        i += 1
    if anchored_root or has_slash:
        prefix = "^"
    else:
        prefix = "^(?:.*/)?"
    # a pattern naming a directory also owns everything under it
    suffix = "(?:/.*)?$"
    return re.compile(prefix + out + suffix)


def match_rule(rules: list[dict], path: str) -> dict | None:
    path = path.lstrip("/")
    matched = None
    for r in rules:
        try:
            if _pattern_to_regex(r["pattern"]).match(path):
                matched = r
        except re.error:
            continue
    return matched
