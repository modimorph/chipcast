#!/usr/bin/env python3
"""Attribution gate (lead decision, 17 Nov 2026). Every commit in `base..HEAD` has author and
committer `modimorph <101812544+modimorph@users.noreply.github.com>` and no Claude or Anthropic
text in its message (a `Co-Authored-By` trailer, a "Generated with" line, a session link).

One exception: the committer `GitHub <noreply@github.com>` on a commit whose AUTHOR is modimorph.
GitHub writes that committer when the owner squash-merges in the web UI. It is never accepted as author.
This check does NOT use build-phase relief: attribution has no build-phase exception.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import AUTHOR_EMAIL, AUTHOR_NAME, Ctx, git, run_main

WEB_COMMITTER = ("GitHub", "noreply@github.com")
BAD_TEXT = re.compile(r"claude|anthropic", re.IGNORECASE)
SEP = "\x1e"


def commits(ctx: Ctx) -> list[dict]:
    mb = ctx.merge_base()
    rng = f"{mb}..{ctx.head}" if mb else ctx.head
    fmt = SEP.join(["%H", "%an", "%ae", "%cn", "%ce", "%B"]) + "\x1f"
    raw = git(ctx.root, "log", f"--format={fmt}", rng)
    out = []
    for rec in raw.split("\x1f"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, an, ae, cn, ce, body = rec.split(SEP, 5)
        out.append({"sha": sha, "an": an, "ae": ae, "cn": cn, "ce": ce, "body": body})
    return out


def problems_for(c: dict) -> list[str]:
    out = []
    s = c["sha"][:10]
    if (c["an"], c["ae"]) != (AUTHOR_NAME, AUTHOR_EMAIL):
        out.append(f"{s}: author is {c['an']} <{c['ae']}>, not {AUTHOR_NAME}")
    if (c["cn"], c["ce"]) != (AUTHOR_NAME, AUTHOR_EMAIL):
        web = (c["cn"], c["ce"]) == WEB_COMMITTER and (c["an"], c["ae"]) == (
            AUTHOR_NAME,
            AUTHOR_EMAIL,
        )
        if not web:
            out.append(f"{s}: committer is {c['cn']} <{c['ce']}>, not {AUTHOR_NAME}")
    for field in ("an", "ae", "cn", "ce", "body"):
        if BAD_TEXT.search(c[field]):
            out.append(
                f"{s}: Claude/Anthropic text in {field if field != 'body' else 'the message'}"
            )
    return out


def check(ctx: Ctx) -> tuple[list[str], list[str]]:
    cs = commits(ctx)
    problems = [p for c in cs for p in problems_for(c)]
    return problems, [f"{len(cs)} commits checked"]


def main(argv=None) -> int:
    return run_main("check_attribution", check, __doc__, argv)


if __name__ == "__main__":
    raise SystemExit(main())
