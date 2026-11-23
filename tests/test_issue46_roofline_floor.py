"""roofline_floor, sum form (issue #46): hand-computed cases, abstentions, look-back, small cells."""

from __future__ import annotations

import json
import statistics
from pathlib import Path

import pytest
from predictor_support import copy_1gib, gemm, make_card
from test_score import cell_of, rec

from chipcast.cards import load_card
from chipcast.loop import PREDICTORS
from chipcast.predictors.base import Context
from chipcast.predictors.roofline_floor import RooflineFloor, floor_ms
from chipcast.schema import Card
from chipcast.score import score
from chipcast.workloads import v0_workloads

ROOT = Path(__file__).resolve().parents[1]
MEAS = {
    "run_id": "r",
    "workload_id": "w",
    "source": "ledger/measurements/c/r.jsonl@abc1234",
    "date": "2026-11-20",
}


def measured_card(bw=3000.0, bf16=800.0, fp8=1500.0, launch_us=5.0) -> Card:
    """Round numbers: 3000 GB/s, 800 TFLOPS bf16, 1500 TFLOPS fp8, 5 us launch."""
    d = make_card("c", "sm_90", bw=4000, bf16=989, fp8=1979).dump()

    def m(v):
        return {"value": v, "provenance": "measured", **MEAS}

    d["mem_bandwidth_gb_s"]["measured"] = m(bw) if bw else None
    d["peak_tflops"]["bf16"]["measured"] = m(bf16) if bf16 else None
    d["peak_tflops"]["fp8"]["measured"] = m(fp8) if fp8 else None
    d["launch_empty_us"] = m(launch_us) if launch_us else None
    return Card.model_validate(d)


def point(w, card):
    est, ab = RooflineFloor().predict(
        Context(workload=w, src_card=card, dst_card=card, src_obs=None)
    )
    return est, ab


def test_registered_candidate_and_card_only():
    assert PREDICTORS["roofline_floor"] is RooflineFloor
    assert (RooflineFloor.name, RooflineFloor.tier) == ("roofline_floor", "candidate")


def test_memory_bound_gemv_by_hand():
    # 1x4096x4096 bf16: bytes 33_570_816 / 3e12 B/s = 1.1190272e-5 s; compute 4.19e-8 s is smaller.
    est, ab = point(gemm("bf16", 1, 4096, 4096), measured_card())
    assert ab is None
    assert est.point == pytest.approx(0.005 + 1.1190272e-2, rel=1e-12)
    assert est.notes == ("floor form: sum",) and est.low < est.point < est.high


def test_compute_bound_square_gemm_by_hand():
    # 8192^3 bf16: 2 * 8192^3 = 1_099_511_627_776 FLOP / 800e12 = 1.374389534720e-3 s.
    ms = floor_ms(gemm("bf16", 8192, 8192, 8192), measured_card())
    assert ms == pytest.approx(0.005 + 1.37438953472, rel=1e-12)


def test_fp8_uses_the_fp8_peak_and_copy_uses_bandwidth():
    # fp8 8192^3: 1_099_511_627_776 / 1500e12 s = 0.73300775 ms (bytes 3 * 64 MiB are far smaller).
    assert floor_ms(gemm("fp8", 8192, 8192, 8192), measured_card()) == pytest.approx(
        0.005 + 1_099_511_627_776 / 1500e12 * 1e3, rel=1e-12
    )
    # copy 1 GiB moves 2 GiB: 2_147_483_648 / 3e12 s = 0.71582788 ms.
    assert floor_ms(copy_1gib(), measured_card()) == pytest.approx(
        0.005 + 2 * 1024**3 / 3e12 * 1e3, rel=1e-12
    )


@pytest.mark.parametrize(
    "kw, key",
    [
        ({"launch_us": None}, "launch.empty"),
        ({"bw": None}, "bandwidth"),
        ({"bf16": None}, "bf16"),
    ],
)
def test_missing_measured_key_abstains_naming_the_key(kw, key):
    est, ab = point(gemm("bf16", 1, 4096, 4096), measured_card(**kw))
    assert (
        est is None
        and ab.predictor == "roofline_floor"
        and ab.failed_checks == ["inputs"]
    )
    assert key in ab.reasons[0]


def test_a_card_without_any_measurement_abstains_on_every_v0_workload():
    card = make_card("c", "sm_90", bw=4000, bf16=989, fp8=1979)
    out = [point(w, card) for w in v0_workloads()]
    assert all(e is None and a is not None for e, a in out)


def test_unmeasured_fp8_does_not_block_a_bf16_workload():
    est, ab = point(gemm("bf16", 1, 4096, 4096), measured_card(fp8=None))
    assert ab is None and est is not None


def test_launch_workload_has_no_floor():
    w = next(x for x in v0_workloads() if x.kind == "launch")
    est, ab = point(w, measured_card())
    assert est is None and "no FLOPs and no bytes" in ab.reasons[0]


# ---------------------------------------------------------------- look-back (read-only data)
LOOKBACK_PCT = 4.8627  # exact MdAPE, H100 h100-20261120b, gemm+gemv, n=46; the look-back printed 4.9. In-sample.


def test_reproduces_the_h100_lookback_on_the_v0_ledger_run():
    # tests/fixtures/h100_20261120b_ms.json is a copy of the `value` of every line of
    # ledger/measurements/h100_sxm/h100-20261120b.jsonl (ms); sha and ledger commit are in
    # h100_20261120b_ms.source.txt. Nothing is written to the ledger.
    # IN-SAMPLE: the card peaks and the launch time come from this same run. Not a held-out result.
    meas = json.loads((ROOT / "tests/fixtures/h100_20261120b_ms.json").read_text())
    card = load_card(ROOT / "cards" / "h100_sxm.yaml").model_copy(
        update={
            "launch_empty_us": measured_card(
                launch_us=meas["launch.empty"] * 1e3
            ).launch_empty_us
        }
    )
    apes = []
    for w in v0_workloads():
        if w.kind in ("gemm", "gemv"):
            est, ab = point(w, card)
            assert ab is None, w.workload_id
            apes.append(
                abs(est.point - meas[w.workload_id]) / meas[w.workload_id] * 100
            )
    assert len(apes) == 46
    # The look-back's in-sample column used these card constants (no refit); 4.9 was a display
    # rounding of 4.8627.
    assert statistics.median(apes) == pytest.approx(LOOKBACK_PCT, abs=1e-3)


# ---------------------------------------------------------------- D46-5 small cells
def floor_rec(i, n_fam):
    return rec(
        i,
        abs_err=5.0,
        family=f"fam{i % n_fam}",
        predictor="roofline_floor",
        predictor_tier="candidate",
    )


@pytest.mark.parametrize("n, fams", [(12, 3), (29, 6), (30, 4)])
def test_small_roofline_floor_cells_stay_insufficient(n, fams):
    cells, _ = score([floor_rec(i, fams) for i in range(n)])
    c = cell_of(cells, predictor="roofline_floor")
    assert not c.sufficient and c.label.startswith("INSUFFICIENT")


def test_a_big_enough_cell_is_scored():
    cells, _ = score([floor_rec(i, 6) for i in range(30)])
    assert cell_of(cells, predictor="roofline_floor").sufficient
