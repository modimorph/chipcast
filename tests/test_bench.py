"""Bench kit (S7): dry run, kernel capture parsing, smoke gate, output shape. No torch, no GPU."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench"
sys.path.insert(0, str(BENCH))

import common
import run_suite

from chipcast.schema import Measurement
from chipcast.workloads import analytic as chipcast_analytic
from chipcast.workloads import load_suite, v0_workloads

ENV = {
    "gpu_name": "NVIDIA GeForce RTX 4090",
    "driver": "560.94",
    "cuda": "12.6",
    "torch": "2.5.1",
    "cublas": "12.6.4.1",
    "sm_clock_mhz": 2520,
    "mem_clock_mhz": 10501,
    "power_limit_w": 450.0,
    "temp_c": 40.0,
    "throttle_reasons": "0x0000000000000000",
    "clocks_locked": False,
    "ncu_available": False,
}


def _args(**over):
    d = {
        "run_id": "r1",
        "chip": "rtx4090",
        "provider": "pc4090",
        "freeze_id": "v0.rtx4090.20261117T100000",
        "freeze_sha": "0" * 40,
        "job_id": "",
        "api": "local",
        "iters": 50,
        "warmup": 10,
        "card": "x",
    }
    d.update(over)
    return argparse.Namespace(**d)


def test_dry_run_lists_every_workload_with_a_kernels_field_and_never_imports_torch():
    code = (
        "import sys; sys.path.insert(0, 'bench'); import run_suite; "
        "rc = run_suite.main(['--dry-run']); print('TORCH_LOADED', 'torch' in sys.modules); sys.exit(rc)"
    )
    p = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [json.loads(x) for x in p.stdout.splitlines() if x.startswith("{")]
    assert len(lines) == 56
    assert all("kernels" in x and x["kernels"] == [] for x in lines)
    assert "TORCH_LOADED False" in p.stdout
    assert "dry run: 56 workloads" in p.stderr


def test_bench_analytic_model_equals_the_predictor_side_for_every_workload():
    for w in load_suite(ROOT / "suites" / "v0.yaml"):
        a = chipcast_analytic(w)
        assert common.analytic(w.dump()) == (a.flops, a.bytes), w.workload_id


def test_bench_suite_loader_reads_the_same_56_workloads():
    ws = common.load_suite(ROOT / "suites" / "v0.yaml")
    assert [w["workload_id"] for w in ws] == [w.workload_id for w in v0_workloads()]


@pytest.mark.parametrize(
    ("name", "cls"),
    [
        ("ampere_bf16_s16816gemm_bf16_128x128_ldg8_f2f_stages_32x5_tn", "mma_sync"),
        ("sm89_xmma_gemm_bf16bf16_bf16f32_f32_tn_n_tilesize128x128x32", "mma_sync"),
        (
            "void cutlass_80_tensorop_bf16_s16816gemm_relu_bf16_256x128_32x3_tn_align8",
            "mma_sync",
        ),
        (
            "sm90_xmma_gemm_bf16bf16_bf16f32_f32_tn_n_tilesize128x128x64_warpgroupsize1x1x1",
            "wgmma",
        ),
        ("nvjet_sm90_tst_128x256_64x4_2x1_v_bz_coopA_TNT", "wgmma"),
        ("nvjet_sm100_tst_256x256_64x4_2x1_v_bz_TNT", "tcgen05"),
        (
            "void at::native::vectorized_elementwise_kernel<4, at::native::CUDAFunctor_add<float>>",
            "none",
        ),
        ("Memset (Device)", "none"),
        ("void at::native::elementwise_kernel<128, 2>", "none"),
        ("some_vendor_kernel_we_have_never_seen", "unknown"),
        # names seen in a real 4090 trace (17 Nov 2026, torch 2.14.1+cu130)
        ("ampere_bf16_s16816gemm_bf16_128x64_ldg8_f2f_stages_32x6_nn", "mma_sync"),
        (
            "std::enable_if<!(false), void>::type internal::gemvx::kernel<int, int, __nv_bfloat16>",
            "none",
        ),
        (
            "void pytorch_flash::flash_fwd_splitkv_kernel<Flash_fwd_kernel_traits<128, 64, 128, 4>>",
            "mma_sync",
        ),
        (
            "void pytorch_flash::flash_fwd_splitkv_combine_kernel<Flash_fwd_kernel_traits<128>>",
            "none",
        ),
    ],
)
def test_kernel_name_to_instruction_class(name, cls):
    assert common.classify_kernel(name) == cls


def test_a_gemv_kernel_is_not_mistaken_for_a_tensor_core_gemm():
    assert common.classify_kernel("sm90_xmma_gemv_bf16_something") == "unknown"


def test_kernels_from_trace_reads_grid_block_and_ignores_non_kernel_events():
    trace = {
        "traceEvents": [
            {"ph": "X", "cat": "cpu_op", "name": "aten::mm", "args": {}},
            {
                "ph": "X",
                "cat": "kernel",
                "name": "ampere_bf16_s16816gemm_bf16_128x128",
                "args": {
                    "grid": [32, 32, 1],
                    "block": [256, 1, 1],
                    "registers per thread": 128,
                },
            },
            {
                "ph": "X",
                "cat": "kernel",
                "name": "ampere_bf16_s16816gemm_bf16_128x128",
                "args": {"grid": [32, 32, 1], "block": [256, 1, 1]},
            },
            {"ph": "X", "cat": "kernel", "name": "Memset (Device)", "args": {}},
        ]
    }
    ks = common.kernels_from_trace(trace)
    assert len(ks) == 2  # the repeated launch is listed once
    assert ks[0] == {
        "name": "ampere_bf16_s16816gemm_bf16_128x128",
        "grid": [32, 32, 1],
        "block": [256, 1, 1],
        "instr_class": "mma_sync",
    }
    # a kernel with no grid in the trace gets [0,0,0], which the preconditions refuse (fail closed)
    assert ks[1]["grid"] == [0, 0, 0] and ks[1]["instr_class"] == "none"


def test_trace_kernels_fit_the_measurement_schema():
    ks = common.kernels_from_trace(
        {
            "traceEvents": [
                {
                    "cat": "kernel",
                    "name": "x",
                    "args": {"grid": [1, 2, 3], "block": [4, 5, 6]},
                }
            ]
        }
    )
    w = next(w for w in v0_workloads() if w.workload_id == "copy.64MiB")
    line = run_suite.make_measurement(
        args=_args(),
        w=w.dump(),
        median_ms=0.12,
        q25_ms=0.11,
        q75_ms=0.13,
        kernels=ks,
        env=ENV,
        start_utc="2026-11-17T10:00:00Z",
        anomaly=None,
    )
    m = Measurement.model_validate(line)
    assert m.order_witness == "self" and m.provider_job.job_id == "r1"
    assert m.kernels[0].instr_class == "unknown"


def test_summary_statistics_by_hand():
    assert common.summarize([1.0, 2.0, 3.0, 4.0, 5.0]) == (3.0, 2.0, 4.0)
    med, q25, q75 = common.summarize([10.0, 12.0])
    assert (med, q25, q75) == (11.0, 10.5, 11.5)


def test_pool_rotation_sizes():
    assert common.pool_size(32 * common.MIB) == 16  # 16 x 32 MiB = 512 MiB
    assert common.pool_size(common.MIB) == common.MAX_POOL
    assert common.pool_size(2000 * common.MIB) == 1


def test_parse_smi_refuses_to_invent_numbers():
    row = ["NVIDIA GeForce RTX 4090", "560.94", "2520", "10501", "450.00", "40"]
    env = common.parse_smi(row, "0x0")
    assert env["sm_clock_mhz"] == 2520 and env["power_limit_w"] == 450.0
    with pytest.raises(RuntimeError, match="refusing to invent"):
        common.parse_smi([*row[:2], "[N/A]", *row[3:]], "0x0")


CARD = {"bw_gb_s": 1000.0, "bf16_tflops": 100.0}


def _w(wid):
    return next(
        w
        for w in common.load_suite(ROOT / "suites" / "v0.yaml")
        if w["workload_id"] == wid
    )


def test_smoke_gate_copy_threshold():
    w = _w("copy.1GiB")  # moves 2 GiB = 2.147483648e9 bytes
    ms_at_80pct = 2.147483648e9 / (800e9) * 1e3
    ms_at_60pct = 2.147483648e9 / (600e9) * 1e3
    assert run_suite.smoke_verdict("copy.1GiB", ms_at_80pct, w, CARD) is None
    msg = run_suite.smoke_verdict("copy.1GiB", ms_at_60pct, w, CARD)
    assert msg and "60%" in msg and "need 70%" in msg


def test_smoke_gate_gemm_threshold():
    w = _w("gemm_bf16.8192x8192x8192")
    flops = 2 * 8192**3
    assert (
        run_suite.smoke_verdict(w["workload_id"], flops / 60e12 * 1e3, w, CARD) is None
    )
    assert run_suite.smoke_verdict(w["workload_id"], flops / 40e12 * 1e3, w, CARD)
    assert run_suite.smoke_verdict("copy.64MiB", 1000.0, _w("copy.64MiB"), CARD) is None


class _FakeBench:
    pass


def test_run_times_first_then_profiles_untimed_and_stops_on_a_failed_smoke_gate(
    monkeypatch, capsys
):
    calls: list[str] = []

    def fake_time(b, warmup, iters):
        calls.append("time")
        return (10.0, 9.0, 11.0)  # 10 ms for the 1 GiB copy: ~215 GB/s, far under 70%

    def fake_profile(b):
        calls.append("profile")
        return [
            {"name": "k", "grid": [1, 1, 1], "block": [1, 1, 1], "instr_class": "none"}
        ]

    monkeypatch.setattr(common, "time_cuda", fake_time)
    monkeypatch.setattr(common, "profile_kernels", fake_profile)
    monkeypatch.setattr(common, "capture_env", lambda: dict(ENV))
    monkeypatch.setattr(common, "extra_env_info", lambda: {"arch_list": ["sm_89"]})
    monkeypatch.setattr(run_suite, "builder_for", lambda w: lambda w2: _FakeBench())
    monkeypatch.setattr(
        run_suite,
        "load_card_numbers",
        lambda p: {"bw_gb_s": 1008.0, "bf16_tflops": 165.2},
    )
    ws = common.load_suite(ROOT / "suites" / "v0.yaml")
    rc = run_suite.run(_args(), ws)
    out = capsys.readouterr()
    assert rc == run_suite.EXIT_SMOKE
    assert calls == [
        "time",
        "profile",
    ]  # timed loop first, one untimed profile after, then stop
    rows = [json.loads(x) for x in out.out.splitlines()]
    assert len(rows) == 1 and rows[0]["workload_id"] == "copy.1GiB"
    assert rows[0]["anomaly"].startswith("smoke gate:")
    Measurement.model_validate(rows[0])
    assert "STOP smoke gate" in out.err


def test_run_skips_a_workload_that_raises_skip_and_writes_no_line(monkeypatch, capsys):
    def fake_builder(w):
        def build(w2):
            if w2["dtype"] == "fp8":
                raise common.Skip("no fp8 here")
            return _FakeBench()

        return build

    monkeypatch.setattr(common, "time_cuda", lambda b, w, i: (0.5, 0.4, 0.6))
    monkeypatch.setattr(common, "profile_kernels", lambda b: [])
    monkeypatch.setattr(common, "capture_env", lambda: dict(ENV))
    monkeypatch.setattr(common, "extra_env_info", dict)
    monkeypatch.setattr(run_suite, "builder_for", fake_builder)
    monkeypatch.setattr(
        run_suite,
        "load_card_numbers",
        lambda p: {"bw_gb_s": 1.0, "bf16_tflops": 1.0e-9},
    )
    ws = [
        w for w in common.load_suite(ROOT / "suites" / "v0.yaml") if w["kind"] == "gemm"
    ]
    ws = [
        w for w in ws if w["workload_id"] != "gemm_bf16.8192x8192x8192"
    ]  # keep the smoke gemm out
    rc = run_suite.run(_args(), ws)
    out = capsys.readouterr()
    ids = [json.loads(x)["workload_id"] for x in out.out.splitlines()]
    assert rc == 0
    assert all("fp8" not in i for i in ids) and len(ids) == 23 - 1
    assert out.err.count("SKIP ") == 18
