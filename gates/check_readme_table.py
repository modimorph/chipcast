#!/usr/bin/env python3
"""README results-table gate (issue #33). The table between the `results-table` marker lines of
`README.md` must equal what `chipcast.readme_table.render_table` makes of the ledger report the
start line names (`report=<name> ledger=<commit>`).

    uv run python gates/check_readme_table.py [--root DIR]

The report is read with `git show <ledger commit>:reports/<name>.json` from the local clone. A
clone that lacks that commit fails the gate (`git fetch origin ledger`); the gate never skips
silently. No block in the README is a failure too: the rule is that no accuracy number is typed by
hand. Fix a difference with `chipcast readme-table --write`. No build-phase relief.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import Ctx, run_main


def check(ctx: Ctx) -> tuple[list[str], list[str]]:
    from chipcast.readme_table import ReadmeTableError, check_readme

    readme = ctx.root / "README.md"
    if not readme.is_file():
        return ["README.md not found"], []
    try:
        problems = check_readme(ctx.root, readme)
    except ReadmeTableError as e:
        return [str(e)], []
    return problems, ["README results table equals the ledger report"]


def main(argv=None) -> int:
    return run_main("check_readme_table", check, __doc__, argv)


if __name__ == "__main__":
    raise SystemExit(main())
