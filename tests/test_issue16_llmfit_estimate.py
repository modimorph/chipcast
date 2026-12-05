"""Issue #16: the wrapped-tool predictor `llmfit_estimate` and suite oref_h2 (frozen llmfit 1.1.20 JSON)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from chipcast.cards import load_card
from chipcast.llmfit_suite import H2_MANIFEST_SHA256, h2_manifest, h2_workloads
from chipcast.loop import LLM_PREDICTORS, PREDICTORS, WRAPPED_PREDICTORS, predict
from chipcast.predictors.base import Context
from chipcast.predictors.llmfit_estimate import NO_CLAIM, LlmfitEstimate
from chipcast.schema import ALLOWED_PREDICTORS
from chipcast.workloads import render_v1

ROOT = Path(__file__).resolve().parents[1]
CARD = load_card(ROOT / "cards" / "rtx4090.yaml")
FIX = "tests/fixtures/llmfit16"
BASE = {w.workload_id: w for w in h2_workloads()}["oref_h2.h2-03.qwen3-1.7b.tok_s"]


def sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def frozen(mode: str, key: str) -> dict:
    ps = h2_manifest()["predictions"]
    ps = [p for p in ps if p["predictor"]["mode"] == mode and p["metric"] == "tg128"]
    return {p["row_id"].lower(): p[key] for p in ps if "1.1.20" in str(p["predictor"])}


def fixture_row(info: str, metric: str = "tok_s", **extra):
    params = {**BASE.params, "metric": metric}
    for k, rel in (("plan", f"{FIX}/plan.json"), ("info", f"{FIX}/info_{info}.json")):
        params |= {f"llmfit_{k}": rel, f"llmfit_{k}_sha256": sha(rel)}
    w = BASE.model_copy(update={"params": params | extra})
    return LlmfitEstimate(ROOT).predict(Context(w, CARD, CARD, None))


def test_estimated_fixture_point_band_and_label():
    est, abst = fixture_row("estimated")
    assert abst is None and est.point == 545.7391459492642
    assert (est.low, est.high, est.interval_basis) == pytest.approx(
        (545.7391459492642 * 0.75, 545.7391459492642 * 1.25, "assumed")
    )
    assert est.notes == ("llmfit 1.1.20 label estimated, plan run_paths[gpu]",)
    est, abst = fixture_row("estimated", "pp_tok_s")
    assert est is None and abst.failed_checks == ["inputs"]
    assert abst.reasons == [NO_CLAIM["pp_tok_s"]]


def test_calibrated_and_measured_fixtures_abstain():
    est, abst = fixture_row("calibrated")
    assert est is None and abst.failed_checks == ["mode"]
    assert "factor 0.4, 218.29565837970569 tok/s" in abst.reasons[0]
    est, abst = fixture_row("measured_community")
    assert est is None and abst.failed_checks == ["label"]
    assert abst.reasons == [
        "measured, not a prediction (llmfit label measured_community)"
    ]


def test_hash_name_and_path_guards():
    _, abst = fixture_row("estimated", llmfit_info_sha256="0" * 64)
    assert "sha256" in abst.reasons[0] and abst.failed_checks == ["inputs"]
    _, abst = fixture_row("estimated", llmfit_name="Qwen/Qwen3-8B")
    assert "the row names 'Qwen/Qwen3-8B'" in abst.reasons[0]
    _, abst = fixture_row("estimated", llmfit_plan="../outside.json")
    assert "is missing" in abst.reasons[0]
    _, abst = fixture_row("estimated", llmfit_version="1.1.22")
    assert abst.reasons[0].startswith("no frozen llmfit 1.1.20 output")


def test_suite_file_and_hashes_match_the_referee_manifest():
    ws = h2_workloads()
    assert (ROOT / "suites/oref_h2.yaml").read_text() == render_v1("oref_h2", ws)
    assert sha("research/llmfit/h2/manifest.json") == H2_MANIFEST_SHA256
    plans, infos = (
        frozen("as_shipped", "raw_sha256"),
        frozen("as_shipped_info", "raw_sha256"),
    )
    assert len(ws) == 70 and len({w.params["family"] for w in ws}) >= 6
    for w in ws:
        row = w.workload_id.split(".")[1]
        assert w.params["llmfit_plan_sha256"] == plans[row]
        assert w.params["llmfit_info_sha256"] == infos[row]
        assert sha(str(w.params["llmfit_plan"])) == w.params["llmfit_plan_sha256"]


def test_predict_reproduces_the_frozen_h2_values():
    assert WRAPPED_PREDICTORS == {"llmfit_estimate": LlmfitEstimate}
    assert "llmfit_estimate" not in {**PREDICTORS, **LLM_PREDICTORS}
    assert ("llmfit_estimate", "baseline") in ALLOWED_PREDICTORS
    preds, abst = predict(ROOT, "rtx4090", "oref_h2", ("llmfit_estimate",), version="t")
    want = frozen("as_shipped", "value_tok_s")
    assert len(preds) == 35 and len(abst) == 35
    assert {p.metric.name for p in preds} == {"tok_s"}
    assert all(a.workload_id.endswith(".pp_tok_s") for a in abst)
    for p in preds:
        assert p.point == pytest.approx(want[p.workload_id.split(".")[1]], rel=1e-6)
    _, a = predict(ROOT, "rtx4090", "llm1", ("llmfit_estimate",), version="t")
    assert len(a) == 24 and a[0].reasons[0].startswith("no frozen llmfit")
