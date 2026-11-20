"""Issue #7 (the SM clock under load): the bench reads clocks.sm while the GPU is busy.

No torch and no GPU: a fake `torch` module and a fake `nvidia-smi` stand in. What the real
clock reads on the H100 is not tested here; that needs the first H100 run.
"""

from __future__ import annotations

import argparse
import json
import sys
import types
from pathlib import Path

import pytest
from conftest import ENV, measurement_dict
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import common
import run_suite

from chipcast.schema import EnvInfo, Measurement


class _Bench:
    def __init__(self, log, divisor=1):
        self.log = log
        self.divisor = divisor

    def fn(self):
        self.log.append("launch")


def _fake_torch(log):
    t = types.ModuleType("torch")
    t.cuda = types.SimpleNamespace(synchronize=lambda: log.append("sync"))
    return t


def _fake_smi(log, clock="2595", throttle="0x0000000000000001"):
    def smi(fields):
        log.append(f"smi {fields}")
        if fields == "clocks.sm":
            return [clock]
        if fields in common.SMI_THROTTLE_NAMES:
            return [throttle]
        raise AssertionError(fields)

    return smi


def test_the_clock_is_read_while_the_queue_runs_then_the_gpu_is_synchronized(
    monkeypatch,
):
    log: list[str] = []
    monkeypatch.setitem(sys.modules, "torch", _fake_torch(log))
    monkeypatch.setattr(common, "_smi", _fake_smi(log))
    out = common.sample_loaded_clock(_Bench(log), 6.0)  # a 6 ms GEMM: 167 calls = 1 s
    assert out == {
        "loaded_sm_clock_mhz": 2595,
        "loaded_throttle_reasons": "0x0000000000000001",
        "loaded_busy_ms": pytest.approx(167 * 6.0),
    }
    launches = log.count("launch")
    assert launches == 167
    first_smi = log.index("smi clocks.sm")
    assert (
        log[:launches] == ["launch"] * launches
    )  # every launch first, the clock after them
    assert log[first_smi + 2 :] == ["sync"]  # then one synchronize, nothing after it


def test_a_workload_too_short_to_hold_the_gpu_busy_gets_no_sample(monkeypatch):
    log: list[str] = []
    monkeypatch.setitem(sys.modules, "torch", _fake_torch(log))
    monkeypatch.setattr(common, "_smi", _fake_smi(log))
    assert (
        common.sample_loaded_clock(_Bench(log), 0.002) == {}
    )  # 2000 calls = 4 ms of work
    assert log == []  # no launch, no clock read: nothing is invented


def test_an_unreadable_clock_gives_no_sample_and_a_stderr_note(monkeypatch, capsys):
    log: list[str] = []
    monkeypatch.setitem(sys.modules, "torch", _fake_torch(log))

    def broken(fields):
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr(common, "_smi", broken)
    assert common.sample_loaded_clock(_Bench(log), 6.0) == {}
    assert "LOADCLOCK unavailable: FileNotFoundError" in capsys.readouterr().err


def test_the_env_block_accepts_the_loaded_fields_and_old_lines_still_validate():
    EnvInfo.model_validate(ENV)  # a line from before the fields
    e = EnvInfo.model_validate(
        {
            **ENV,
            "loaded_sm_clock_mhz": 2595,
            "loaded_throttle_reasons": "0x1",
            "loaded_busy_ms": 1000.0,
        }
    )
    assert e.loaded_sm_clock_mhz == 2595
    with pytest.raises(ValidationError):
        EnvInfo.model_validate({**ENV, "loaded_sm_clock_mhz": "fast"})
    with pytest.raises(ValidationError):
        EnvInfo.model_validate({**ENV, "loaded_busy_ms": float("nan")})
    m = measurement_dict()
    m["env"] = {**m["env"], "loaded_sm_clock_mhz": 1980}
    Measurement.model_validate(m)


def _args():
    return argparse.Namespace(
        run_id="r1",
        chip="rtx4090",
        provider="pc4090",
        freeze_id="v0.rtx4090.20261117T100000",
        freeze_sha="0" * 40,
        job_id="",
        api="local",
        iters=50,
        warmup=10,
        card="x",
    )


def test_run_suite_stores_the_loaded_clock_on_gemm_lines_only(monkeypatch, capsys):
    taken: list[str] = []

    def fake_sample(b, med):
        taken.append("sample")
        return {
            "loaded_sm_clock_mhz": 2595,
            "loaded_throttle_reasons": "0x1",
            "loaded_busy_ms": 1000.0,
        }

    monkeypatch.setattr(common, "time_cuda", lambda b, w, i: (50.0, 49.0, 51.0))
    monkeypatch.setattr(common, "profile_kernels", lambda b: [])
    monkeypatch.setattr(common, "capture_env", lambda: dict(ENV))
    monkeypatch.setattr(common, "extra_env_info", dict)
    monkeypatch.setattr(common, "sample_loaded_clock", fake_sample)
    monkeypatch.setattr(run_suite, "builder_for", lambda w: lambda w2: object())
    monkeypatch.setattr(
        run_suite, "load_card_numbers", lambda p: {"bw_gb_s": 1.0, "bf16_tflops": 1.0}
    )
    ws = [
        w
        for w in common.load_suite(ROOT / "suites" / "v0.yaml")
        if w["workload_id"]
        in ("gemm_bf16.4096x4096x4096", "gemm_fp8.4096x4096x4096", "copy.64MiB")
    ]
    assert run_suite.run(_args(), ws) == 0
    rows = {
        r["workload_id"]: r
        for r in (json.loads(x) for x in capsys.readouterr().out.splitlines())
    }
    assert taken == ["sample", "sample"]  # the two GEMMs, not the copy
    for wid in ("gemm_bf16.4096x4096x4096", "gemm_fp8.4096x4096x4096"):
        assert rows[wid]["env"]["loaded_sm_clock_mhz"] == 2595
        Measurement.model_validate(rows[wid])
    assert "loaded_sm_clock_mhz" not in rows["copy.64MiB"]["env"]
    Measurement.model_validate(rows["copy.64MiB"])
