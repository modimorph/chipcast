"""Issue #62 step 2: control-subset drift and its noise floor, on synthetic runs only."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from chipcast.control_drift import (
    V0_RTX4090_CONTROL,
    control_gap,
    drifted,
    noise_floor,
)
from chipcast.workloads import v0_workloads

UP, DOWN = 1.025, 0.975


def _rows(scale: float = 1.0, timing: dict[str, str] | None = None) -> list[dict]:
    t = timing or {}
    out = []
    for i, w in enumerate(V0_RTX4090_CONTROL, 1):
        r = {"workload_id": w, "value": float(i) * scale}
        if w in t:
            r["timing"] = t[w]
        out.append(r)
    out.append({"workload_id": "launch.empty", "value": 0.008 * scale * 9})
    return out


def _script():
    path = Path(__file__).parent.parent / "scripts" / "control_drift.py"
    spec = importlib.util.spec_from_file_location("control_drift_script", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_control_rows_are_v0_rows():
    ids = {w.workload_id for w in v0_workloads()}
    assert len(V0_RTX4090_CONTROL) == 11
    assert set(V0_RTX4090_CONTROL) <= ids


def test_five_percent_drift_is_five_percent_and_flags():
    res = control_gap(_rows(), _rows(UP / DOWN))
    assert res["n"] == 11
    assert res["median_gap"] == pytest.approx(0.05)
    assert drifted(res["median_gap"], 0.01)


def test_equal_passes_give_zero_and_no_flag():
    res = control_gap(_rows(), _rows())
    assert res["median_gap"] == 0.0
    assert not drifted(res["median_gap"], 0.0)


def test_rows_outside_the_control_do_not_count():
    a, b = _rows(), _rows()
    b[-1]["value"] *= 3
    assert control_gap(a, b)["median_gap"] == 0.0


def test_method_mismatch_is_dropped_and_listed():
    w = V0_RTX4090_CONTROL[0]
    res = control_gap(_rows(), _rows(timing={w: "cuda_graph/v1"}))
    assert res["method_mismatch"] == [w]
    assert res["n"] == 10


def test_missing_control_row_is_listed():
    b = [r for r in _rows() if r["workload_id"] != "copy.1GiB"]
    res = control_gap(_rows(), b)
    assert res["missing"] == ["copy.1GiB"]
    assert res["n"] == 10


def test_no_shared_control_row_raises():
    with pytest.raises(ValueError, match="share no control row"):
        control_gap(_rows(), [{"workload_id": "launch.empty", "value": 1.0}])


def test_floor_is_median_of_pair_medians():
    g = 1.01 / 0.99
    res = noise_floor({"s1": _rows(), "s2": _rows(g), "s3": _rows(g * g)})
    assert res["n_pairs"] == 3
    assert res["floor"] == pytest.approx(0.02)
    assert res["pair_max"] == pytest.approx(2 * (g * g - 1) / (g * g + 1))


def test_floor_needs_two_sessions():
    with pytest.raises(ValueError, match="two sessions"):
        noise_floor({"s1": _rows()})


def _write(tmp: Path, name: str, rows: list[dict]) -> str:
    p = tmp / f"{name}.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return str(p)


def test_script_flags_a_drifting_session(tmp_path, capsys):
    mod = _script()
    g = 1.01 / 0.99
    cal = [_write(tmp_path, f"c{i}", _rows(g**i)) for i in range(3)]
    s = _write(tmp_path, "s", _rows())
    e = _write(tmp_path, "e", _rows(UP / DOWN))
    q = _write(tmp_path, "q", _rows())
    rc = mod.main(
        ["--calibrate", *cal, "--session", f"bad={s},{e}", "--session", f"ok={s},{q}"]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "Noise floor on the control rows: 2.000%" in out
    assert "## Control drift: bad\n\nFLAG" in out
    assert "## Control drift: ok\n\nno flag" in out


def test_script_json_and_fixed_floor(tmp_path, capsys):
    mod = _script()
    s = _write(tmp_path, "s", _rows())
    e = _write(tmp_path, "e", _rows(UP / DOWN))
    assert mod.main(["--floor", "0.06", "--session", f"x={s},{e}", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["sessions"][0]["flag"] is False
    assert got["sessions"][0]["median_gap"] == pytest.approx(0.05)


def test_script_refuses_both_or_neither(tmp_path, capsys):
    mod = _script()
    s = _write(tmp_path, "s", _rows())
    assert mod.main(["--session", f"x={s},{s}"]) == 2
    assert mod.main(["--floor", "0.1", "--calibrate", s, s]) == 2
    assert "exactly one" in capsys.readouterr().err
