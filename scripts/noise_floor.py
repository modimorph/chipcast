#!/usr/bin/env python3
"""Compare two measurement files of one suite (issue #62). Read-only: `git show`, no checkout."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from chipcast.noise_floor import (
    BLANK,
    compare,
    compare_by_timing,
    same_timing,
    values_by_workload,
)
from chipcast.report import noise_floor_section


def _no_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    d = dict(pairs)
    if len(d) != len(pairs):
        raise ValueError("duplicate key in a JSON object")
    return d


def read_ref(repo: Path, ref: str, path: str) -> list[Any]:
    """Read a JSONL file at `ref` with `git show` (no checkout, nothing written). A blank
    line becomes `BLANK`, so a row's index is its physical line number."""
    cmd = ["git", "-C", str(repo), "show", f"{ref}:{path}"]
    txt = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    return parse_rows(txt, ref, path)


def parse_rows(txt: str, ref: str, path: str) -> list[Any]:
    rows = []
    for n, x in enumerate(txt.splitlines(), 1):
        try:
            rows.append(
                json.loads(x, object_pairs_hook=_no_dup_keys) if x.strip() else BLANK
            )
        except ValueError as e:
            raise ValueError(f"{ref}:{path} row {n}: invalid JSON ({e})") from None
    return rows


def load(repo: Path, ref: str, path: str) -> dict[str, float]:
    return values_by_workload(read_ref(repo, ref, path), f"{ref}:{path}")


def local_rows(pa: str, pb: str) -> tuple[list[Any], list[Any]]:
    ra, rb = (
        parse_rows(Path(p).read_text(encoding="utf-8"), "file", p) for p in (pa, pb)
    )
    return ra, rb


def per_row_pairs(pa: str, pb: str) -> list[tuple[str, str, dict[str, Any]]]:
    res = compare_by_timing(*local_rows(pa, pb), pa, pb)
    miss = res["method_mismatch"]
    note = (
        f"Rows timed by different methods, never compared: {', '.join(miss)}."
        if miss
        else "Every shared row was timed by the same method in both files."
    )
    return [
        (f"`{pa}` vs `{pb}` ({m}, per row)", note, {**r, "method_mismatch": miss})
        for m, r in res["by_method"].items()
    ]


def local_pair(pa: str, pb: str) -> tuple[str, dict[str, Any]]:
    ra, rb = local_rows(pa, pb)
    method = same_timing(ra, rb, pa, pb)
    va, vb = values_by_workload(ra, pa), values_by_workload(rb, pb)
    return f"`{pa}` vs `{pb}` ({method})", compare(va, vb)


M = "ledger/measurements"
PAIRS = [
    (
        "H100 SXM, `h100-20261120a` vs `h100-20261120b` (same freeze; settled ledger: a self, b provider)",
        f"{M}/h100_sxm/h100-20261120a.jsonl",
        f"{M}/h100_sxm/h100-20261120b.jsonl",
        "The median gap of this one pair. Not a threshold, not go-bar 8.",
    ),
    (
        "RTX 4090, `rtx4090-20261118a` vs `rtx4090-20261120a` (two freezes of suite v0)",
        f"{M}/rtx4090/rtx4090-20261118a.jsonl",
        f"{M}/rtx4090/rtx4090-20261120a.jsonl",
        "Run `rtx4090-20261120a` shared the GPU with an idle 4B model server. Not a clean repeat.",
    ),
]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ref", default="origin/ledger")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--json", action="store_true")
    ap.add_argument(
        "--files", nargs=2, metavar=("A", "B"), help="two local JSONL files"
    )
    ap.add_argument(
        "--per-row",
        action="store_true",
        help="with --files: pair rows by their own timing method (hybrid runs)",
    )
    a = ap.parse_args(argv)
    repo, out = Path(a.repo), []
    try:
        if a.per_row and not a.files:
            raise ValueError("--per-row needs --files")
        if a.files and a.per_row:
            out.extend(per_row_pairs(*a.files))
        elif a.files:
            label, res = local_pair(*a.files)
            out.append((label, "Local files, not the ledger.", res))
        for label, pa, pb, note in [] if a.files else PAIRS:
            res = compare(load(repo, a.ref, pa), load(repo, a.ref, pb))
            out.append((label, note, res))
        if a.json:
            text = json.dumps(
                [{"label": lb, "note": n, **r} for lb, n, r in out], indent=1
            )
        else:
            text = "\n".join(
                "\n".join(noise_floor_section(r, lb, n)) for lb, n, r in out
            )
        sys.stdout.write(text + "\n")  # printed last, inside the handler
    except subprocess.CalledProcessError as e:
        lines = (e.stderr or "").strip().splitlines()
        why = lines[-1] if lines else str(e)
        print(f"noise_floor: cannot read from ref {a.ref!r}: {why}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001  ValueError = bad data; the rest = last resort
        msg = (str(e).splitlines() or [""])[0]
        kind = "" if isinstance(e, ValueError) else f"{type(e).__name__}: "
        print(f"noise_floor: {kind}{msg}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
