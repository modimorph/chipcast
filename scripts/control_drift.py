#!/usr/bin/env python3
"""Control-subset drift of bench sessions (issue #62 step 2). Read-only on local JSONL files."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from chipcast.control_drift import control_gap, drifted, noise_floor
from chipcast.report import control_drift_section


def read_rows(path: str) -> list[Any]:
    rows = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError as e:
            raise ValueError(f"{path} row {n}: invalid JSON ({e})") from None
    return rows


def parse_session(spec: str) -> tuple[str, str, str]:
    parts = spec.split("=", 1)
    files = parts[-1].split(",")
    if len(files) != 2 or not all(files):
        raise ValueError(f"--session wants NAME=START,END, got {spec!r}")
    return (parts[0] if len(parts) == 2 else spec), files[0], files[1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--calibrate", nargs="+", metavar="RUN", default=[])
    ap.add_argument("--floor", type=float)
    ap.add_argument("--session", action="append", default=[], metavar="NAME=START,END")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        if (a.floor is None) == (not a.calibrate):
            raise ValueError("give exactly one of --floor and --calibrate")
        cal = (
            noise_floor({Path(p).stem: read_rows(p) for p in a.calibrate})
            if a.calibrate
            else {"floor": a.floor}
        )
        floor = cal["floor"]
        sessions = []
        for spec in a.session:
            name, start, end = parse_session(spec)
            res = control_gap(
                read_rows(start), read_rows(end), s_start=start, s_end=end
            )
            sessions.append((name, res, drifted(res["median_gap"], floor)))
        if a.json:
            text = json.dumps(
                {
                    "calibration": cal,
                    "sessions": [
                        {"session": n, "flag": f, **r} for n, r, f in sessions
                    ],
                },
                indent=1,
            )
        else:
            head = [f"Noise floor on the control rows: {floor * 100:.3f}%."]
            if a.calibrate:
                head[0] += (
                    f" Median of {cal['n_pairs']} between-session pair medians "
                    f"(range {cal['pair_min'] * 100:.3f}% to {cal['pair_max'] * 100:.3f}%)."
                )
            body = [
                ln
                for n, r, f in sessions
                for ln in control_drift_section(r, n, floor, f)
            ]
            text = "\n".join([*head, "", *body])
        sys.stdout.write(text + "\n")
    except (ValueError, OSError) as e:
        print(f"control_drift: {(str(e).splitlines() or [''])[0]}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
