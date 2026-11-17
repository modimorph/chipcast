#!/usr/bin/env python3
"""Diff budget (v2 S10): at most 400 changed lines outside `research/`, at most 1 new runtime dependency.

`uv.lock` is generated and does not count (S10 deviation, DECISIONS.md). Binary files count 0.
Build phase: see `_common.py`.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import Ctx, build_phase_active, numstat, run_main

MAX_LINES = 400
MAX_NEW_DEPS = 1
NOT_COUNTED = ("research/", "uv.lock")


def dep_names(pyproject_text: str | None) -> set[str]:
    if not pyproject_text:
        return set()
    deps = tomllib.loads(pyproject_text).get("project", {}).get("dependencies", [])
    return {
        re.split(r"[<>=!~;\[ ]", d, maxsplit=1)[0].lower().replace("_", "-")
        for d in deps
    }


def check(ctx: Ctx) -> tuple[list[str], list[str]]:
    lines = sum(a + d for a, d, p in numstat(ctx) if not p.startswith(NOT_COUNTED))
    old = ctx.show_base("pyproject.toml")
    new = ctx.read_head("pyproject.toml")
    added = sorted(
        dep_names(new.decode() if new else None)
        - dep_names(old.decode() if old else None)
    )
    found = []
    if lines > MAX_LINES:
        found.append(f"{lines} changed lines outside research/ (budget {MAX_LINES})")
    if len(added) > MAX_NEW_DEPS:
        found.append(
            f"{len(added)} new runtime dependencies {added} (budget {MAX_NEW_DEPS})"
        )
    notes = [
        f"{lines} changed lines outside research/, new dependencies: {added or 'none'}"
    ]
    if found and build_phase_active(ctx):
        return [], notes + [
            "BUILD PHASE (tag v0.1.0 absent on origin): ALLOWED " + "; ".join(found)
        ]
    return found, notes


def main(argv=None) -> int:
    return run_main("check_diff_budget", check, __doc__, argv)


if __name__ == "__main__":
    raise SystemExit(main())
