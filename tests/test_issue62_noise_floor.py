"""Issue #62: run-to-run gap of two runs. Synthetic pairs only; no ledger, no network."""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
from pathlib import Path

import pytest

from chipcast.noise_floor import compare, rel_gap, values_by_workload
from chipcast.report import noise_floor_section
from chipcast.workloads import family, v0_workloads


def _script(name: str):
    path = Path(__file__).parent.parent / "scripts" / "noise_floor.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _repo(tmp_path: Path, text: str) -> None:
    (tmp_path / "m.jsonl").write_text(text)
    for a in ("init -q", "config user.name x", "config user.email x@x.x"):
        subprocess.run(["git", "-C", str(tmp_path), *a.split()], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "m.jsonl"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "x"], check=True)


def test_known_five_percent_gap_prints_five():
    # gap g: b = a * (1 + g/2) / (1 - g/2), here g = 5%
    a = {"w1": 1.0, "w2": 2.0}
    b = {k: v * (1.025 / 0.975) for k, v in a.items()}
    res = compare(a, b, {"w1": "f", "w2": "f"})
    assert res["median_gap"] == pytest.approx(0.05)
    assert res["p90_gap"] == pytest.approx(0.05)
    assert res["median_signed"] == pytest.approx(-0.05)
    md = "\n".join(noise_floor_section(res, "synthetic"))
    assert "Median gap 5.0%" in md
    assert "n = 2 workloads in 1 families" in md


def test_over_threshold_list_and_p90():
    a = {f"w{i}": 1.0 for i in range(10)}
    b = dict(a)
    b["w9"] = 2.0  # gap 2/3
    res = compare(a, b, {k: "f" for k in a})
    assert [r["workload_id"] for r in res["over"]] == ["w9"]
    assert res["median_gap"] == 0.0
    assert res["max_gap"] == pytest.approx(2 / 3)


def test_unshared_ids_are_counted_not_compared():
    res = compare({"x": 1.0, "y": 1.0}, {"x": 1.0, "z": 1.0}, {})
    assert (res["n"], res["only_a"], res["only_b"]) == (1, 1, 1)
    with pytest.raises(ValueError):
        compare({"x": 1.0}, {"y": 1.0}, {})


def test_bad_values_refused():
    with pytest.raises(ValueError):
        rel_gap(0.0, 1.0)
    with pytest.raises(ValueError):
        values_by_workload([{"workload_id": "a", "value": 1}] * 2)


def test_families_of_suite_v0_is_21():
    # 12 gemm families + 2 attention + 5 gemv + copy + launch
    assert len({family(w) for w in v0_workloads()}) == 21


def test_read_ref_is_read_only(tmp_path: Path):
    _repo(tmp_path, json.dumps({"workload_id": "a", "value": 2.0}) + "\n")
    (tmp_path / "m.jsonl").write_text("changed\n")  # the working file differs from HEAD
    read_ref = _script("noise_floor_script").read_ref
    assert read_ref(tmp_path, "HEAD", "m.jsonl") == [{"workload_id": "a", "value": 2.0}]


def test_p90_of_varied_gaps_is_interpolated():
    a = {f"w{i}": 1.0 for i in range(10)}
    b = {f"w{i}": (1 + i / 20) / (1 - i / 20) for i in range(10)}
    res = compare(a, b, {k: "f" for k in a})
    assert res["p90_gap"] == pytest.approx(0.81)  # rank 8.1 between 0.8 and 0.9
    assert res["median_gap"] == pytest.approx(0.45)


def test_infinite_and_nonpositive_values_are_excluded_and_reported():
    a = {"x": 1.0, "y": float("inf"), "z": 0.0, "ok": 2.0}
    b = {"x": 1.0, "y": 1.0, "z": 1.0, "ok": 2.0}
    res = compare(a, b, {})
    assert res["n"] == 2
    assert res["excluded"] == ["y", "z"]
    assert math.isfinite(res["median_gap"]) and math.isfinite(res["p90_gap"])
    md = "\n".join(noise_floor_section(res, "synthetic"))
    assert "Excluded" in md
    assert "NaN" not in json.dumps(res)


def test_unpaired_ids_are_printed():
    res = compare({"x": 1.0, "y": 1.0, "p": 1.0}, {"x": 1.0, "z": 1.0}, {})
    assert (res["only_a"], res["only_b"]) == (2, 1)
    md = "\n".join(noise_floor_section(res, "synthetic"))
    assert "only in a: 2" in md and "only in b: 1" in md


def test_missing_ref_gives_one_line_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    mod = _script("noise_floor_script2")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    rc = mod.main(["--ref", "no/such-ref", "--repo", str(tmp_path)])
    err = capsys.readouterr().err
    assert rc != 0 and len(err.strip().splitlines()) == 1
    assert "no/such-ref" in err and "Traceback" not in err


def test_null_or_missing_value_names_file_and_row():
    for bad in ({"workload_id": "b", "value": None}, {"workload_id": "b"}):
        with pytest.raises(ValueError, match=r"ref:m\.jsonl row 2"):
            values_by_workload([{"workload_id": "a", "value": 1.0}, bad], "ref:m.jsonl")


def test_values_near_float_max_do_not_overflow():
    res = compare({"x": 1.7e308}, {"x": 1e307}, {})
    assert res["max_gap"] == pytest.approx(1.6 / 0.9)
    assert res["median_signed"] == pytest.approx(1.6 / 0.9)


BAD_VALUES = ["1e999", "[[1.0]]", '{"v":1}', "true", '"x1"', '"NaN"', "NaN"]
BAD_VALUES += ["-2.0", "0", "1" + "0" * 309]
BAD_IDS = ['["a"]', '{"k":1}', '""', "7"]


@pytest.mark.parametrize(
    "rec",
    [f'{{"workload_id": "a", "value": {v}}}' for v in BAD_VALUES]
    + [f'{{"workload_id": {i}, "value": 1.0}}' for i in BAD_IDS]
    + ["[1, 2]", "not json"],
)
def test_odd_json_exits_2_with_one_line_naming_file_and_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], rec: str
):
    mod = _script("noise_floor_script3")
    _repo(tmp_path, f'{{"workload_id": "ok", "value": 1.0}}\n\n{rec}\n')
    mod.PAIRS = [("t", "m.jsonl", "m.jsonl", "n")]
    assert mod.main(["--ref", "HEAD", "--repo", str(tmp_path)]) == 2
    err = capsys.readouterr().err.strip().splitlines()  # row 3 = physical line
    assert (
        len(err) == 1 and "HEAD:m.jsonl row 3" in err[0] and "Traceback" not in err[0]
    )


def test_values_by_workload_raises_only_value_error():
    for bad in ({"workload_id": "a", "value": 10**310}, {"workload_id": [1]}):
        with pytest.raises(ValueError, match="run row 1"):
            values_by_workload([bad])
    assert values_by_workload([{"workload_id": "a", "value": "2.5"}]) == {"a": 2.5}


def test_unexpected_error_is_one_line_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    mod = _script("noise_floor_script4")
    monkeypatch.setattr(mod, "load", lambda *a: 1 / 0)
    assert mod.main(["--repo", str(tmp_path)]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "ZeroDivisionError" in err[0]
