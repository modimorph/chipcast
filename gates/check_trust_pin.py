#!/usr/bin/env python3
"""N4 (review S3-S5): production code must never pick its own TSA trust anchor.

`trust=` and `tsa_trust=` are plain keyword parameters so tests can inject a throwaway TSA root.
In `src/`, `runners/` and `bench/` a call may pass them only as a pass-through: the value is the
`tsa_trust` attribute of a ledger (`led.tsa_trust`, `self.tsa_trust`) or a bare name `trust` or
`tsa_trust` (forwarding a parameter). Anything else, for example `trust=TsaTrust(...)` or
`tsa_trust=my_root`, fails. The only default is `SIGSTORE_TRUST` in a function signature.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import Ctx, run_main, tracked_files

KEYWORDS = {"trust", "tsa_trust"}
SCAN_DIRS = ("src/", "runners/", "bench/")


def passthrough(value: ast.expr) -> bool:
    if isinstance(value, ast.Attribute) and value.attr == "tsa_trust":
        return True
    return isinstance(value, ast.Name) and value.id in KEYWORDS


def scan_source(path: str, text: str) -> list[str]:
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError as e:
        return [f"{path}: cannot parse ({e.msg})"]
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg in KEYWORDS and not passthrough(kw.value):
                    out.append(
                        f"{path}:{kw.value.lineno}: `{kw.arg}=` is set to something other than "
                        "a ledger pass-through (production code must use the pinned trust)"
                    )
    return out


def check(ctx: Ctx) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    n = 0
    for f in tracked_files(ctx):
        if f.endswith(".py") and f.startswith(SCAN_DIRS):
            p = ctx.root / f
            if p.is_file():
                n += 1
                problems += scan_source(f, p.read_text(encoding="utf-8"))
    return problems, [f"scanned {n} production files"]


def main(argv=None) -> int:
    return run_main("check_trust_pin", check, __doc__, argv)


if __name__ == "__main__":
    raise SystemExit(main())
