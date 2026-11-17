"""Abstentions made at freeze time are stamped in the manifest; nobody can abstain later.

Each test fails on 56129f5 (manifests had no abstention list; the jsonl took any row).
"""

from __future__ import annotations

import datetime as dt

import pytest
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast.abstentions import AbstentionError
from chipcast.freeze import FreezeError
from chipcast.predictors.base import Abstention
from chipcast.predictors.records import write_abstentions
from chipcast.schema import Manifest
from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")

X = "gemm_bf16.4096x4096x4096"  # predicted
Y = "gemm_bf16.8192x8192x8192"  # eff_transfer abstains at freeze time
Z = "gemm_bf16.2048x2048x2048"  # the abstention an author would add after seeing results


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


def abst(workload: str, checks=("instr_class",), chip="h100_sxm") -> Abstention:
    return Abstention(
        workload_id=workload,
        predictor="eff_transfer",
        chip=chip,
        failed_checks=list(checks),
        reasons=["instr_class differs: wgmma vs mma_sync"],
    )


def test_the_manifest_lists_freeze_time_abstentions():
    w = World()
    fr = w.freeze(T0, w.preds(workloads=(X,)), abstentions=[abst(Y, ("b", "a"))])
    m = Manifest.model_validate_json(fr.manifest.read_text())
    assert [(a.predictor, a.workload_id, a.failed_checks) for a in m.abstentions] == [
        ("eff_transfer", Y, ["a", "b"])
    ]
    # the field is part of the stamped bytes: the token covers it
    assert b'"abstentions":[{' in fr.manifest.read_bytes()


def test_an_older_manifest_without_the_field_still_loads():
    w = World()
    fr = w.freeze(T0)
    raw = fr.manifest.read_text()
    assert Manifest.model_validate_json(raw).abstentions == []
    stripped = raw.replace('"abstentions":[],', "")
    assert "abstentions" not in stripped
    assert Manifest.model_validate_json(stripped).abstentions == []


def test_write_abstentions_accepts_only_listed_rows():
    w = World()
    fr = w.freeze(T0, w.preds(workloads=(X,)), abstentions=[abst(Y)])
    assert write_abstentions(w.led, [abst(Y)], fr.freeze_id) == 1
    path = w.led.path("ledger", "abstentions.jsonl")
    before = path.read_bytes()
    with pytest.raises(AbstentionError, match="not listed"):
        write_abstentions(w.led, [abst(Z)], fr.freeze_id)  # abstaining after the fact
    with pytest.raises(AbstentionError, match="not listed"):
        write_abstentions(w.led, [abst(Y, ("other",))], fr.freeze_id)  # other checks
    assert path.read_bytes() == before
    with pytest.raises(AbstentionError, match="not found"):
        write_abstentions(w.led, [abst(Y)], "v0.h100_sxm.20990101T000000")


def test_settle_fails_when_abstentions_jsonl_holds_an_unlisted_row():
    w = World()
    fr = w.freeze(T0, w.preds(workloads=(X,)), abstentions=[abst(Y)])
    w.led.append(
        "abstentions.jsonl", {**abst(Z).dump(), "freeze_id": fr.freeze_id}
    )  # bypasses write_abstentions
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600), values={X: 1.1})
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    check = next(c for c in res.checks if c.name == "prediction_hashes")
    assert check.ok is False and "not listed in the manifest" in check.detail
    assert not res.ok


def test_settle_passes_with_listed_rows_only():
    w = World()
    fr = w.freeze(T0, w.preds(workloads=(X,)), abstentions=[abst(Y)])
    write_abstentions(w.led, [abst(Y)], fr.freeze_id)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600), values={X: 1.1})
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False)
    assert res.ok


def test_freeze_refuses_inconsistent_abstentions():
    w = World()
    with pytest.raises(FreezeError, match="for chip"):
        w.freeze(T0, w.preds(workloads=(X,)), abstentions=[abst(Y, chip="b200")])
    with pytest.raises(FreezeError, match="duplicate abstention"):
        w.freeze(T0, w.preds(workloads=(X,)), abstentions=[abst(Y), abst(Y)])
    both = abst(X).model_copy(update={"predictor": "spec_roofline"})
    with pytest.raises(FreezeError, match="both predicts and abstains"):
        w.freeze(T0, w.preds(workloads=(X,)), abstentions=[both])
