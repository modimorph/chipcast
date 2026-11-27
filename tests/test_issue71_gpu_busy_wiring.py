"""Issue #71, part 2: the gate inside run_suite.py, the env fields, settle.

CPU only: fake nvidia-smi readers. A real busy 4090 is not tested.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ENV, measurement_dict
from ledger_support import T0, World
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

import common
import gpu_busy
import ledger_support
import run_suite

from chipcast.schema import EnvInfo, Measurement

_REAL_GATE = gpu_busy.gate
IDLE = "0, 431\n"
BUSY = "97, 2100\n"
NOSMI = FileNotFoundError("nvidia-smi")
REASON_BUSY = "contaminated run"
REASON_UNCHECKED = "GPU load was not checked"


def reader(*outputs):
    calls = []

    def run():
        calls.append(1)
        out = outputs[min(len(calls), len(outputs)) - 1]
        if isinstance(out, Exception):
            raise out
        return out

    return run


def gate(run, **kw):
    kw.setdefault("sleep", lambda s: None)
    return _REAL_GATE(run, **kw)


def fake_smi(monkeypatch, *outputs):
    """Make every gate call inside run_suite read from `outputs`, with no waiting."""
    monkeypatch.setattr(
        gpu_busy,
        "gate",
        lambda **k: _REAL_GATE(reader(*outputs), sleep=lambda s: 0, **k),
    )


def test_env_fields_are_additive_and_validated():
    EnvInfo.model_validate(ENV)  # old lines stay valid
    fields = {
        "pre_gpu_util": 3.0,
        "pre_mem_used_mib": 431.0,
        "gpu_gate": "idle",
        "contaminated": False,
    }
    assert EnvInfo.model_validate({**ENV, **fields}).gpu_gate == "idle"
    m = measurement_dict()
    m["env"] = {**m["env"], **fields}
    Measurement.model_validate(m)
    with pytest.raises(ValidationError):
        EnvInfo.model_validate({**ENV, "pre_gpu_util": float("nan")})
    with pytest.raises(ValidationError):
        EnvInfo.model_validate({**ENV, "contaminated": "maybe"})
    with pytest.raises(ValidationError):
        EnvInfo.model_validate({**ENV, "gpu_gate": "fine"})


def test_fields_of_a_result_are_exactly_the_env_fields():
    keys = {"pre_gpu_util", "pre_mem_used_mib", "gpu_gate", "contaminated"}
    for r in (
        gate(reader(BUSY), allow_busy=True),
        gate(reader(IDLE)),
        gate(reader(""), allow_unchecked=True),
    ):
        env = gpu_busy.env_fields(r)
        assert set(env) == keys
        EnvInfo.model_validate({**ENV, **env})
    nc = gpu_busy.env_fields(gate(reader(""), allow_unchecked=True))
    assert nc["gpu_gate"] == "not_checked" and nc["contaminated"] is None


def _line(**env):
    m = measurement_dict()
    m["env"] = {**m["env"], **env}
    return m


def test_measurement_rejects_a_contaminated_line_and_names_why():
    for env in (
        {"contaminated": True, "gpu_gate": "busy_overridden"},
        {"contaminated": True},
        {"gpu_gate": "busy_overridden"},
    ):
        with pytest.raises(ValidationError, match=REASON_BUSY):
            Measurement.model_validate(_line(**env))


def test_measurement_rejects_an_unchecked_line_and_names_why():
    with pytest.raises(ValidationError, match=REASON_UNCHECKED):
        Measurement.model_validate(_line(gpu_gate="not_checked"))


def test_measurement_still_accepts_old_idle_and_unmarked_lines():
    Measurement.model_validate(measurement_dict())  # no fields at all
    Measurement.model_validate(_line(gpu_gate="idle", contaminated=False))
    Measurement.model_validate(_line(pre_gpu_util=None, gpu_gate=None))


@pytest.mark.parametrize(
    ("env", "reason"),
    [
        ({"contaminated": True, "gpu_gate": "busy_overridden"}, REASON_BUSY),
        ({"gpu_gate": "not_checked"}, REASON_UNCHECKED),
    ],
)
def test_settle_does_not_score_the_line_and_names_the_reason(monkeypatch, env, reason):
    """A contaminated or unchecked line is written by run_suite and read by settle, which
    refuses to score it: check 5 fails with the reason (no protected file is changed)."""
    from chipcast.settle import settle_run

    real = ledger_support.measurement_dict
    monkeypatch.setattr(
        ledger_support,
        "measurement_dict",
        lambda **o: {**(m := real(**o)), "env": {**m["env"], **env}},
    )
    w = World()
    fr = w.freeze(T0)
    w.measure(
        fr,
        provider_start=T0 + dt.timedelta(seconds=120),
        end=T0 + dt.timedelta(seconds=600),
    )
    st = settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)[0]
    bad = [c for c in st.checks if not c.ok and reason in c.detail]
    assert bad and not st.ok, [(c.name, c.ok, c.detail) for c in st.checks]
    assert "measurement fails the schema" in bad[0].detail


def _run_args(**over):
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
        "check_gpu": True,
        "allow_busy_gpu": False,
        "allow_unchecked_gpu": False,
        "gpu_max_util": None,
        "gpu_max_mem_mib": None,
    }
    return argparse.Namespace(**{**d, **over})


def _bench(monkeypatch):
    """Fake everything but the gate. Returns the list of capture_env calls."""
    seen = []
    monkeypatch.setattr(common, "time_cuda", lambda b, w, i: (50.0, 49.0, 51.0))
    monkeypatch.setattr(common, "profile_kernels", lambda b: [])
    monkeypatch.setattr(common, "capture_env", lambda: seen.append(1) or dict(ENV))
    monkeypatch.setattr(common, "extra_env_info", dict)
    monkeypatch.setattr(run_suite, "builder_for", lambda w: lambda w2: object())
    monkeypatch.setattr(
        run_suite, "load_card_numbers", lambda p: {"bw_gb_s": 1.0, "bf16_tflops": 1.0}
    )
    return seen


def _copy_row():
    return [
        w
        for w in common.load_suite(ROOT / "suites" / "v0.yaml")
        if w["workload_id"] == "copy.64MiB"
    ]


@pytest.mark.parametrize(
    ("smi", "word"), [(BUSY, "GPU BUSY"), ("[N/A], 400\n", "NOT CHECKED")]
)
def test_run_refuses_a_busy_or_unchecked_gpu_with_exit_6(
    monkeypatch, capsys, smi, word
):
    seen = _bench(monkeypatch)
    fake_smi(monkeypatch, smi)
    assert run_suite.run(_run_args(), _copy_row()) == 6 == run_suite.EXIT_GPU_BUSY
    out = capsys.readouterr()
    assert out.out == "" and seen == [] and word in out.err  # nothing measured


def test_run_busy_then_timeout_is_still_a_refusal(monkeypatch):
    _bench(monkeypatch)
    fake_smi(monkeypatch, BUSY, subprocess.TimeoutExpired("nvidia-smi", 30))
    assert run_suite.run(_run_args(), _copy_row()) == 6


def test_run_idle_writes_idle_fields_on_every_line(monkeypatch, capsys):
    _bench(monkeypatch)
    fake_smi(monkeypatch, IDLE)
    assert run_suite.run(_run_args(), _copy_row()) == 0
    row = json.loads(capsys.readouterr().out.splitlines()[0])
    assert row["env"]["gpu_gate"] == "idle" and row["env"]["contaminated"] is False
    Measurement.model_validate(row)  # an idle line is scored


def test_run_override_writes_contaminated_lines_that_settle_will_not_score(
    monkeypatch, capsys
):
    _bench(monkeypatch)
    fake_smi(monkeypatch, BUSY)
    assert run_suite.run(_run_args(allow_busy_gpu=True), _copy_row()) == 0
    row = json.loads(capsys.readouterr().out.splitlines()[0])  # written, not dropped
    assert row["env"]["contaminated"] is True and row["env"]["pre_gpu_util"] == 97
    with pytest.raises(ValidationError, match=REASON_BUSY):
        Measurement.model_validate(row)


def test_run_unchecked_override_writes_not_checked_lines(monkeypatch, capsys):
    _bench(monkeypatch)
    fake_smi(monkeypatch, NOSMI)
    assert run_suite.run(_run_args(allow_unchecked_gpu=True), _copy_row()) == 0
    row = json.loads(capsys.readouterr().out.splitlines()[0])
    assert (
        row["env"]["gpu_gate"] == "not_checked" and row["env"]["contaminated"] is None
    )
    with pytest.raises(ValidationError, match=REASON_UNCHECKED):
        Measurement.model_validate(row)


def test_run_without_check_gpu_never_reads_the_host_gpu(monkeypatch, capsys):
    """Direct callers of run() (existing tests) do not depend on the host GPU."""
    _bench(monkeypatch)
    monkeypatch.setattr(gpu_busy, "gate", lambda **k: pytest.fail("gate was called"))
    assert run_suite.run(_run_args(check_gpu=False), _copy_row()) == 0
    row = json.loads(capsys.readouterr().out.splitlines()[0])
    assert "gpu_gate" not in row["env"]


def _main_args(*extra):
    base = ["--suite", str(ROOT / "suites" / "v0.yaml"), "--chip", "rtx4090"]
    base += ["--card", str(ROOT / "cards" / "rtx4090.yaml"), "--provider", "pc4090"]
    base += ["--run-id", "R", "--freeze-id", "F", "--freeze-sha", "S"]
    return base + list(extra)


def test_main_asks_run_to_check_the_gpu_and_passes_the_flags(monkeypatch):
    got = {}
    monkeypatch.setattr(run_suite, "freeze_order_guard", lambda *a: None)
    monkeypatch.setattr(run_suite, "run", lambda args, ws: got.update(vars(args)) or 0)
    extra = ["--allow-busy-gpu", "--allow-unchecked-gpu", "--gpu-max-util", "30"]
    assert run_suite.main(_main_args(*extra)) == 0
    assert got["check_gpu"] is True and got["allow_busy_gpu"] is True
    assert got["allow_unchecked_gpu"] is True and got["gpu_max_util"] == 30.0
