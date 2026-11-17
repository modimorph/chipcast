#!/usr/bin/env python3
"""Fail on any edit of a protected path or any non-append edit of an append-only file (v3 S10).

    uv run python gates/check_protected.py --base origin/main [--build-phase]

Reads `gates/protected_paths.txt` from the MERGE BASE, not from the working tree, so a change
that edits the list itself is judged by the old list. (The list is under `gates/`, so that
change is also a protected edit.)

Build phase: see `_common.py`. Without `--build-phase` every finding fails.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (
    Change,
    Ctx,
    build_phase_active,
    changes,
    run_main,
    under,
)

LIST = "gates/protected_paths.txt"


def parse_list(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {
        "protected": [],
        "new-files-allowed": [],
        "append-only": [],
    }
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            cur = line[1:-1]
            if cur not in sections:
                raise ValueError(f"unknown section {cur!r} in {LIST}")
            continue
        if cur is None:
            raise ValueError(f"entry before any section in {LIST}: {line!r}")
        sections[cur].append(line)
    return sections


def load_list(ctx: Ctx) -> dict[str, list[str]]:
    # the base list; on the very first run (no list at the base) fall back to the working one
    data = ctx.show_base(LIST)
    if data is None:
        data = ctx.read_head(LIST)
    if data is None:
        raise ValueError(f"{LIST} is missing")
    return parse_list(data.decode("utf-8"))


def findings(ctx: Ctx, lst: dict[str, list[str]], chs: list[Change]) -> list[str]:
    out: list[str] = []
    prot, new_ok = lst["protected"], lst["new-files-allowed"]
    for ch in chs:
        for path, verb in ((ch.path, ch.status), (ch.old_path, "R-from")):
            if path is None:
                continue
            if not any(under(path, e) for e in prot):
                continue
            if verb == "A":
                if any(under(path, e) for e in new_ok):
                    continue
                out.append(f"{path}: new file under a protected path")
            elif verb == "R-from":
                out.append(f"{path}: renamed away from a protected path")
            elif verb == "R":
                out.append(f"{path}: renamed to or from a protected path")
            else:
                out.append(
                    f"{path}: {'deleted' if verb == 'D' else 'modified'} (protected path)"
                )
    for entry in lst["append-only"]:
        old = ctx.show_base(entry)
        if old is None:
            continue  # new file: any content is the first content
        new = ctx.read_head(entry)
        if new is None:
            out.append(f"{entry}: append-only file was deleted")
        elif not new.startswith(old):
            out.append(
                f"{entry}: append-only file changed outside the end (old bytes are not a prefix)"
            )
    return out


def check(ctx: Ctx) -> tuple[list[str], list[str]]:
    try:
        lst = load_list(ctx)
    except ValueError as e:
        return [str(e)], []
    found = findings(ctx, lst, changes(ctx))
    if found and build_phase_active(ctx):
        notes = ["BUILD PHASE (tag v0.1.0 absent on origin): these edits are ALLOWED"]
        notes += [f"ALLOWED {f}" for f in found]
        return [], notes
    return found, []


def main(argv=None) -> int:
    return run_main("check_protected", check, __doc__, argv)


if __name__ == "__main__":
    raise SystemExit(main())
