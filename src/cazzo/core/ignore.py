from __future__ import annotations

import os
import re
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path


@dataclass
class IgnoreRule:
    source: str  # .cazzoignore | .gitignore | builtin
    lineno: int
    raw: str
    pattern: str
    negated: bool = False
    dir_only: bool = False
    anchored: bool = False  # starts with /
    has_slash: bool = False

    def describe(self) -> str:
        prefix = "!" if self.negated else ""
        return f"{self.source}:{self.lineno}: {prefix}{self.raw}"


DEFAULT_IGNORE_RULES = [
    IgnoreRule(source="builtin", lineno=0, raw=".cazzo/", pattern=".cazzo", negated=False, dir_only=True, anchored=False, has_slash=False),
    IgnoreRule(source="builtin", lineno=0, raw=".git/", pattern=".git", negated=False, dir_only=True, anchored=False, has_slash=False),
]


def _normalize_pattern(raw: str) -> str:
    p = raw.strip().replace("\\", "/")
    if p.startswith("./"):
        p = p[2:]
    while p.startswith("//"):
        p = p[1:]
    return p


def _parse_rule(line: str, source: str, lineno: int) -> IgnoreRule | None:
    # keep trailing spaces? gitignore trims trailing spaces unless escaped; we trim simply
    raw = line.rstrip("\n").rstrip("\r")
    if not raw.strip():
        return None
    if raw.lstrip().startswith("#"):
        return None
    s = raw.strip()
    negated = s.startswith("!")
    if negated:
        s = s[1:]
    s = s.replace("\\", "/")
    if s.startswith("./"):
        s = s[2:]
    anchored = s.startswith("/")
    if anchored:
        s = s.lstrip("/")
    dir_only = s.endswith("/")
    if dir_only:
        s = s.rstrip("/")
    has_slash = "/" in s
    if not s:
        return None
    return IgnoreRule(source=source, lineno=lineno, raw=s, pattern=s, negated=negated, dir_only=dir_only, anchored=anchored, has_slash=has_slash)


def load_ignore_rules(root: Path) -> list[IgnoreRule]:
    rules: list[IgnoreRule] = list(DEFAULT_IGNORE_RULES)
    for name in (".cazzoignore", ".gitignore"):
        p = root / name
        if not p.exists() or not p.is_file():
            continue
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            continue
        for i, line in enumerate(lines, start=1):
            r = _parse_rule(line, name, i)
            if r:
                rules.append(r)
    return rules


def load_ignore_patterns(root: Path) -> list[str]:
    # backward compat for existing callers
    pats = []
    for r in load_ignore_rules(root):
        p = r.pattern
        if r.dir_only:
            p = p + "/"
        if r.negated:
            p = "!" + p
        pats.append(p)
    return pats


def _match_segment(pattern: str, text: str) -> bool:
    # fnmatch with * and ?; treat as segment match
    return fnmatch(text, pattern)


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    # Convert gitignore-like glob to regex for a full path.
    i = 0
    out = ""
    while i < len(pattern):
        c = pattern[i]
        if c == "*":
            if i + 1 < len(pattern) and pattern[i + 1] == "*":
                # **
                if i + 2 < len(pattern) and pattern[i + 2] == "/":
                    out += "(?:.*/)?"
                    i += 3
                    continue
                if i + 2 == len(pattern):
                    out += ".*"
                    i += 2
                    continue
                out += ".*"
                i += 2
                continue
            else:
                out += "[^/]*"
                i += 1
                continue
        elif c == "?":
            out += "[^/]"
            i += 1
        elif c == "[":
            # simple char class pass-through until ]
            j = i + 1
            while j < len(pattern) and pattern[j] != "]":
                j += 1
            if j < len(pattern):
                out += pattern[i:j+1]
                i = j + 1
            else:
                out += re.escape(c)
                i += 1
        else:
            out += re.escape(c)
            i += 1
    return re.compile("^" + out + "$")


def _match_rule(rule: IgnoreRule, rel_path: str, is_dir: bool) -> bool:
    path = rel_path.replace("\\", "/").lstrip("/")
    if not path:
        return False
    pat = rule.pattern.replace("\\", "/")
    if not pat:
        return False

    # dir_only rules match directories and paths under them
    candidates = [path]
    if is_dir:
        candidates.append(path + "/")

    def match_one(pat: str, path: str) -> bool:
        if "**" in pat:
            rx = _glob_to_regex(pat)
            if rx.match(path):
                return True
            # if dir_only, allow prefix match
            if rule.dir_only and (path == pat or path.startswith(pat.rstrip("/") + "/")):
                return True
            return False
        if rule.anchored or rule.has_slash:
            # match from root
            if fnmatch(path, pat):
                return True
            if rule.dir_only and (path == pat or path.startswith(pat + "/")):
                return True
            # allow dir path
            if is_dir and fnmatch(path + "/", pat + "/"):
                return True
            return False
        else:
            # basename match anywhere
            name = path.rsplit("/", 1)[-1]
            if fnmatch(name, pat) or fnmatch(path, pat):
                return True
            if rule.dir_only and (path == pat or path.startswith(pat + "/") or name == pat):
                return True
            return False

    matched = match_one(pat, path)
    if not matched and rule.dir_only:
        # directory rule also matches descendants
        base = pat.rstrip("/")
        if rule.anchored or rule.has_slash:
            matched = path == base or path.startswith(base + "/")
        else:
            # any path segment named base
            parts = path.split("/")
            matched = any(part == base for part in (parts if is_dir else parts[:-1])) or path == base or path.startswith(base + "/") or ("/" + base + "/") in ("/" + path + "/")
    return matched


def is_ignored(rel_path: str, patterns: list[str] | list[IgnoreRule], is_dir: bool = False) -> bool:
    # compat: patterns may be strings
    if patterns and isinstance(patterns[0], IgnoreRule):
        rules = patterns  # type: ignore[assignment]
    else:
        # convert strings to basic rules (legacy)
        rules = []
        for i, raw in enumerate(patterns, start=1):  # type: ignore[arg-type]
            r = _parse_rule(("!" if str(raw).startswith("!") else "") + str(raw).lstrip("!"), "legacy", i)
            # better: parse original
            rr = _parse_rule(str(raw), "legacy", i)
            if rr:
                rules.append(rr)
    return explain_ignore(rel_path, rules, is_dir=is_dir).ignored


def explain_ignore(rel_path: str, rules: list[IgnoreRule], is_dir: bool = False):
    path = rel_path.replace("\\", "/").lstrip("/")
    class Result:
        pass
    res = Result()
    res.path = path
    res.ignored = False
    res.matched_rule = None
    res.negated = False
    res.source = None
    res.matches = []  # all matching rules in order

    # hard structural protection: .cazzo can never be unignored
    if path == ".cazzo" or path.startswith(".cazzo/"):
        res.ignored = True
        res.matched_rule = DEFAULT_IGNORE_RULES[0]
        res.negated = False
        res.source = "builtin"
        res.matches = [DEFAULT_IGNORE_RULES[0]]
        return res

    for rule in rules:
        if _match_rule(rule, path, is_dir=is_dir):
            res.matches.append(rule)
            # builtin/structural rule cannot be negated away
            if rule.source == "builtin" and rule.pattern == ".cazzo":
                res.ignored = True
                res.matched_rule = rule
                res.negated = False
                res.source = rule.source
                continue
            res.ignored = not rule.negated
            res.matched_rule = rule
            res.negated = rule.negated
            res.source = rule.source
    # final safety: never allow .cazzo
    if path == ".cazzo" or path.startswith(".cazzo/"):
        res.ignored = True
        res.negated = False
        res.source = "builtin"
    return res
