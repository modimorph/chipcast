"""Review 20 Nov 2026, the trust-affecting P2 findings: P2-1 check_append offline, P2-2 approval
with leading whitespace, P2-3 the ledger branch's own CI, P2-5 suite file hash, P2-6 defaults."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import check_approval
import check_ledger
import pytest
import yaml
from ledger_support import T0, World, sh

from chipcast.freeze import freeze
from chipcast.ledger import LedgerError
from chipcast.schema import (
    CalibratedFrom,
    Manifest,
    Prediction,
    PredictionInputs,
    sha256_hex,
)
from chipcast.score import SuiteFileChanged, load_records
from chipcast.settle import settle_run

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40


# ------------------------------------------------------------ P2-1 check_append offline


def _world_with_a_settled_file() -> World:
    w = World()
    w.led.append("abstentions.jsonl", {"freeze_id": "f", "predictor": "p"})
    w.led.push()
    return w


def test_a_failed_fetch_prints_a_warning_and_still_checks_the_last_known_copy(capsys):
    w = _world_with_a_settled_file()
    sh(w.repo, "git", "remote", "set-url", "origin", "/nonexistent/remote.git")
    w.led._fetched.clear()
    w.led.check_append("abstentions.jsonl")  # the tracking ref exists: no refusal
    err = capsys.readouterr().err
    assert "warning: could not fetch origin/ledger" in err and "may be old" in err


def test_a_missing_tracking_ref_is_refused_when_the_remote_has_a_ledger_branch():
    w = _world_with_a_settled_file()
    sh(w.repo, "git", "update-ref", "-d", "refs/remotes/origin/ledger")
    with pytest.raises(LedgerError, match="no local remote-tracking ref"):
        w.led.check_append("abstentions.jsonl", fetch=False)  # as when the fetch failed


def test_a_missing_tracking_ref_is_fine_when_the_remote_has_no_ledger_branch(tmp_path):
    w = _world_with_a_settled_file()
    sh(w.repo, "git", "update-ref", "-d", "refs/remotes/origin/ledger")
    empty = tmp_path / "empty.git"
    sh(tmp_path, "git", "init", "-q", "--bare", str(empty))
    sh(w.repo, "git", "remote", "set-url", "origin", str(empty))
    w.led.check_append(
        "abstentions.jsonl", fetch=False
    )  # never pushed: nothing to compare


# ------------------------------------------------------------ P2-2 approval


def _c(body: str) -> dict:
    return {"id": 1, "user": {"login": "modimorph"}, "body": body}


@pytest.mark.parametrize(
    "body",
    [
        f"\n/approve {SHA}",
        f" /approve {SHA}",
        f"\t/approve {SHA}",
        f"\r\n/approve {SHA}",
    ],
)
def test_leading_whitespace_does_not_approve(body):
    assert not check_approval.approved([_c(body)], SHA)[0]


@pytest.mark.parametrize(
    "body", [f"/approve {SHA}", f"/approve {SHA}\n", f"/approve {SHA}  \r\n"]
)
def test_the_exact_body_with_trailing_whitespace_still_approves(body):
    assert check_approval.approved([_c(body)], SHA)[0]


def test_approval_runs_of_one_pull_request_are_serialized_without_cancel():
    wf = yaml.safe_load((ROOT / ".github/workflows/approval.yml").read_text())
    c = wf["concurrency"]
    assert "approval-" in c["group"] and "pull_request.number" in c["group"]
    assert "issue.number" in c["group"]
    assert (
        c["cancel-in-progress"] is False
    )  # a skipped plain-comment run must not cancel a check


# ------------------------------------------------------------ P2-3 the ledger branch's own CI


def test_the_ledger_workflow_on_the_branch_must_equal_mains_copy(tmp_path):
    main, led = tmp_path / "main", tmp_path / "led"
    for r in (main, led):
        (r / ".github" / "workflows").mkdir(parents=True)
    (main / ".github/workflows/ledger.yml").write_text("name: ledger\nsteps: check\n")
    (led / ".github/workflows/ledger.yml").write_text("name: ledger\nsteps: check\n")
    assert check_ledger.workflow_problems(led, main) == []
    (led / ".github/workflows/ledger.yml").write_text("name: ledger\nsteps: nothing\n")
    got = check_ledger.workflow_problems(led, main)
    assert got and "differs from main's copy" in got[0]


def test_a_branch_without_a_workflow_copy_is_judged_by_the_scheduled_watch(tmp_path):
    main, led = tmp_path / "main", tmp_path / "led"
    (main / ".github/workflows").mkdir(parents=True)
    (main / ".github/workflows/ledger.yml").write_text("x\n")
    led.mkdir()
    assert check_ledger.workflow_problems(led, main) == []


def test_check_ledger_runs_the_workflow_comparison(tmp_path, monkeypatch):
    w = World()
    wf = w.led.root / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ledger.yml").write_text("name: a no-op\n")
    found = check_ledger.check_ledger(w.led.root, trust=w.tsa.trust())
    assert any("ledger.yml on the ledger branch differs" in p for p in found), found


def test_the_scheduled_watch_on_main_checks_out_ledger_and_runs_check_ledger():
    text = (ROOT / ".github/workflows/ledger-watch.yml").read_text()
    wf = yaml.safe_load(text)
    on = wf.get("on", wf.get(True))
    assert "schedule" in on and "workflow_dispatch" in on and "push" not in on
    steps = wf["jobs"]["ledger-watch"]["steps"]
    refs = [s["with"]["ref"] for s in steps if "with" in s and "ref" in s["with"]]
    assert refs == ["main", "ledger"]
    run = "\n".join(s.get("run", "") for s in steps)
    assert "gates/check_ledger.py --root ledger-checkout" in run
    assert (
        "cmp ledger-checkout/.github/workflows/ledger.yml" in run
    )  # also catches a deleted copy
    assert "secrets." not in text and wf["permissions"] == {"contents": "read"}


# ------------------------------------------------------------ P2-5 suite file hash


def _suite_world():
    """A freeze for a suite other than v0; its file sits in the repo's `suites/`."""
    w = World()
    (w.repo / "suites").mkdir()
    src = (ROOT / "suites" / "v0.yaml").read_text()
    (w.repo / "suites" / "v1.yaml").write_text(src)
    preds = [
        Prediction.model_validate(
            {**p.dump(), "suite": "v1", "pred_id": "0" * 64},
            context={"skip_id_check": True},
        )
        for p in w.preds()
    ]
    preds = [p.model_copy(update={"pred_id": p.compute_id()}) for p in preds]
    return w, preds


def test_freeze_stores_the_suite_file_hash_for_a_non_v0_suite_only():
    w, preds = _suite_world()
    fr = freeze(w.led, w.net, preds, "v1", "h100_sxm", [], now=T0)
    m = Manifest.model_validate_json(fr.manifest.read_text())
    assert m.suite_sha256 == sha256_hex((w.repo / "suites" / "v1.yaml").read_bytes())
    w0 = World()
    fr0 = w0.freeze(T0)
    assert "suite_sha256" not in fr0.manifest.read_text()  # v0 manifests are unchanged


def test_freeze_refuses_a_suite_without_a_file():
    w, preds = _suite_world()
    (w.repo / "suites" / "v1.yaml").unlink()
    with pytest.raises(Exception, match="suite file .* not found"):
        freeze(w.led, w.net, preds, "v1", "h100_sxm", [], now=T0)


def test_a_suite_file_edited_after_the_freeze_is_refused_at_report_time():
    w, preds = _suite_world()
    fr = freeze(w.led, w.net, preds, "v1", "h100_sxm", [], now=T0)
    w.measure(
        fr,
        provider_start=T0 + dt.timedelta(seconds=120),
        end=T0 + dt.timedelta(seconds=600),
    )
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    assert load_records(w.led)  # unchanged file: loads
    f = w.repo / "suites" / "v1.yaml"
    f.write_text(f.read_text() + "\n# edited after the freeze\n")
    with pytest.raises(SuiteFileChanged, match="changed after the freeze"):
        load_records(w.led)


def test_a_manifest_without_the_hash_is_refused_for_a_non_v0_suite():
    from chipcast.score import _suite_families

    w, _preds = _suite_world()
    with pytest.raises(SuiteFileChanged, match="does not record the hash"):
        _suite_families(w.led, "v1", {}, None)
    assert _suite_families(w.led, "v0", {}, None)  # v0 families come from the code


# ------------------------------------------------------------ P2-6 defaults are pinned


def _defaults(model) -> dict:
    out = {}
    for name, f in model.model_fields.items():
        if f.is_required():
            continue
        out[name] = f.default_factory() if f.default_factory else f.default
    return out


def test_the_defaults_that_old_records_rely_on_are_pinned():
    """`compute_id` hashes only the fields a stored record has. A record that omits a field
    relies on its default, so changing a default changes what an old record means while its
    pred_id still verifies. Changing one of these needs a schema version, not an edit."""
    assert _defaults(Prediction) == {
        "schema_": "chipcast.prediction/v1",
        "precondition_reasons": [],
    }
    assert _defaults(PredictionInputs) == {"expected_instr_class": None}
    assert _defaults(Manifest) == {
        "schema_": "chipcast.manifest/v1",
        "calibrated_from": [],
        "abstentions": [],
        "suite_sha256": None,
    }
    assert CalibratedFrom.model_fields.keys() == {"run_id", "workload_id"}
