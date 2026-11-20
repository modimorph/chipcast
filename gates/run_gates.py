#!/usr/bin/env python3
"""Run every gate that belongs in `make gate` (all but check_ledger, check_approval, acceptance).

    uv run python gates/run_gates.py --base origin/main [--build-phase] [--history]

`check_ledger` runs on the ledger branch (`ledger.yml`). `check_approval` and `acceptance` need a
PR (`approval.yml`, `acceptance.yml`). Exit 1 when any gate fails; all gates always run.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_attribution
import check_diff_budget
import check_no_secrets
import check_protected
import check_readme_table
import check_sources
import check_trust_pin
import replay
from _common import GateError, ctx_from, make_parser, report

GATES = [
    ("check_protected", check_protected.check),
    ("check_sources", check_sources.check),
    ("check_readme_table", check_readme_table.check),
    ("check_no_secrets", check_no_secrets.check),
    ("check_trust_pin", check_trust_pin.check),
    ("check_diff_budget", check_diff_budget.check),
    ("check_attribution", check_attribution.check),
    ("replay", replay.check),
]


def main(argv=None) -> int:
    args = make_parser(__doc__).parse_args(argv)
    ctx = ctx_from(args)
    bad = 0
    for name, fn in GATES:
        try:
            problems, notes = fn(ctx)
        except GateError as e:
            problems, notes = [f"gate could not run: {e}"], []
        bad += report(name, problems, notes)
    print(f"\n{len(GATES) - bad} of {len(GATES)} gates pass")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
