"""One test per slice check, plus fail-closed cases (v3 S6)."""

from __future__ import annotations

from predictor_support import (
    DST,
    DST90,
    SRC,
    SRC90,
    copy_1gib,
    gemm,
    kern,
    make_card,
    obs,
)

from chipcast.predictors.preconditions import (
    dominant_class,
    evaluate,
    table_class,
    waves,
)


def _names(pre):
    return pre.failed


def test_a_copy_workload_passes_all_four_checks():
    w = copy_1gib()
    pre = evaluate(w, SRC, DST, obs(w, 1.0, kern(100_000)))
    assert pre.in_slice and pre.instr_match == "same" and pre.reasons == []
    assert pre.expected_instr_class == "none"


def test_check1_instruction_class_differs_for_a_gemm_ada_to_hopper():
    w = gemm("bf16", 8192, 8192, 8192)
    pre = evaluate(w, SRC, DST, obs(w, 3.0, kern(1_000_000, cls="mma_sync")))
    assert not pre.in_slice
    assert pre.instr_match == "differs"
    assert pre.expected_instr_class == "wgmma"
    assert "same_instruction_class" in _names(pre)
    assert table_class("gemm", "bf16", "sm_90") == "wgmma"
    assert table_class("gemm", "bf16", "sm_100") == "tcgen05"


def test_check1_a_trace_that_contradicts_the_table_fails_and_is_unknown():
    w = gemm("bf16", 8192, 8192, 8192)
    # source and target both sm_90 (wgmma), but the traced kernel says mma_sync
    pre = evaluate(w, SRC90, DST90, obs(w, 3.0, kern(1_000_000, cls="mma_sync")))
    assert "same_instruction_class" in _names(pre)
    assert pre.instr_match == "unknown"


def test_check1_unknown_kind_is_out_of_slice_with_unknown_match():
    from chipcast.workloads import v0_workloads

    gemv = next(w for w in v0_workloads() if w.kind == "gemv")
    pre = evaluate(gemv, SRC, DST, obs(gemv, 1.0, kern(10_000)))
    assert not pre.in_slice and pre.instr_match == "unknown"
    assert pre.expected_instr_class is None


def test_check2_too_few_waves_fails():
    w = copy_1gib()
    # 256 threads -> 8 blocks/SM; 100 SMs -> 800 blocks per wave; 1000 blocks = 1.25 waves
    pre = evaluate(w, SRC, DST, obs(w, 1.0, kern(1000)))
    assert _names(pre) == ["many_waves"]
    assert "waves 1.2" in pre.reasons[0]


def test_check2_wave_arithmetic():
    assert waves(kern(8000), 100) == 10.0  # 8000 / (100 * 8)
    assert waves(kern(8000, threads=1024), 100) == 80.0 / 2  # 2 blocks/SM -> 8000/200
    assert waves(kern(8000, threads=32), 100) == 8000 / (
        100 * 32
    )  # capped at 32 blocks/SM


def test_check2_exactly_four_waves_passes_just_under_fails():
    w = copy_1gib()
    # target has 200 SMs: 4 waves there needs 4 * 200 * 8 = 6400 blocks
    assert evaluate(w, SRC, DST, obs(w, 1.0, kern(6400))).in_slice
    assert _names(evaluate(w, SRC, DST, obs(w, 1.0, kern(6399)))) == ["many_waves"]


def test_check3_roof_side_differs():
    w = gemm("bf16", 1024, 1024, 1024)  # intensity 341 FLOP/B
    hi_ridge = make_card(
        "hiridge", "sm_90", bw=1000, bf16=4000, fp8=8000, sms=100
    )  # ridge 4000
    pre = evaluate(w, SRC90, hi_ridge, obs(w, 1.0, kern(100_000, cls="wgmma")))
    assert _names(pre) == ["roof_side_margin"]
    assert "roof side differs" in pre.reasons[0]


def test_check3_inside_the_two_x_margin_fails():
    w = gemm("bf16", 1024, 1024, 1024)  # intensity 341
    near = make_card(
        "near", "sm_90", bw=1000, bf16=250, fp8=500, sms=100
    )  # ridge 250: 341 < 2 * 250
    pre = evaluate(w, near, near, obs(w, 1.0, kern(100_000, cls="wgmma")))
    assert _names(pre) == ["roof_side_margin"]
    assert "within 2x" in pre.reasons[0]


def test_check3_a_big_gemm_is_compute_side_on_both_and_passes():
    w = gemm("bf16", 8192, 8192, 8192)  # intensity 2731, ridge 100 on both
    pre = evaluate(w, SRC90, DST90, obs(w, 3.0, kern(1_000_000, cls="wgmma")))
    assert pre.in_slice


def test_check4_source_under_50_us_fails_and_50_us_passes():
    w = copy_1gib()
    assert _names(evaluate(w, SRC, DST, obs(w, 0.0499, kern(100_000)))) == [
        "large_enough"
    ]
    assert evaluate(w, SRC, DST, obs(w, 0.05, kern(100_000))).in_slice


def test_fail_closed_no_observation_fails_waves_and_size_with_unknown_input():
    w = copy_1gib()
    pre = evaluate(w, SRC, DST, None)
    assert _names(pre) == ["many_waves", "large_enough"]
    assert all("unknown input" in r for r in pre.reasons)


def test_fail_closed_null_card_fields():
    w = copy_1gib()
    no_sm = make_card("nosm", "sm_90", bw=4000, bf16=400, sms=None)
    pre = evaluate(w, SRC, no_sm, obs(w, 1.0, kern(100_000)))
    assert _names(pre) == ["many_waves"]
    no_peak = make_card("nopeak", "sm_90", bw=4000, bf16=None, sms=100)
    pre = evaluate(w, SRC, no_peak, obs(w, 1.0, kern(100_000)))
    assert _names(pre) == ["roof_side_margin"]


def test_fail_closed_empty_or_unknown_grid_and_block():
    w = copy_1gib()
    assert "many_waves" in _names(evaluate(w, SRC, DST, obs(w, 1.0, kern(0))))
    assert "many_waves" in _names(
        evaluate(w, SRC, DST, obs(w, 1.0, kern(100, threads=0)))
    )
    assert "many_waves" in _names(
        evaluate(w, SRC, DST, obs(w, 1.0))
    )  # no kernels at all


def test_fail_closed_unknown_arch_has_no_class_entry():
    w = copy_1gib()
    odd = make_card("odd", "sm_999", bw=4000, bf16=400)
    pre = evaluate(w, SRC, odd, obs(w, 1.0, kern(100_000)))
    assert "same_instruction_class" in _names(pre) and pre.instr_match == "unknown"


def test_dominant_class_ignores_helper_kernels_and_refuses_mixed_or_unknown():
    assert dominant_class([]) == "unknown"
    assert dominant_class([kern(1), kern(1)]) == "none"
    assert dominant_class([kern(1), kern(9, cls="wgmma")]) == "wgmma"
    assert dominant_class([kern(9, cls="wgmma"), kern(9, cls="unknown")]) == "unknown"
    assert dominant_class([kern(9, cls="wgmma"), kern(9, cls="mma_sync")]) == "unknown"


def test_the_waves_check_uses_the_tensor_kernel_not_a_memset():
    w = gemm("bf16", 8192, 8192, 8192)
    ks = [kern(2, cls="none", name="memset"), kern(1_000_000, cls="wgmma", name="gemm")]
    assert evaluate(w, SRC90, DST90, obs(w, 3.0, *ks)).in_slice
    # a small tensor kernel next to a huge helper must still fail
    ks = [kern(10_000_000, cls="none"), kern(10, cls="wgmma")]
    assert "many_waves" in _names(evaluate(w, SRC90, DST90, obs(w, 3.0, *ks)))
