"""Issue #62 follow-up: minor hardening of the noise-floor script. Synthetic data only."""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

from chipcast.noise_floor import OVER, compare, rel_gap, values_by_workload


def _script():
    path = Path(__file__).parent.parent / "scripts" / "noise_floor.py"
    spec = importlib.util.spec_from_file_location("noise_floor_followup", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _repo(tmp_path: Path, files: dict[str, str]) -> None:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "x")
    _git(tmp_path, "config", "user.email", "x@x.x")
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "x")


def _rows(values: dict[str, float]) -> str:
    return "".join(
        json.dumps({"workload_id": k, "value": v}) + "\n" for k, v in values.items()
    )


def _run(mod, tmp_path: Path, text: str, capsys: pytest.CaptureFixture[str]):
    _repo(tmp_path, {"m.jsonl": text})
    mod.PAIRS = [("t", "m.jsonl", "m.jsonl", "n")]
    code = mod.main(["--ref", "HEAD", "--repo", str(tmp_path)])
    return code, capsys.readouterr()


def test_lone_surrogate_id_is_rejected_with_row_context():
    with pytest.raises(
        ValueError, match=r"src row 2: workload_id must encode as UTF-8"
    ):
        values_by_workload(
            [
                {"workload_id": "a", "value": 1.0},
                {"workload_id": "x\ud800", "value": 1.0},
            ],
            "src",
        )


def test_lone_surrogate_id_in_a_file_exits_2_without_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    text = '{"workload_id": "ok", "value": 1.0}\n{"workload_id": "x\\ud800", "value": 1.0}\n'
    code, cap = _run(_script(), tmp_path, text, capsys)
    err = cap.err.strip().splitlines()
    assert code == 2 and cap.out == ""
    assert len(err) == 1 and "HEAD:m.jsonl row 2" in err[0] and "UTF-8" in err[0]


def test_table_print_failure_is_inside_the_handler(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    mod = _script()
    _repo(tmp_path, {"m.jsonl": _rows({"a": 1.0, "b": 2.0})})
    mod.PAIRS = [("t", "m.jsonl", "m.jsonl", "n")]

    def boom(*a, **k):
        raise UnicodeEncodeError("utf-8", "x", 0, 1, "surrogates not allowed")

    monkeypatch.setattr(mod, "noise_floor_section", boom)
    assert mod.main(["--ref", "HEAD", "--repo", str(tmp_path)]) == 2
    cap = capsys.readouterr()
    assert cap.out == "" and len(cap.err.strip().splitlines()) == 1


@pytest.mark.parametrize(
    "line",
    [
        '{"workload_id": "a", "value": 1.0, "value": 2.0}',
        '{"workload_id": "a", "workload_id": "b", "value": 1.0}',
    ],
)
def test_duplicate_json_keys_are_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], line: str
):
    code, cap = _run(
        _script(),
        tmp_path,
        '{"workload_id": "ok", "value": 1.0}\n' + line + "\n",
        capsys,
    )
    err = cap.err.strip().splitlines()
    assert code == 2 and len(err) == 1
    assert "HEAD:m.jsonl row 2" in err[0] and "duplicate key" in err[0]


def test_huge_int_value_keeps_row_context():
    for bad in (10**5000, -(10**5000)):
        with pytest.raises(ValueError, match=r"src row 2: .*too long to print"):
            values_by_workload(
                [
                    {"workload_id": "a", "value": 1.0},
                    {"workload_id": "b", "value": bad},
                ],
                "src",
            )
    with pytest.raises(ValueError, match=r"src row 1: .*too long to print"):
        values_by_workload([{"workload_id": "a", "value": 10**5000}], "src")


def test_whitespace_only_git_stderr_gives_one_line_not_index_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    mod = _script()

    def fail(*a, **k):
        raise subprocess.CalledProcessError(
            128, ["git", "show"], output="", stderr=" \n\t\n"
        )

    monkeypatch.setattr(mod, "load", fail)
    assert mod.main(["--repo", str(tmp_path)]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert (
        len(err) == 1
        and "cannot read from ref" in err[0]
        and "IndexError" not in err[0]
    )


# near the 10% line; scaling before subtracting was 3 to 4 ulp off on these pairs
NEAR_TEN = [(3.0, 2.728435960818272), (5.0, 4.506190098057482), (5.0, 4.54738544712285)]


@pytest.mark.parametrize(("a", "b"), NEAR_TEN)
def test_gap_is_within_one_ulp_of_the_exact_value(a: float, b: float):
    exact = float(2 * (Fraction(a) - Fraction(b)) / (Fraction(a) + Fraction(b)))
    assert abs(rel_gap(a, b) - exact) <= math.ulp(exact)
    assert abs(rel_gap(b, a) - exact) <= math.ulp(exact)


def test_gap_equal_to_the_line_is_not_listed():
    a, b = NEAR_TEN[0]
    exact = float(2 * (Fraction(a) - Fraction(b)) / (Fraction(a) + Fraction(b)))
    assert compare({"x": a}, {"x": b}, {}, over=exact)["over"] == []
    assert compare({"x": 21.0}, {"x": 18.9}, {})["over"][0]["gap"] > OVER


def test_two_blob_success_through_main(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    mod = _script()
    a = {"w1": 1.0, "w2": 2.0, "w3": 4.0}
    b = {"w1": 1.0, "w2": 2.0 * 21 / 19, "w3": 8.0}
    files = {}
    for _label, pa, pb, _note in mod.PAIRS:
        files[pa], files[pb] = _rows(a), _rows(b)
    _repo(tmp_path, files)
    assert mod.main(["--ref", "HEAD", "--repo", str(tmp_path)]) == 0
    cap = capsys.readouterr()
    assert cap.err == "" and cap.out.count("## Run-to-run gap:") == len(mod.PAIRS)
    assert "n = 3 workloads in 1 families. Median gap 10.0%" in cap.out
    assert mod.main(["--ref", "HEAD", "--repo", str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data) == len(mod.PAIRS) and data[0]["n"] == 3
    assert "w3" in [r["workload_id"] for r in data[0]["over"]]
