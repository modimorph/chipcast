#!/usr/bin/env python3
"""PreToolUse hook for Bash. Exit 2 blocks the command and shows the reason to the agent.

Blocks: gh pr review, gh pr merge, gh api with /reviews or /merge, push to main,
and posting a "/approve" comment. Over-blocking (a quoted string that contains a
blocked phrase) is accepted: false blocks are cheap, a missed block is not.

Build-phase exception (the owner, 17 Nov 2026): a plain push to main is allowed until the
tag v0.1.0 exists on origin. The hook asks `git ls-remote --tags origin v0.1.0`. Once
the tag exists, or when origin cannot be reached (fail closed), push to main is blocked
again. Force pushes, --all and --mirror stay blocked in every phase.
"""

import json
import re
import subprocess
import sys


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
    for seg in re.split(r"[;&|\n]", cmd):
        if not re.search(r"\bgit\s+push\b", seg):
            continue
        if re.search(r"--(all|mirror)\b", seg):
            found.append("push --all or --mirror is blocked")
        elif re.search(r"(^|\s)(-f|--force\S*|--delete)(\s|$)", seg) or re.search(
            r"\s\+\S", seg
        ):
            found.append("force or delete push is blocked")
        elif (
            re.search(r"(^|[\s:/])(main|master)(\s|$)", seg)
            or current_branch(cwd) in ("main", "master")
        ) and not build_phase_open(cwd):
            found.append(
                "push to main is blocked: tag v0.1.0 exists on origin "
                "(or origin was unreachable)"
            )
    if re.search(r"/approve\b", c) and re.search(
        r"\bgh\s+(pr|issue)\s+comment\b|\bgh\s+api\b.*comments|\bgh\s+pr\s+review\b", c
    ):
        found.append("posting a /approve comment is blocked: only the owner approves")
    return found


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if data.get("tool_name") != "Bash":
        return 0
    cmd = (data.get("tool_input") or {}).get("command", "")
    r = reasons(cmd, data.get("cwd"))
    if r:
        print(
            "BLOCKED by chipcast guard: " + "; ".join(sorted(set(r))), file=sys.stderr
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
