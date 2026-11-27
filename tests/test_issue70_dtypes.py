"""Issue #70 (part): one dtype table; int8 is supported, fp16 and unknown dtypes are refused."""

from __future__ import annotations

from pathlib import Path

import pytest
from predictor_support import DST90, SRC90

from chipcast.cards import load_card
from chipcast.loop import PREDICTORS
from chipcast.predictors.base import Context, Observation
from chipcast.predictors.spec_roofline import SpecRoofline, roofline_ms
from chipcast.schema import Kernel, Workload
from chipcast.workloads import analytic, peak_field, v0_workloads

ROOT = Path(__file__).resolve().parents[1]


def wl(kind: str, dtype: str | None, **params) -> Workload:
    return Workload.model_validate(
        {
            "workload_id": "t",
            "suite": "t",
            "kind": kind,
            "class": "transferable",
            "dtype": dtype,
            "params": params,
        }
    )


def gemm(dtype: str | None, m=8192, n=4096, k=4096) -> Workload:
    return wl("gemm", dtype, m=m, n=n, k=k)


def attn(dtype: str) -> Workload:
    return wl(
        "attn_decode", dtype, batch=2, kv_len=1024, heads_q=32, heads_kv=8, head_dim=128
    )


def test_int8_gemm_uses_int8_peak_and_int32_output_bytes():
    w = gemm("int8", m=16, n=1024, k=4096)
    assert peak_field(w) == "int8"
    a = analytic(w)
    assert a.flops == 2.0 * 16 * 1024 * 4096
    assert a.bytes == (16 * 4096 + 4096 * 1024) * 1 + 16 * 1024 * 4


def test_int8_roofline_reads_the_card_int8_peak():
    card = load_card(ROOT / "cards" / "rtx4090.yaml")
    w = gemm("int8")
    expected = analytic(w).flops / (660.6 * 1e12) * 1e3
    assert roofline_ms(w, card) == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("dtype", ["fp16", "int4", "float32"])
def test_unsupported_dtype_is_refused_and_names_the_supported_ones(dtype):
    w = gemm(dtype)
    for call in (analytic, peak_field):
        with pytest.raises(ValueError, match=r"supported dtypes: bf16, fp8, int8"):
            call(w)
    card = load_card(ROOT / "cards" / "rtx4090.yaml")
    with pytest.raises(ValueError, match=dtype):
        roofline_ms(w, card)


@pytest.mark.parametrize("dtype", ["bf16", "fp8", None])
def test_existing_dtypes_keep_their_bytes(dtype):
    eb = 1 if dtype == "fp8" else 2
    a = analytic(gemm(dtype, m=16, n=1024, k=4096))
    assert a.bytes == (16 * 4096 + 4096 * 1024) * eb + 16 * 1024 * 2


@pytest.mark.parametrize("dtype", ["fp8", "int8", "fp16"])
def test_attn_decode_non_bf16_is_refused(dtype):
    # bench/attn_decode.py measures a bf16 KV cache only; a row for another KV dtype would be
    # scored against the wrong measurement
    for call in (analytic, peak_field):
        with pytest.raises(ValueError, match=r"no bench for that KV dtype.*#73, #83"):
            call(attn(dtype))


def test_attn_decode_bf16_and_none_keep_main_values():
    q_o = 2.0 * 2 * 32 * 128 * 2
    kv = 2.0 * 2 * 8 * 1024 * 128 * 2
    for dt in ("bf16", None):
        assert analytic(attn(dt)).bytes == kv + q_o
        assert analytic(attn(dt)).flops == 4.0 * 2 * 32 * 1024 * 128
        assert peak_field(attn(dt)) == "bf16"


@pytest.mark.parametrize("dtype", ["fp8", "int8"])
def test_all_four_predictors_abstain_on_attn_decode_non_bf16(dtype):
    w = attn(dtype)
    kern = Kernel(name="k", grid=[100, 1, 1], block=[256, 1, 1], instr_class="none")  # type: ignore[arg-type]
    ctx = Context(
        workload=w,
        src_card=SRC90,
        dst_card=DST90,
        src_obs=Observation("t", "src90", 0.01, (kern,)),
    )
    assert set(PREDICTORS) == {
        "spec_roofline",
        "eff_transfer",
        "wave_scaling",
        "roofline_floor",
    }
    for name, cls in PREDICTORS.items():
        est, ab = cls().predict(ctx)
        assert est is None and ab is not None, name
        if name != "eff_transfer":  # its slice check fails first, with its own reasons
            assert any("no bench for that KV dtype" in r for r in ab.reasons), name


def test_attn_decode_bf16_prediction_equals_main():
    # hand value on a round card: 1000 GB/s, 100 TFLOPS. b1 kv1024: bytes 4_210_688 (main's
    # number), memory bound: 4_210_688 / 1e12 s = 0.004210688 ms.
    w = {x.workload_id: x for x in v0_workloads()}["attn_decode.b1.kv1024"]
    assert roofline_ms(w, SRC90) == pytest.approx(0.004210688, rel=1e-12)
    est, ab = SpecRoofline().predict(
        Context(workload=w, src_card=SRC90, dst_card=SRC90, src_obs=None)
    )
    assert ab is None and est.point == pytest.approx(0.004210688, rel=1e-12)


@pytest.mark.parametrize("bad", [0, -5, 1.5, "8"])
def test_impossible_shape_is_refused(bad):
    with pytest.raises(ValueError, match="'m' must be a positive integer"):
        analytic(gemm("bf16", m=bad))


def test_whole_valued_float_shape_is_accepted():
    assert analytic(gemm("bf16", m=16.0)) == analytic(gemm("bf16", m=16))


def test_zero_copy_bytes_is_refused():
    with pytest.raises(ValueError, match="'bytes'"):
        analytic(wl("copy", None, bytes=0))


# (flops, bytes, peak field) of v0 rows, taken from main at fa80b89 + PR #81 (the old code);
# a separate run also showed all 56 v0 rows equal main in flops, bytes and peak field.
V0_PINS = {
    "copy.1GiB": (0.0, 2147483648.0, "bf16"),
    "gemm_bf16.4096x4096x4096": (137438953472.0, 100663296.0, "bf16"),
    "gemm_fp8.4096x4096x4096": (137438953472.0, 67108864.0, "fp8"),
    "decode_gemv.4096x4096": (33554432.0, 33570816.0, "bf16"),
    "attn_decode.b1.kv1024": (16777216.0, 4210688.0, "bf16"),
    "attn_decode.b8.kv32768": (4294967296.0, 1073872896.0, "bf16"),
}


def test_v0_suite_is_unchanged():
    by_id = {w.workload_id: w for w in v0_workloads()}
    assert len(by_id) == 56
    for wid, (flops, nbytes, field) in V0_PINS.items():
        a = analytic(by_id[wid])
        assert (a.flops, a.bytes, peak_field(by_id[wid])) == (flops, nbytes, field), wid
    for w in by_id.values():  # no row is refused
        analytic(w)
        peak_field(w)
