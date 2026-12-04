"""CC1 (issue #91): schema-export is deterministic and check-run is read only and names every failure."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
from conftest import measurement_dict
from ledger_support import T0, World

from chipcast import cli
from chipcast.contract import schema_documents
from chipcast.schema import Measurement


def tree_digest(*roots: Path) -> str:
    h = hashlib.sha256()
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            for name in sorted(filenames):
                p = Path(dirpath) / name
                h.update(str(p.relative_to(root)).encode())
                h.update(p.read_bytes())
    return h.hexdigest()


@pytest.fixture
def frozen(monkeypatch):
    w = World()
    fr = w.freeze(T0)
    monkeypatch.chdir(w.repo)
    return w, fr


def good(fr, **over):
    return measurement_dict(
        **{"freeze_id": fr.freeze_id, "freeze_sha": fr.commit, **over}
    )


def write_run(tmp_path, lines):
    path = tmp_path / "run.jsonl"
    path.write_text("".join(json.dumps(d) + "\n" for d in lines), encoding="utf-8")
    return path


def run_check(tmp_path, fr, lines, capsys):
    path = write_run(tmp_path, lines)
    code = cli.main(["check-run", "--file", str(path), "--freeze-id", fr.freeze_id])
    return code, capsys.readouterr().out


def test_valid_sample_exits_zero(frozen, tmp_path, capsys):
    _, fr = frozen
    code, out = run_check(tmp_path, fr, [good(fr)], capsys)
    assert code == 0, out
    assert "ok, 1 line(s)" in out


def test_missing_freeze_sha_names_the_field(frozen, tmp_path, capsys):
    _, fr = frozen
    d = good(fr)
    del d["freeze_sha"]
    code, out = run_check(tmp_path, fr, [d], capsys)
    assert code == 1
    assert "line 1: freeze_sha: Field required" in out


def test_chip_provider_mismatch_names_provider(frozen, tmp_path, capsys):
    _, fr = frozen
    d = good(
        fr,
        provider="pc4090",
        order_witness="self",
        provider_job={"provider": "pc4090", "job_id": "j", "api": "none"},
    )
    code, out = run_check(tmp_path, fr, [good(fr), d], capsys)
    assert code == 1
    assert "line 2: provider: " in out
    assert "line 1:" not in out


def test_unknown_workload_names_the_field(frozen, tmp_path, capsys):
    _, fr = frozen
    code, out = run_check(tmp_path, fr, [good(fr), good(fr, workload_id="x")], capsys)
    assert code == 1
    assert f"line 2: workload_id: 'x' not in freeze {fr.freeze_id}" in out


def test_wrong_freeze_sha_names_both_values(frozen, tmp_path, capsys):
    _, fr = frozen
    code, out = run_check(tmp_path, fr, [good(fr, freeze_sha="f" * 40)], capsys)
    assert code == 1
    assert f"line 1: freeze_sha: {'f' * 40!r} != {fr.commit!r}" in out


def test_wrong_freeze_id_and_chip_fail(frozen, tmp_path, capsys):
    _, fr = frozen
    d = good(fr, freeze_id="v0.h100_sxm.20200101T000000", chip="h200")
    code, out = run_check(tmp_path, fr, [d], capsys)
    assert code == 1
    assert "line 1: freeze_id: " in out
    assert "line 1: chip: 'h200' != freeze chip 'h100_sxm'" in out


def test_duplicate_line_fails(frozen, tmp_path, capsys):
    _, fr = frozen
    code, out = run_check(tmp_path, fr, [good(fr), good(fr)], capsys)
    assert code == 1
    assert "line 2: duplicate: " in out and "repeats line 1" in out


def test_unknown_freeze_and_broken_json_fail(frozen, tmp_path, capsys):
    _, fr = frozen
    path = tmp_path / "run.jsonl"
    path.write_text("{not json\n", encoding="utf-8")
    other = fr.freeze_id.replace("2026", "2099")
    code = cli.main(["check-run", "--file", str(path), "--freeze-id", other])
    out = capsys.readouterr().out
    assert code == 1
    assert f"freeze: manifest {other} not found" in out
    assert "line 1: json: " in out


def test_check_run_writes_nothing(frozen, tmp_path, capsys):
    w, fr = frozen
    path = write_run(tmp_path, [good(fr), good(fr, workload_id="x")])
    before = tree_digest(w.repo, w.remote)
    for _ in range(2):
        cli.main(["check-run", "--file", str(path), "--freeze-id", fr.freeze_id])
    capsys.readouterr()
    assert tree_digest(w.repo, w.remote) == before


def test_schema_export_is_deterministic_and_writes_both_files(tmp_path, capsys):
    assert cli.main(["schema-export"]) == 0
    first = capsys.readouterr().out
    assert cli.main(["schema-export"]) == 0
    assert capsys.readouterr().out == first
    docs = json.loads(first)
    assert set(docs) == {"measurement.schema.json", "workload.schema.json"}
    assert docs["measurement.schema.json"]["$id"] == "chipcast.measurement/v1"
    out = tmp_path / "schemas"
    assert cli.main(["schema-export", "--out", str(out)]) == 0
    for name, doc in docs.items():
        assert json.loads((out / name).read_text()) == doc
    assert (out / "measurement.schema.json").read_text() == (
        json.dumps(docs["measurement.schema.json"], sort_keys=True, indent=2) + "\n"
    )


def test_exported_schema_matches_a_valid_sample_by_round_trip():
    docs = schema_documents()
    schema = docs["measurement.schema.json"]
    sample = measurement_dict()
    assert set(schema["required"]) <= set(sample)
    assert set(sample) <= set(schema["properties"])
    assert schema["additionalProperties"] is False
    assert (
        Measurement.model_validate(sample).dump()["schema"] == "chipcast.measurement/v1"
    )
