"""Score fix (20 Nov 2026): a repeat run that is not held out never adds a second copy to n.

The second RTX 4090 loop (freeze v0.rtx4090.20261120T150226, run rtx4090-20261120a) re-measured
every workload of the first loop; N2 labels all 55 records `held_out=false`. Report v0.2-rtx4090
pooled both loops into T0 cells (all/same n=88, gemm/same n=82), so each workload counted twice.
The rule now: a not-held-out record is scored only when no other eligible record of the same
(predictor, transfer_mode, workload, chip) ranks before it (held out first, then the earliest
stamp). Held-out records are never dropped by it (review P1-6).
"""

from __future__ import annotations

import io
import json
import subprocess
import tarfile
from pathlib import Path

import pytest
from test_score import rec

from chipcast.ledger import Ledger
from chipcast.report import build_report, render_report
from chipcast.score import (
    CROSS_FREEZE_REASON,
    load_records,
    score,
    split_eligible,
    split_with_repeats,
)

REPO = Path(__file__).resolve().parents[1]
# ledger commit of report v0.2-rtx4090 (both 4090 loops and both H100 runs settled)
LEDGER_V02 = "a016415c268096a52ead3b42cf6de4ec3269b4b4"
# ledger commit of report v0.1-h100 (both H100 runs, first 4090 loop only)
LEDGER_H100 = "008f3a8"

T0 = {"chip": "rtx4090", "chip_tier": "T0", "order_witness": "self"}


def loop(start: int, freeze: str, run: str, tsa: str, held: bool, n: int = 44):
    return [
        rec(
            start + i,
            abs_err=float(5 + i % 17),
            family=f"fam{i % 13}",
            workload_id=f"w{i}",
            instr_match="same",
            freeze_id=freeze,
            run_id=run,
            t_end_tsa=tsa,
            held_out=held,
            **T0,
        )
        for i in range(n)
    ]


def t0_all(cells):
    return next(
        c
        for c in cells
        if c.key[0] == "T0" and c.key[4] == "all" and c.key[2] == "same"
    )


# ------------------------------------------------------------------ fixture


def test_second_t0_loop_not_held_out_does_not_double_n():
    first = loop(0, "f1", "r1", "2026-11-18T10:00:00Z", held=True)
    second = loop(1000, "f2", "r2", "2026-11-20T15:08:48Z", held=False)
    cells, dropped = score(first + second)
    c = t0_all(cells)
    assert c.n == 44, f"pooled n={c.n}: each workload counted twice"
    assert dropped == {CROSS_FREEZE_REASON: 44}
    alone, _ = score(first)
    assert c.metrics == t0_all(alone).metrics


def test_repeats_are_returned_for_the_report_and_never_in_keep():
    first = loop(0, "f1", "r1", "2026-11-18T10:00:00Z", held=True, n=5)
    second = loop(1000, "f2", "r2", "2026-11-20T15:08:48Z", held=False, n=5)
    keep, dropped, rep = split_with_repeats(second + first)
    assert {r.run_id for r in keep} == {"r1"}
    assert {r.run_id for r in rep} == {"r2"} and len(rep) == 5
    assert dropped == {CROSS_FREEZE_REASON: 5}


def test_held_out_record_wins_even_if_stamped_later():
    nh = rec(
        0,
        workload_id="w",
        freeze_id="f1",
        t_end_tsa="2026-01-01T00:00:00Z",
        held_out=False,
        **T0,
    )
    ho = rec(1, workload_id="w", freeze_id="f2", t_end_tsa="2026-02-01T00:00:00Z", **T0)
    keep, dropped = split_eligible([nh, ho])
    assert keep == [ho] and dropped == {CROSS_FREEZE_REASON: 1}


def test_two_not_held_out_loops_keep_only_the_earliest():
    a = rec(
        0,
        workload_id="w",
        freeze_id="f1",
        t_end_tsa="2026-01-02T00:00:00Z",
        held_out=False,
        **T0,
    )
    b = rec(
        1,
        workload_id="w",
        freeze_id="f2",
        t_end_tsa="2026-01-01T00:00:00Z",
        held_out=False,
        **T0,
    )
    keep, dropped = split_eligible([a, b])
    assert keep == [b] and dropped == {CROSS_FREEZE_REASON: 1}


def test_lone_not_held_out_t0_record_is_still_scored():
    keep, dropped = split_eligible([rec(0, held_out=False, freeze_id="f", **T0)])
    assert len(keep) == 1 and dropped == {}


def test_other_predictor_or_chip_is_not_a_repeat():
    base = {"workload_id": "w", "held_out": False, **T0}
    first = rec(
        0,
        freeze_id="f1",
        t_end_tsa="2026-01-01T00:00:00Z",
        **{**base, "held_out": True},
    )
    rows = [
        first,
        rec(1, freeze_id="f2", **{**base, "predictor": "wave_scaling"}),
        rec(2, freeze_id="f2", **{**base, "chip": "rtx4090_second_card"}),
    ]
    keep, dropped = split_eligible(rows)
    assert len(keep) == 3 and dropped == {}


def test_report_prints_the_repeat_section_outside_the_cells():
    first = loop(0, "f1", "r1", "2026-11-18T10:00:00Z", held=True)
    second = loop(1000, "f2", "r2", "2026-11-20T15:08:48Z", held=False)
    recs = first + second
    cells, dropped = score(recs)
    md, js = render_report(
        cells, dropped, title="t", repeats=split_with_repeats(recs)[2]
    )
    assert "## Repeat runs, not held out (not in n)" in md
    assert "| rtx4090 | T0 | r2 | spec_roofline | zero_shot | 44 |" in md
    assert js["repeat_runs_not_held_out"][0]["records"] == 44
    assert all(c["n"] <= 44 for c in js["cells"])


# ------------------------------------------------------------------ the real ledger


def _ledger_at(tmp_path: Path, sha: str) -> Ledger:
    p = subprocess.run(
        ["git", "archive", "--format=tar", sha],
        cwd=REPO,
        capture_output=True,
        check=False,
    )
    if p.returncode != 0:
        pytest.fail(
            f"ledger commit {sha} is not available: {p.stderr.decode().strip()}"
        )
    root = tmp_path / ".ledger"
    root.mkdir()
    with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tf:
        tf.extractall(root, filter="data")
    return Ledger(tmp_path)


def _cells(js, tier):
    return {
        (c["predictor"], c["kind"], c["instr_match"], c["slice"]): (
            c["n"],
            c.get("metrics", {}).get("mdape_pct"),
            c.get("metrics", {}).get("mdape_ci95_pct"),
        )
        for c in js["cells"]
        if c["tier"] == tier
    }


def test_real_ledger_v02_pooled_n88_and_the_fix_counts_44(tmp_path):
    led = _ledger_at(tmp_path, LEDGER_V02)
    old = json.loads((led.root / "reports" / "v0.2-rtx4090.json").read_text())
    assert (
        _cells(old, "T0")[("spec_roofline", "all", "same", "out")][0] == 88
    )  # the defect
    recs = load_records(led)
    _keep, dropped, rep = split_with_repeats(recs)
    assert len(rep) == 55 and {r.run_id for r in rep} == {"rtx4090-20261120a"}
    assert dropped[CROSS_FREEZE_REASON] == 55
    _md, js = build_report(led, "t")
    t0 = _cells(js, "T0")
    assert t0[("spec_roofline", "all", "same", "out")][0] == 44
    assert t0[("spec_roofline", "gemm", "same", "out")][0] == 41
    (row,) = js["repeat_runs_not_held_out"]
    assert (row["chip"], row["tier"], row["run_id"], row["records"]) == (
        "rtx4090",
        "T0",
        "rtx4090-20261120a",
        55,
    )
    assert row["median_abs_pct_error_descriptive"] == pytest.approx(13.7, abs=0.05)


def test_real_ledger_h100_cells_unchanged_by_the_fix(tmp_path):
    led = _ledger_at(tmp_path, LEDGER_V02)
    _md, js = build_report(led, "t")
    h100 = json.loads(
        subprocess.run(
            ["git", "show", f"{LEDGER_H100}:reports/v0.1-h100.json"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    assert _cells(js, "T1") == _cells(h100, "T1")
    keep, _dropped, rep = split_with_repeats(load_records(led))
    assert not [r for r in rep if r.chip == "h100_sxm"]
    assert sum(1 for r in keep if r.chip == "h100_sxm") == 110
