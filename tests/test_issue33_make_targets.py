"""Issue #33: `make predict|freeze|settle|report|bench-modal` are thin wrappers of the CLI."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = "uv run --frozen python -m chipcast.cli"


def make(*args: str) -> subprocess.CompletedProcess:
    # -n prints the recipe and runs nothing: no ledger, no network, no spend.
    # The tests also run inside `make gate`: drop the flags and level that make passes down
    # through the environment (`-w` would add "Entering directory" lines).
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL")
    }
    return subprocess.run(
        ["make", "--no-print-directory", "-n", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_predict_prints_the_cli_call_with_the_plan_arguments():
    p = make("predict", "CHIP=h100_sxm", "SUITE=v0")
    assert p.returncode == 0, p.stderr
    assert p.stdout.strip() == (
        f"{CLI} predict --chip h100_sxm --suite v0 --predictors spec_roofline"
    )
    p = make(
        "predict",
        "CHIP=h100_sxm",
        "SUITE=v0",
        "PREDICTORS=spec_roofline,eff_transfer,wave_scaling",
        "MODE=zero_shot",
    )
    assert p.stdout.strip().endswith(
        "--predictors spec_roofline,eff_transfer,wave_scaling"
    )


def test_freeze_settle_and_report_print_their_cli_calls():
    assert make("freeze", "CHIP=rtx4090").stdout.strip() == (
        f"{CLI} freeze --chip rtx4090 --suite v0 --predictors spec_roofline"
    )
    assert make("settle", "FREEZE_ID=f1", "RUN_ID=r1").stdout.strip() == (
        f"{CLI} settle --freeze-id f1 --run-id r1"
    )
    rep = make("report", "NAME=v0.1", "TITLE=chipcast v0.1", "SUPPLY_LIMITED=b300")
    assert rep.stdout.strip() == (
        f'{CLI} report --name v0.1 --title "chipcast v0.1" --supply-limited b300'
    )


def test_a_missing_argument_stops_make_with_a_clear_line():
    for args, word in (
        (("predict",), "CHIP is required"),
        (("freeze",), "CHIP is required"),
        (("settle", "FREEZE_ID=f"), "RUN_ID is required"),
        (("report", "NAME=n"), "TITLE is required"),
        (("bench-modal", "CHIP=h100_sxm"), "FREEZE_ID is required"),
    ):
        p = make(*args)
        assert p.returncode != 0 and word in p.stderr, (args, p.stderr)


def test_only_zero_shot_exists_so_another_mode_stops():
    p = make("predict", "CHIP=h100_sxm", "MODE=calibrated")
    assert p.returncode != 0 and "only zero_shot" in p.stderr


def test_bench_modal_never_spends_unless_yes_spend_is_exactly_1():
    base = ["bench-modal", "CHIP=h100_sxm", "FREEZE_ID=f", "QUESTION=why h100"]
    for extra in ([], ["YES_SPEND="], ["YES_SPEND=0"], ["YES_SPEND=no"]):
        p = make(*base, *extra)
        assert p.returncode == 0 and "--yes-spend" not in p.stdout, extra
        assert "--launch --chip h100_sxm --freeze-id f" in p.stdout
    assert "--yes-spend" in make(*base, "YES_SPEND=1").stdout


def test_the_gate_recipes_are_unchanged():
    gate = make("gate").stdout.splitlines()
    assert gate[:3] == [
        "uv run --frozen ruff check .",
        "uv run --frozen ruff format --check .",
        "uv run --frozen pytest -q",
    ]
    assert gate[3].startswith("uv run --frozen python gates/run_gates.py --base ")
    assert "--build-phase" in make("gate-build").stdout
