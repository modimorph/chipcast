"""Issue #60: re-score a report from its pinned commits; a changed input must move the table."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import shutil
from pathlib import Path

import pytest
from ledger_support import T0, World, no_socket, sh  # noqa: F401

import chipcast
from chipcast.report import ledger_inputs_sha256, write_report
from chipcast.settle import settle_run
from chipcast.workloads import v0_workloads

pytestmark = pytest.mark.usefixtures("no_socket")

_spec = importlib.util.spec_from_file_location(
    "rescore", Path(__file__).resolve().parent.parent / "scripts" / "rescore.py"
)
rescore = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rescore)

N = 40
STEP = 0.02  # one flipped record moves the median by 1 pp


def build_world() -> World:
    w = World()
    shutil.copytree(
        Path(chipcast.__file__).parent,
        w.repo / "src" / "chipcast",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    sh(w.repo, "git", "add", "-A")
    sh(w.repo, "git", "commit", "-q", "-m", "main: code")
    sh(w.repo, "git", "push", "-q", "origin", "main")
    wids = [x.workload_id for x in v0_workloads() if x.kind == "gemm"][:N]
    assert len(wids) == N
    fr = w.freeze(T0, preds=w.preds(workloads=wids))
    values = {wid: 1.0 / (1.1 + i * STEP) for i, wid in enumerate(wids)}
    w.measure(
        fr,
        provider_start=T0 + dt.timedelta(seconds=120),
        end=T0 + dt.timedelta(seconds=600),
        values=values,
    )
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    w.led.commit_and_push("settle: fixture")
    write_report(w.led, "t", "fixture report")
    w.led.commit_and_push("report: t")
    return w


@pytest.fixture(scope="module")
def world() -> World:
    return build_world()


def headline_mdape(js: dict) -> float:
    return js["cells"][0]["metrics"]["mdape_pct"]


def test_a_clean_rescore_of_a_pinned_report_is_equal(world):
    code, lines = rescore.rescore(world.repo, "t", "ledger", None)
    assert code == 0, lines
    assert "scorer_sha256: equal" in lines and "ledger_inputs_sha256: equal" in lines


def test_the_report_pins_the_three_hashes(world):
    js = json.loads(world.led.path("reports", "t.json").read_text())
    assert js["chipcast_commit"] == sh(world.repo, "git", "rev-parse", "main")
    assert js["scorer_sha256"] == rescore.sha256_hex(
        (Path(chipcast.__file__).parent / "score.py").read_bytes()
    )
    assert js["ledger_inputs_sha256"] == ledger_inputs_sha256(world.led.root)
    assert js["ledger_inputs_sha256"] in world.led.path("reports", "t.md").read_text()


def test_a_flipped_latency_moves_the_table_and_is_detected(world, tmp_path):
    ledger = tmp_path / "ledger"
    shutil.copytree(world.led.root, ledger, ignore=shutil.ignore_patterns(".git"))
    code = tmp_path / "code"
    shutil.copytree(world.repo / "src", code / "src")
    stored = json.loads(world.led.path("reports", "t.json").read_text())
    same = rescore.run_scorer(code, ledger, "fixture report", [])
    assert rescore.diff(stored, same) == []
    # mutation: the best-predicted record becomes the worst one. The score reads the settled
    # error, so that is the number to flip (the settled chain would also catch it, see settle).
    f = ledger / "ledger" / "settled.jsonl"
    rows = [json.loads(x) for x in f.read_text().splitlines()]
    worst = max(r["abs_pct_error"] for r in rows)
    best = min(rows, key=lambda r: r["abs_pct_error"])
    best["abs_pct_error"] = best["signed_pct_error"] = worst * 2
    f.write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n")
    moved = rescore.run_scorer(code, ledger, "fixture report", [])
    assert abs(headline_mdape(moved) - headline_mdape(stored)) > 0.5
    assert any("mdape_pct" in d for d in rescore.diff(stored, moved))
    assert ledger_inputs_sha256(ledger) != stored["ledger_inputs_sha256"]


def tamper(world, edit):
    p = world.led.path("reports", "t.json")
    js = json.loads(p.read_text())
    edit(js)
    p.write_text(json.dumps(js, indent=2, sort_keys=True) + "\n")
    world.led.commit_and_push("report: t tampered")
    try:
        return rescore.rescore(world.repo, "t", "ledger", None)
    finally:
        sh(world.led.root, "git", "revert", "--no-edit", "HEAD")


def test_a_tampered_stored_number_fails_with_a_field_diff(world):
    code, lines = tamper(
        world, lambda j: j["cells"][0]["metrics"].update(mdape_pct=1.0)
    )
    assert code == 1 and any("cells[0].metrics.mdape_pct" in x for x in lines)


def test_a_changed_scorer_hash_pin_is_reported(world):
    code, lines = tamper(world, lambda j: j.update(scorer_sha256="0" * 64))
    assert code == 1 and any(x.startswith("scorer_sha256:") for x in lines)


def test_an_override_of_a_pinned_commit_is_not_equal_and_a_missing_pin_fails(world):
    other = sh(world.repo, "git", "commit-tree", "-m", "x", "main^{tree}", "-p", "main")
    code, lines = rescore.rescore(world.repo, "t", "ledger", other)
    assert code == 3 and lines[-1].startswith("OVERRIDDEN")
    code, lines = tamper(world, lambda j: j.pop("scorer_sha256"))
    assert code == 1 and any("missing in a pinned report" in x for x in lines)


def test_a_dotted_key_cannot_hide_a_nested_one():
    new = {"a": {"b": 3}, "a.b": 1}
    assert rescore.diff({"a": {"b": 2}, "a.b": 1}, new) == ["a.b: stored 2 re-score 3"]


def test_every_result_names_the_sections_it_does_not_compare(world):
    _, lines = rescore.rescore(world.repo, "t", "ledger", None)
    assert "not compared: " in lines[-1] and "spend" in lines[-1]


def test_an_unpinned_report_says_unpinned_next_to_equal(world):
    unpin = lambda j: [j.pop(k) for k in rescore.SKIP_FIELDS - {"spend"}]
    code, lines = tamper(world, unpin)
    assert code == 0 and lines[-1].startswith("EQUAL UNPINNED")
