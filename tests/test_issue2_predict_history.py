"""Issue #2: `predict` and `freeze` can use `wave_scaling` and `eff_transfer`.

The two predictors start from the measurements of a settled 4090 run read from the ledger. The
records name that run and the sha256 of its stored file; every abstention has a reason and is
listed in the stamped manifest and in `ledger/abstentions.jsonl`.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path

import pytest
from ledger_support import T0, World, no_socket, sh  # noqa: F401

from chipcast.loop import (
    SOURCE_CHIP,
    LoopError,
    freeze_chip,
    load_source_run,
    newest_settled_run,
    predict,
)
from chipcast.schema import Manifest, sha256_hex
from chipcast.settle import settle_run

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.usefixtures("no_socket")
THREE = ("spec_roofline", "wave_scaling", "eff_transfer")
MEASURED = {
    "gemm_bf16.4096x4096x4096": 0.70,
    "gemm_bf16.8192x8192x8192": 5.0,
    "copy.1GiB": 2.3,
}


def world_with_a_settled_4090_run(run_id: str = "rtx4090-20261118a") -> World:
    w = World()
    fr = w.freeze(
        T0, w.preds(chip=SOURCE_CHIP, workloads=tuple(MEASURED)), chip=SOURCE_CHIP
    )
    w.measure(
        fr,
        chip=SOURCE_CHIP,
        provider="pc4090",
        provider_start=None,
        end=T0.replace(minute=10),
        run_id=run_id,
        values=MEASURED,
        kernels=[],
    )
    out = settle_run(w.led, fr.freeze_id, run_id, publish=False)
    assert out and all(s.ok for s in out)
    return w


def test_the_newest_settled_run_is_the_default_source():
    w = world_with_a_settled_4090_run()
    assert newest_settled_run(w.led, SOURCE_CHIP) == "rtx4090-20261118a"
    src = load_source_run(w.led, SOURCE_CHIP)
    stored = w.led.path(
        "ledger", "measurements", SOURCE_CHIP, "rtx4090-20261118a.jsonl"
    )
    assert src.sha256 == sha256_hex(stored.read_bytes())
    assert set(src.obs) == set(MEASURED)
    assert src.obs["copy.1GiB"].value_ms == 2.3


def test_three_predictors_predict_for_the_h100_and_every_abstention_has_a_reason():
    w = world_with_a_settled_4090_run()
    preds, abst = predict(
        ROOT, "h100_sxm", "v0", THREE, version="abc123456789", led=w.led
    )
    by = {}
    for p in preds:
        by.setdefault(p.predictor.name, []).append(p)
    assert (
        len(by["spec_roofline"]) == 55
    )  # the card alone: every workload but launch.empty
    # wave_scaling answers exactly for the workloads the source run measured
    assert {p.workload_id for p in by["wave_scaling"]} == set(MEASURED)
    assert (
        "eff_transfer" not in by
    )  # the 4090 issues mma_sync, the H100 wgmma: it abstains
    names = {a.predictor for a in abst}
    assert {"wave_scaling", "eff_transfer"} <= names
    assert abst and all(a.reasons and a.failed_checks for a in abst)
    # one abstention per (predictor, workload): 56 workloads per predictor in the suite
    assert sum(1 for a in abst if a.predictor == "eff_transfer") == 56


def test_records_name_the_source_run_and_the_sha256_of_its_stored_file():
    w = world_with_a_settled_4090_run()
    preds, _ = predict(ROOT, "h100_sxm", "v0", THREE, version="v", led=w.led)
    digest = sha256_hex(
        w.led.path(
            "ledger", "measurements", SOURCE_CHIP, "rtx4090-20261118a.jsonl"
        ).read_bytes()
    )
    for p in preds:
        if p.predictor.name == "wave_scaling":
            assert p.inputs.src_card.startswith("cards/rtx4090.yaml@")
            assert f"run=rtx4090-20261118a sha256={digest}" in p.inputs.src_card
            assert p.transfer_mode == "zero_shot" and p.chip == "h100_sxm"
        if p.predictor.name == "spec_roofline":
            assert "run=" not in p.inputs.src_card  # the card only; no history


def test_a_named_source_run_and_a_missing_one():
    w = world_with_a_settled_4090_run()
    preds, _ = predict(
        ROOT,
        "h100_sxm",
        "v0",
        ("wave_scaling",),
        version="v",
        led=w.led,
        source_run="rtx4090-20261118a",
    )
    assert len(preds) == len(MEASURED)
    with pytest.raises(LoopError, match="no stored run nope"):
        predict(
            ROOT,
            "h100_sxm",
            "v0",
            ("wave_scaling",),
            version="v",
            led=w.led,
            source_run="nope",
        )


def test_no_settled_source_run_is_a_clear_refusal():
    w = World()
    with pytest.raises(LoopError, match="no settled run on rtx4090"):
        predict(ROOT, "h100_sxm", "v0", THREE, version="v", led=w.led)


def test_a_source_file_that_no_longer_matches_its_token_is_refused():
    w = world_with_a_settled_4090_run()
    f = w.led.path("ledger", "measurements", SOURCE_CHIP, "rtx4090-20261118a.jsonl")
    f.write_bytes(f.read_bytes().replace(b'"value":2.3', b'"value":9.9'))
    with pytest.raises(LoopError, match="TSA token does not verify"):
        predict(ROOT, "h100_sxm", "v0", ("wave_scaling",), version="v", led=w.led)


def test_the_4090_itself_still_refuses_the_two_predictors():
    with pytest.raises(LoopError, match="needs a source measurement"):
        predict(ROOT, "rtx4090", "v0", ("eff_transfer",), version="v")
    with pytest.raises(LoopError, match="unknown predictor"):
        predict(ROOT, "h100_sxm", "v0", ("nonsense",), version="v")


def test_freeze_with_three_predictors_lists_every_abstention_in_the_manifest():
    w = world_with_a_settled_4090_run()
    for d in ("cards", "suites"):
        shutil.copytree(ROOT / d, w.repo / d)
    sh(w.repo, "git", "add", "-A")
    sh(w.repo, "git", "commit", "-q", "-m", "main: cards and suites")
    sh(w.repo, "git", "push", "-q", "origin", "main")
    w.tsa.set_time(dt.datetime.now(dt.UTC))
    res, n_pred, n_abst = freeze_chip(
        w.led, w.net, w.repo, "h100_sxm", "v0", THREE, source_run=None
    )
    manifest = Manifest.model_validate_json(
        w.led.path("ledger", "manifests", f"{res.freeze_id}.json").read_text("utf-8")
    )
    assert len(manifest.pred_ids) == n_pred > 55
    assert len(manifest.abstentions) == n_abst
    rows = [
        json.loads(x)
        for x in w.led.path("ledger", "abstentions.jsonl").read_text().splitlines()
    ]
    assert len(rows) == n_abst
    assert all(r["reasons"] and r["freeze_id"] == res.freeze_id for r in rows)
    assert {r["predictor"] for r in rows} == {
        "spec_roofline",
        "wave_scaling",
        "eff_transfer",
    }
