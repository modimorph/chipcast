#!/usr/bin/env python3
"""Approval gate (DECISIONS 17 Nov 2026). Passes only when a comment by `modimorph` on the PR has
a body that is exactly `/approve <head sha>` for the CURRENT head SHA (full 40 hex characters).

    uv run python gates/check_approval.py --repo OWNER/NAME --pr N --sha <head sha>
    uv run python gates/check_approval.py --comments-file comments.json --sha <head sha>

A push changes the head SHA, so an old approval no longer matches (stale approvals die by
construction). Comments are read with `gh api` (the caller's token). Only the user's own
`modimorph` login counts; a bot or another login with the same body does not.
The workflow `approval.yml` runs this and posts the commit status `approval` on the PR head.
Agents never post the comment (the repo hook blocks it; residual risk R15).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

APPROVER = "modimorph"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def approved(
    comments: list[dict], head_sha: str, approver: str = APPROVER
) -> tuple[bool, str]:
    """(ok, reason). `comments` is the GitHub issue-comments JSON list."""
    if not SHA_RE.match(head_sha or ""):
        return False, f"head sha {head_sha!r} is not 40 lowercase hex characters"
    want = f"/approve {head_sha}"
    for c in comments:
        user = (c.get("user") or {}).get("login")
        # Only trailing whitespace is ignored. Leading whitespace does not approve: the workflow
        # `if` matches the body with startsWith, which does not trim, so a body like "\n/approve
        # <sha>" would approve here and never reset on delete (review P2-2).
        if user == approver and str(c.get("body", "")).rstrip() == want:
            return (
                True,
                f"comment {c.get('id', '?')} by {approver} approves {head_sha[:10]}",
            )
    stale = [
        c
        for c in comments
        if (c.get("user") or {}).get("login") == approver
        and str(c.get("body", "")).rstrip().startswith("/approve")
    ]
    if stale:
        return (
            False,
            f"no approval for {head_sha[:10]}: {len(stale)} earlier /approve comment(s) name another sha",
        )
    return False, f"no `/approve {head_sha[:10]}...` comment by {approver} on this PR"


def fetch_comments(repo: str, pr: int) -> list[dict]:
    p = subprocess.run(
        ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/issues/{pr}/comments"],
        capture_output=True,
        text=True,
        check=False,
    )
    if p.returncode != 0:
        raise RuntimeError(f"gh api failed: {p.stderr.strip()}")
    pages = json.loads(p.stdout)
    return [c for page in pages for c in page]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo")
    ap.add_argument("--pr", type=int)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--comments-file", type=Path)
    a = ap.parse_args(argv)
    try:
        if a.comments_file:
            comments = json.loads(a.comments_file.read_text(encoding="utf-8"))
        elif a.repo and a.pr:
            comments = fetch_comments(a.repo, a.pr)
        else:
            ap.error("give --comments-file, or --repo and --pr")
    except (RuntimeError, ValueError, OSError) as e:
        print(f"FAIL check_approval\n  - cannot read comments: {e}")
        return 1
    ok, why = approved(comments, a.sha)
    print(
        ("OK   " if ok else "FAIL ")
        + f"check_approval\n  {'-' if not ok else ' '} {why}"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
