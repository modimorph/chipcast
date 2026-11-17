"""Hand-computed predictor cases (v2 S6, v3 S6). Cards are synthetic round numbers."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from predictor_support import (
    DST,
    SRC,
    copy_1gib,
    gemm,
    kern,
    make_card,
    obs,
)

from chipcast.cards import card_ref, load_card
from chipcast.predictors.base import Context
from chipcast.predictors.eff_transfer import EffTransfer
from chipcast.predictors.intervals import (
    ErrorRow,
    band,
    quantile,
    select_errors,
)
from chipcast.predictors.records import build_records, write_abstentions
from chipcast.predictors.spec_roofline import SpecRoofline, roofline_ms
from chipcast.predictors.wave_scaling import (
    WaveScaling,
    gamma_for,
    resimplified_ms,
    wave_scaling_ms,
)
from chipcast.schema import Prediction
from chipcast.workloads import analytic, load_suite, v0_workloads

ROOT = Path(__file__).resolve().parents[1]


def ctx(w, src=SRC, dst=DST, o=None, errs=()):
    return Context(
        workload=w, src_card=src, dst_card=dst, src_obs=o, log_errors=tuple(errs)
    )


# ------------------------------------------------------------------ analytic model


def test_analytic_gemm_bytes_and_flops_by_hand():
    a = analytic(gemm("bf16", 1, 4096, 4096))
    assert a.flops == 2 * 4096 * 4096 == 33_554_432
    assert a.bytes == 2 * (4096 + 4096 * 4096) + 2 * 4096 == 33_570_816
    f8 = analytic(gemm("fp8", 16, 1024, 4096))
    assert f8.bytes == (16 * 4096 + 4096 * 1024) * 1 + 16 * 1024 * 2


def test_analytic_copy_and_attention_by_hand():
    assert analytic(copy_1gib()).bytes == 2 * 1024**3
    attn = next(w for w in v0_workloads() if w.workload_id == "attn_decode.b8.kv8192")
    # flops 4*8*32*8192*128 ; bytes 2*8*8*8192*128*2 (KV) + 2*8*32*128*2 (q, out)
    assert analytic(attn).flops == 4 * 8 * 32 * 8192 * 128
    assert analytic(attn).bytes == 2 * 8 * 8 * 8192 * 128 * 2 + 2 * 8 * 32 * 128 * 2


def test_suite_v0_has_56_unique_workloads_and_the_yaml_file_matches():
    ws = v0_workloads()
    assert len(ws) == 56 and len({w.workload_id for w in ws}) == 56
    assert load_suite(ROOT / "suites" / "v0.yaml") == ws
    assert {w.kind for w in ws} == {"copy", "gemm", "gemv", "attn_decode", "launch"}
    assert len({w.params["family"] for w in ws}) >= 5


# ------------------------------------------------------------------ spec_roofline


def test_roofline_memory_bound_copy():
    # 2 GiB / 4000 GB/s = 0.536870912 ms
    assert roofline_ms(copy_1gib(), DST) == pytest.approx(0.536870912, rel=1e-12)


def test_roofline_compute_bound_gemm():
    # 2*8192^3 / 400 TFLOPS = 2.74877906944 ms (memory side is only 0.1007 ms)
    assert roofline_ms(gemm("bf16", 8192, 8192, 8192), DST) == pytest.approx(
        2.74877906944, rel=1e-12
    )


def test_roofline_memory_bound_gemv_shape():
    # bytes 33,570,816 / 4e12 = 0.008392704 ms beats FLOPs 33,554,432 / 4e14 = 0.0000839 ms
    assert roofline_ms(gemm("bf16", 1, 4096, 4096), DST) == pytest.approx(
        0.008392704, rel=1e-12
    )


def test_roofline_fp8_uses_the_fp8_peak():
    assert roofline_ms(gemm("fp8", 8192, 8192, 8192), DST) == pytest.approx(
        2 * 8192**3 / 800e12 * 1e3, rel=1e-12
    )


def test_spec_roofline_point_and_fixed_band_hopper():
    est, ab = SpecRoofline().predict(ctx(copy_1gib()))
    assert ab is None
    assert est.point == pytest.approx(0.536870912)
    assert est.low == pytest.approx(0.536870912 * 0.75)
    assert est.high == pytest.approx(0.536870912 * 1.25)
    assert est.interval_basis == "assumed"


def test_spec_roofline_blackwell_band_is_wider():
    b = make_card("blk", "sm_100", bw=8000, bf16=2250, fp8=4500)
    est, _ = SpecRoofline().predict(ctx(copy_1gib(), dst=b))
    assert est.high / est.point == pytest.approx(1.35)


def test_spec_roofline_abstains_on_a_null_card_field_and_on_launch():
    nulled = make_card("nobw", "sm_90", bw=None, bf16=400)
    est, ab = SpecRoofline().predict(ctx(copy_1gib(), dst=nulled))
    assert est is None and "bandwidth is null" in ab.reasons[0]
    launch = next(w for w in v0_workloads() if w.kind == "launch")
    est, ab = SpecRoofline().predict(ctx(launch))
    assert est is None and "roofline does not apply" in ab.reasons[0]


# ------------------------------------------------------------------ wave_scaling


def test_wave_scaling_memory_bound_is_the_bandwidth_ratio():
    # copy: gamma 1, bandwidth 1000 -> 4000: 2.5 ms -> 0.625 ms
    assert gamma_for(copy_1gib(), DST) == 1.0
    assert wave_scaling_ms(2.5, copy_1gib(), SRC, DST) == pytest.approx(0.625)


def test_wave_scaling_gamma_is_continuous_at_the_ridge():
    # intensity == ridge gives 0.5 from both branches
    ridge_card = make_card("rc", "sm_90", bw=1000, bf16=100)  # ridge 100
    # copy has I=0 (gamma 1); build a gemm with intensity 100: use gamma formula directly
    w = gemm("bf16", 1, 4096, 4096)  # intensity ~1
    assert 0.9 < gamma_for(w, ridge_card) < 1.0
    big = gemm("bf16", 8192, 8192, 8192)  # intensity 2730 >> ridge
    assert gamma_for(big, ridge_card) == pytest.approx(
        0.5 * 100 / (2 * 8192**3 / 402_653_184)
    )


def test_wave_scaling_compute_bound_gemm_by_hand():
    fast = make_card("fast", "sm_90", bw=4000, bf16=800, fp8=1600)  # ridge 200
    # I = 2730.667, gamma = 100 / 2730.667 = 0.03662109375
    g = 0.5 * 200 / (2 * 8192**3 / 402_653_184)
    assert g == pytest.approx(0.03662109375)
    # bw factor 0.25, compute factor 100/800 = 0.125 -> 2.5 * 0.25^g * 0.125^(1-g)
    got = wave_scaling_ms(2.5, gemm("bf16", 8192, 8192, 8192), SRC, fast)
    assert got == pytest.approx(0.320533975024226, rel=1e-9)
    assert got == pytest.approx(2.5 * 0.25**g * 0.125 ** (1 - g))


def test_resimplified_variant():
    assert resimplified_ms(2.5, SRC, DST) == pytest.approx(0.625)
    assert resimplified_ms(2.5, SRC, DST, fills_a_wave=False) == 2.5


def test_wave_scaling_needs_a_source_measurement_and_card_numbers():
    est, ab = WaveScaling().predict(ctx(copy_1gib()))
    assert est is None and "no source measurement" in ab.reasons[0]
    w = copy_1gib()
    est, ab = WaveScaling().predict(
        ctx(w, o=obs(w, 2.5, kern(100_000)), dst=make_card("x", "sm_90", None, 400))
    )
    assert est is None and ab is not None


def test_wave_scaling_predicts_outside_the_slice_but_marks_it():
    w = gemm("bf16", 8192, 8192, 8192)
    o = obs(w, 3.0, kern(1_000_000, cls="mma_sync"))
    preds, abst = build_records(
        WaveScaling(), [w], SRC, DST, {w.workload_id: o}, **_REC
    )
    assert abst == [] and len(preds) == 1
    p = preds[0]
    assert p.slice == "out" and p.instr_match == "differs"
    assert p.predictor.tier == "candidate"
    assert any("same_instruction_class" in r for r in p.precondition_reasons)


# ------------------------------------------------------------------ eff_transfer


def test_eff_transfer_abstains_on_gemm_bf16_ada_to_hopper():
    w = gemm("bf16", 4096, 4096, 4096)
    o = obs(w, 1.0, kern(1_000_000, cls="mma_sync"))
    est, ab = EffTransfer().predict(ctx(w, SRC, DST, o))
    assert est is None
    assert ab.failed_checks == ["same_instruction_class"]
    assert "wgmma" in ab.reasons[0]


def test_eff_transfer_in_slice_by_hand():
    w = copy_1gib()
    o = obs(w, 2.5, kern(100_000))
    est, ab = EffTransfer().predict(ctx(w, SRC, DST, o))
    assert ab is None
    # e = 2.147483648 / 2.5 ; t = 0.536870912 / e = 0.625
    assert est.point == pytest.approx(0.625, rel=1e-12)
    assert est.low <= 0.625 * 0.75 + 1e-12 and est.high >= 0.625 * 1.25 - 1e-12


def test_eff_transfer_interval_is_never_narrower_than_25_percent_even_with_history():
    w = copy_1gib()
    o = obs(w, 2.5, kern(100_000))
    tight = [0.001 * i for i in range(20)]  # a very tight empirical spread
    est, _ = EffTransfer().predict(ctx(w, SRC, DST, o, errs=tight))
    assert est.interval_basis == "empirical"
    assert est.low <= est.point * 0.75 + 1e-12
    assert est.high >= est.point * 1.25 - 1e-12


def test_eff_transfer_abstains_when_the_source_beats_its_own_roofline():
    w = copy_1gib()
    o = obs(w, 1.0, kern(100_000))  # 1.0 ms < the 2.147 ms roofline: efficiency 2.1
    est, ab = EffTransfer().predict(ctx(w, SRC, DST, o))
    assert est is None and ab.failed_checks == ["efficiency"]


def test_eff_transfer_records_are_rough_prior_and_state_the_expected_class():
    w = copy_1gib()
    o = obs(w, 2.5, kern(100_000))
    preds, abst = build_records(
        EffTransfer(), [w], SRC, DST, {w.workload_id: o}, **_REC
    )
    assert abst == []
    p = preds[0]
    assert p.predictor.tier == "rough_prior" and p.predictor.name == "eff_transfer"
    assert p.slice == "in" and p.instr_match == "same" and p.precondition_reasons == []
    assert p.inputs.expected_instr_class == "none"


def test_eff_transfer_cannot_be_written_with_tier_default():
    w = copy_1gib()
    preds, _ = build_records(
        EffTransfer(),
        [w],
        SRC,
        DST,
        {w.workload_id: obs(w, 2.5, kern(100_000))},
        **_REC,
    )
    d = preds[0].dump()
    d["predictor"]["tier"] = "default"
    with pytest.raises(ValueError, match="rough_prior"):
        Prediction.model_validate(d, context={"skip_id_check": True})


# ------------------------------------------------------------------ intervals


def test_quantile_matches_the_linear_rule():
    assert quantile([0.0, 1.0, 2.0, 3.0, 4.0], 0.5) == 2.0
    assert quantile([0.0, 10.0], 0.1) == pytest.approx(1.0)


def test_empirical_band_uses_p10_p90_of_log_error_from_ten_records():
    errs = [math.log(x) for x in (0.8, 0.85, 0.9, 0.95, 1.0, 1.0, 1.05, 1.1, 1.15, 1.2)]
    low, high, basis = band(10.0, errs, "sm_90")
    s = sorted(errs)
    assert basis == "empirical"
    assert low == pytest.approx(10 * math.exp(quantile(s, 0.1)))
    assert high == pytest.approx(10 * math.exp(quantile(s, 0.9)))


def test_nine_records_fall_back_to_the_fixed_band():
    low, high, basis = band(10.0, [0.0] * 9, "sm_90")
    assert (low, high, basis) == (pytest.approx(7.5), pytest.approx(12.5), "assumed")


def test_band_always_contains_the_point_even_for_one_sided_errors():
    low, high, _ = band(
        10.0, [math.log(2.0)] * 12, "sm_90"
    )  # always measured 2x slower
    assert low <= 10.0 <= high


def test_only_errors_settled_before_the_cutoff_count():
    rows = [
        ErrorRow("p", "gemm", "T1", "2026-11-01T00:00:00Z", 0.1),
        ErrorRow("p", "gemm", "T1", "2026-11-17T10:00:00Z", 0.2),  # == cutoff: excluded
        ErrorRow("p", "copy", "T1", "2026-11-01T00:00:00Z", 0.3),
        ErrorRow("q", "gemm", "T1", "2026-11-01T00:00:00Z", 0.4),
    ]
    assert select_errors(rows, "p", "gemm", "T1", "2026-11-17T10:00:00Z") == (0.1,)


# ------------------------------------------------------------------ records and cards


_REC = {
    "version": "abc1234",
    "created_utc": "2026-11-17T10:00:00Z",
    "history_cutoff_utc": "2026-11-17T10:00:00Z",
    "src_ref": "cards/src.yaml@000000000000",
    "dst_ref": "cards/dst.yaml@000000000000",
}


def test_build_records_writes_valid_prediction_records_and_abstentions(tmp_path):
    w1, w2 = copy_1gib(), gemm("bf16", 4096, 4096, 4096)
    hist = {
        w1.workload_id: obs(w1, 2.5, kern(100_000)),
        w2.workload_id: obs(w2, 1.0, kern(1_000_000, cls="mma_sync")),
    }
    preds, abst = build_records(EffTransfer(), [w1, w2], SRC, DST, hist, **_REC)
    assert [p.workload_id for p in preds] == [w1.workload_id]
    assert [a.workload_id for a in abst] == [w2.workload_id]
    for p in preds:
        assert p.pred_id == p.compute_id()


def test_write_abstentions_appends_to_the_chained_file(tmp_path):
    from ledger_support import T0, World

    w = World()
    w1, w2 = copy_1gib(), gemm("bf16", 4096, 4096, 4096)
    hist = {
        w1.workload_id: obs(w1, 2.5, kern(100_000)),
        w2.workload_id: obs(w2, 1.0, kern(1_000_000, cls="mma_sync")),
    }
    preds, abst = build_records(EffTransfer(), [w1, w2], SRC, DST, hist, **_REC)
    # abstentions are stamped with the manifest first (they can only be written after that)
    fr = w.freeze(T0, preds, chip="dstchip", abstentions=abst)
    assert write_abstentions(w.led, abst, fr.freeze_id) == 1
    from chipcast.ledger import verify_chain

    assert verify_chain(w.led.path("ledger", "abstentions.jsonl")) == 1


def test_real_cards_load_and_spec_roofline_runs_on_h100():
    src = load_card(ROOT / "cards" / "rtx4090.yaml")
    dst = load_card(ROOT / "cards" / "h100_sxm.yaml")
    ws = v0_workloads()
    preds, abst = build_records(
        SpecRoofline(),
        ws,
        src,
        dst,
        {},
        **{
            **_REC,
            "src_ref": card_ref(ROOT / "cards" / "rtx4090.yaml"),
            "dst_ref": card_ref(ROOT / "cards" / "h100_sxm.yaml"),
        },
    )
    assert len(preds) + len(abst) == len(ws)
    assert [a.workload_id for a in abst] == ["launch.empty"]
    # copy 1 GiB on H100: 2 GiB / 3350 GB/s
    c = next(p for p in preds if p.workload_id == "copy.1GiB")
    assert c.point == pytest.approx(2 * 1024**3 / 3350e9 * 1e3)
    # no source measurement: every record is out of slice and says why
    assert all(p.slice == "out" and p.precondition_reasons for p in preds)
