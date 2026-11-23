#!/usr/bin/env python3
"""PreToolUse hook for Bash. Exit 2 blocks the command and shows the reason to the agent.

Blocks: gh pr review, gh pr merge, gh api with /reviews or /merge, push to main,
and posting a "/approve" or "/approve-protected" comment. Over-blocking (a quoted string that contains a
blocked phrase) is accepted: false blocks are cheap, a missed block is not.

Also blocks (review 20 Nov 2026, P1-2) any Write/Edit/MultiEdit/NotebookEdit of, and any Bash
command that writes, the three files the spend gate trusts: config/spend_ok.txt (the owner's
approvals), config/budget.yaml (the caps) and config/chips.yaml (the prices). A Bash command that
only reads them (cat, grep, git diff) passes. The launch itself also refuses when they differ
from HEAD (src/chipcast/spend.py). A shell command that builds the file name at run time, an
agent that commits as modimorph, and a session started outside this folder are not stopped here.

Build-phase exception (the owner, 17 Nov 2026): a plain push to main is allowed until the
tag v0.1.0 exists on origin. The hook asks `git ls-remote --tags origin v0.1.0`. Once
the tag exists, or when origin cannot be reached (fail closed), push to main is blocked
again. Force pushes, --all and --mirror stay blocked in every phase.
"""

import json
import os
import re
import shlex
import subprocess
import sys

# Files the spend gate trusts. A path that ends with one of these is protected, wherever the
# clone or worktree sits.
SPEND_CONFIG = ("config/spend_ok.txt", "config/budget.yaml", "config/chips.yaml")
SPEND_NAMES = ("spend_ok.txt", "budget.yaml", "chips.yaml")
_SPEND_REASON = (
    "writing config/spend_ok.txt, config/budget.yaml or config/chips.yaml is blocked: "
    "they set what a launch may spend and only the owner changes them"
)
WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")

# git's global options (before the subcommand). A rule that reads `git push` as two adjacent
# words misses `git -C dir push origin main` and `git -c k=v push` (issue #17, v0.1.1).
_GIT_OPT_WITH_ARG = ("-C", "-c")
_GIT_LONG_WITH_ARG = (
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--super-prefix",
    "--config-env",
    "--exec-path",
    "--attr-source",
)


def _tokens(seg):
    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def strip_git_globals(seg):
    """`seg` with git's global options removed: `git -C d -c k=v push x` -> `git push x`.

    Returns (normalized segment, the last `-C` directory or None). Only the words after the first
    `git` word are touched; a segment without a `git` word comes back unchanged. Over-matching
    is fine here: a wrong strip can only make the later rules see `git <subcommand>`.
    """
    toks = _tokens(seg)
    for i, tok in enumerate(toks):
        if tok == "git" or tok.endswith("/git"):
            break
    else:
        return seg, None
    j = i + 1
    cdir = None
    while j < len(toks) and toks[j].startswith("-"):
        o = toks[j]
        if o in _GIT_OPT_WITH_ARG:
            if o == "-C" and j + 1 < len(toks):
                cdir = toks[j + 1]
            j += 2
        elif o[:2] in _GIT_OPT_WITH_ARG and not o.startswith("--"):
            # attached form: -Cdir, -ck=v
            if o.startswith("-C"):
                cdir = o[2:]
            j += 1
        elif o.split("=", 1)[0] in _GIT_LONG_WITH_ARG:
            j += 1 if "=" in o else 2
        else:
            j += 1  # a flag such as --no-pager, -P, --bare, --no-replace-objects
    return " ".join([*toks[:i], "git", *toks[j:]]), cdir


def current_branch(cwd):
    try:
        out = subprocess.run(
            ["git", "-C", cwd or ".", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def build_phase_open(cwd):
    """True only while origin has no tag v0.1.0. Any error counts as closed."""
    try:
        out = subprocess.run(
            ["git", "-C", cwd or ".", "ls-remote", "--tags", "origin", "v0.1.0"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and out.stdout.strip() == ""


def protected_path(path, cwd):
    """The protected config file that `path` names (after resolving `..` and symlinks), or None."""
    if not path:
        return None
    full = os.path.realpath(os.path.join(cwd or ".", path))
    for rel in SPEND_CONFIG:
        if full == rel or full.endswith("/" + rel):
            return rel
    return None


_WRITE_VERBS = re.compile(
    r"\b(cp|mv|rm|ln|install|rsync|truncate|touch|patch|ed|ex|tee|dd|sponge|unlink|chmod|shred)\b"
    r"|\bsed\b[^;&|]*\s-[a-zA-Z]*i|\bperl\b[^;&|]*\s-[a-zA-Z]*i|\bawk\b[^;&|]*-i\b"
    r"|\bgit\s+(checkout|restore|apply|stash|reset|merge|rebase|cherry-pick|am|rm|mv)\b"
)
_INTERPRETER_WRITE = re.compile(
    r"\b(python3?|perl|ruby|node|uv)\b.*(write|open\(|-pi|\bcopy|\brename|\breplace)"
)
_READ_ONLY_GIT = re.compile(
    r"^\s*git\s+(commit|add|diff|log|show|status|blame|ls-files|ls-tree|cat-file)\b"
)


def spend_config_writes(cmd):
    """Reasons for a Bash command that may write one of the protected config files."""
    found = []
    whole = re.sub(r"\s+", " ", cmd)
    if (
        any(n in whole for n in SPEND_NAMES)
        and _INTERPRETER_WRITE.search(whole)
        and not _READ_ONLY_GIT.match(whole)
    ):
        found.append(_SPEND_REASON)
    for seg in re.split(r"[;&|\n]", cmd):
        s = re.sub(r"\s+", " ", strip_git_globals(seg)[0])
        if _READ_ONLY_GIT.match(s) and ">" not in s:
            continue
        named = [n for n in SPEND_NAMES if n in s]
        into_dir = re.search(
            r"\b(cp|mv|rm|ln|install|rsync|tar|unzip|git\s+(checkout|restore|stash|reset))\b[^;&|]*\bconfig/?(\s|$)",
            s,
        )
        if not named and not into_dir:
            continue
        redirect = re.search(
            r"(?<![0-9&<])>{1,2}\s*\S*(" + "|".join(SPEND_NAMES) + ")", s
        )
        if redirect or _WRITE_VERBS.search(s) or into_dir:
            found.append(_SPEND_REASON)
    return found


def reasons(cmd, cwd):
    c = re.sub(r"\s+", " ", cmd)
    found = []
    if re.search(r"\bgh\s+pr\s+review\b", c):
        found.append("gh pr review is blocked: only the owner approves")
    if re.search(r"\bgh\s+pr\s+merge\b", c):
        found.append("gh pr merge is blocked: only the owner merges")
    if re.search(r"\bgh\s+api\b", c) and re.search(r"/(reviews|merge)\b", c):
        found.append("gh api with /reviews or /merge is blocked")
    if re.search(r"\bgh\s+repo\s+create\b.*--push\b", c):
        found.append("gh repo create --push is blocked: main is already pushed")
    for raw_seg in re.split(r"[;&|\n]", cmd):
        seg, cdir = strip_git_globals(raw_seg)
        if not re.search(r"\bgit\s+push\b", seg):
            continue
        # `git -C <dir> push` acts on the repository in <dir>
        where = os.path.join(cwd or ".", cdir) if cdir else cwd
        if re.search(r"--(all|mirror)\b", seg):
            found.append("push --all or --mirror is blocked")
        elif re.search(r"(^|\s)(-f|--force\S*|--delete)(\s|$)", seg) or re.search(
            r"\s\+\S", seg
        ):
            found.append("force or delete push is blocked")
        elif (
            re.search(r"(^|[\s:/])(main|master)(\s|$)", seg)
            or current_branch(where) in ("main", "master")
        ) and not build_phase_open(where):
            found.append(
                "push to main is blocked: tag v0.1.0 exists on origin "
                "(or origin was unreachable)"
            )
    # `/approve` and `/approve-protected` (owner exception, 20 Nov 2026); GraphQL (addComment,
    # updateIssueComment) and curl to the API are comment channels too
    if re.search(r"/approve(-protected)?\b", c) and re.search(
        r"\bgh\s+(pr|issue)\s+comment\b|\bgh\s+api\b.*(comments|graphql)"
        r"|\bgh\s+pr\s+review\b|\bcurl\b.*api\.github\.com",
        c,
    ):
        found.append(
            "posting a /approve or /approve-protected comment is blocked: only the owner approves"
        )
    found += spend_config_writes(cmd)
    return found


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    tool = data.get("tool_name")
    inp = data.get("tool_input") or {}
    if tool in WRITE_TOOLS:
        path = inp.get("file_path") or inp.get("notebook_path") or inp.get("path")
        hit = protected_path(path, data.get("cwd"))
        if hit:
            print(
                f"BLOCKED by chipcast guard: {hit} is not writable by an agent: it sets "
                "what a launch may spend; only the owner changes it",
                file=sys.stderr,
            )
            return 2
        return 0
    if tool != "Bash":
        return 0
    r = reasons(inp.get("command", ""), data.get("cwd"))
    if r:
        print(
            "BLOCKED by chipcast guard: " + "; ".join(sorted(set(r))), file=sys.stderr
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
