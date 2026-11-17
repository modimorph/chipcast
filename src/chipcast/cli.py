"""Command line: `python -m chipcast.cli card lint` (v2 S5). More commands come in later steps."""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError

from chipcast.schema import Card

URL_RE = re.compile(r"^https?://\S+$")
NUMERIC_FIELDS = {
    "mem_bandwidth_gb_s",
    "sm_count",
    "l2_mib",
    "boost_clock_mhz",
    "peak_tflops.bf16",
    "peak_tflops.fp8",
    "peak_tflops.fp4",
    "peak_tflops.int8",
}


def lint_card(path: Path, today: dt.date | None = None) -> tuple[list[str], int, int]:
    """Return (problems, fields_with_value, null_fields) for one card file."""
    today = today or dt.datetime.now(dt.UTC).date()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        return [f"cannot read YAML: {e}"], 0, 0
    if not isinstance(raw, dict):
        return ["top level must be a mapping"], 0, 0
    try:
        card = Card.model_validate(raw)
    except ValidationError as e:
        return [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()], 0, 0

    problems: list[str] = []
    if card.chip != path.stem:
        problems.append(
            f"chip {card.chip!r} does not match the file name {path.stem!r}"
        )
    filled = nulls = 0
    for name, field in card.iter_fields():
        if field.value is None:
            nulls += 1
            if field.source is not None or field.date is not None:
                problems.append(f"{name}: null value must not carry source or date")
            continue
        filled += 1
        if not field.source:
            problems.append(f"{name}: non-null field has no source")
        elif field.provenance == "spec" and not URL_RE.match(field.source):
            problems.append(f"{name}: a spec source must be an http(s) URL")
        try:
            when = dt.date.fromisoformat(field.date or "")
        except ValueError:
            problems.append(f"{name}: date is not a calendar date")
        else:
            if when > today:
                problems.append(f"{name}: date {field.date} is in the future")
        if name in NUMERIC_FIELDS:
            v = field.value
            if isinstance(v, bool) or not isinstance(v, int | float) or v <= 0:
                problems.append(f"{name}: needs a positive number, got {v!r}")
        elif not isinstance(field.value, bool):
            problems.append(f"{name}: a feature flag must be true or false")
    return problems, filled, nulls


def card_lint(paths: list[Path]) -> int:
    if not paths:
        print("card lint: no card files found", file=sys.stderr)
        return 1
    bad = 0
    for p in paths:
        problems, filled, nulls = lint_card(p)
        if problems:
            bad += 1
            print(f"FAIL {p}")
            for line in problems:
                print(f"  - {line}")
        else:
            print(f"OK   {p} ({filled} sourced fields, {nulls} null)")
    print(f"{len(paths) - bad} of {len(paths)} cards pass")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="chipcast")
    sub = ap.add_subparsers(dest="cmd", required=True)
    card = sub.add_parser("card", help="hardware card tools").add_subparsers(
        dest="card_cmd", required=True
    )
    lint = card.add_parser(
        "lint", help="check cards/*.yaml against the schema and source rules"
    )
    lint.add_argument("files", nargs="*", type=Path)
    lint.add_argument("--cards-dir", type=Path, default=Path("cards"))
    args = ap.parse_args(argv)
    if args.cmd == "card" and args.card_cmd == "lint":
        files = args.files or sorted(args.cards_dir.glob("*.yaml"))
        return card_lint(files)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
