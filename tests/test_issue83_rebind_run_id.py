"""Issue #83: `rebind` gives every referee line the one store run id, since settle refuses a line whose run_id is not the run file's; it refuses a repeated workload and a freeze of another suite."""

import json

import pytest

from chipcast.oref_suite import SUITES, main, rebind
from chipcast.predictors.llmfit_estimate import ROOT
from chipcast.predictors.oref_frozen import manifest
from chipcast.settle import _read_measurements

S = SUITES["oref_blind"]
REF = manifest(ROOT / S.manifest, S.sha256)["freeze_id"]
FID = "oref_blind.rtx4090.20261205T142138"


def line(row: str, job: str) -> dict:
    return {"workload_id": f"oref.{row}.tg128", "freeze_id": REF, "freeze_sha": S.sha256,
            "run_id": job, "value": 100.0,
            "provider_job": {"provider": "pc4090", "job_id": job, "api": "oref-queue"}}  # fmt: skip


def test_every_line_gets_the_store_run_id_and_keeps_its_job_id():
    lines = [
        line("BG-01", "oref.w3bg.v1.BG-01.t"),
        line("BG-02", "oref.w3bg.v1.BG-02.t"),
    ]
    out = rebind("oref_blind", lines, FID, "e972dd2", "w3bg-cc1")
    assert {d["run_id"] for d in out} == {"w3bg-cc1"}
    assert [d["provider_job"]["job_id"] for d in out] == [
        "oref.w3bg.v1.BG-01.t",
        "oref.w3bg.v1.BG-02.t",
    ]


def test_the_cli_needs_a_run_id_and_settle_reads_it_on_every_line(tmp_path, capsys):
    src, dst = tmp_path / "cc.jsonl", tmp_path / "bound.jsonl"
    lines = [line("BG-01", "j1"), line("BG-02", "j2")]
    src.write_text("".join(json.dumps(d) + "\n" for d in lines), "utf-8")
    base = ["rebind", "oref_blind", str(src), str(dst), "--freeze-id", FID]
    with pytest.raises(SystemExit):
        main([*base, "--freeze-sha", "e972dd2"])
    capsys.readouterr()
    assert main([*base, "--freeze-sha", "e972dd2", "--run-id", "w3bg-cc1"]) == 0
    assert {m.run_id for m in _read_measurements(dst)} == {"w3bg-cc1"}


def test_a_repeated_workload_is_refused():
    with pytest.raises(ValueError, match="has two lines"):
        rebind("oref_blind", [line("BG-01", "a"), line("BG-01", "b")], FID, "s", "r")


def test_a_freeze_of_another_suite_is_refused():
    with pytest.raises(ValueError, match="is not a freeze of suite oref_blind"):
        rebind("oref_blind", [line("BG-01", "a")], "h2d1.rtx4090.20261205T143307", "s")
