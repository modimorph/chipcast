"""Issue #83: the offload referee's frozen predictions as chipcast predictors (`oref_offload`, `oref_llmfit`), the suite generator that maps referee rows to offload kinds, and `rebind`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chipcast.cards import load_card
from chipcast.freeze_order import guarded, truth
from chipcast.loop import OREF_PREDICTORS
from chipcast.oref_suite import SUITES, oref_workloads, rebind
from chipcast.predictors.base import Context
from chipcast.predictors.oref_frozen import OrefLlmfit, OrefOffload
from chipcast.schema import ALLOWED_PREDICTORS
from chipcast.workloads import offload_bytes

ROOT = Path(__file__).resolve().parents[1]
H2 = ROOT / "research/oref/h2-offload-budget-v1"
CARD = load_card(ROOT / "cards" / "rtx4090.yaml")
ROWS = {w.workload_id: w for w in oref_workloads("oref_ob1")}


def referee(name: str) -> dict:
    return {json.loads(x)["row_id"]: json.loads(x) for x in (H2 / name).open()}


def test_registry_and_ids():
    assert set(OREF_PREDICTORS) == {"oref_offload", "oref_llmfit"}
    assert {
        ("oref_offload", "candidate"),
        ("oref_llmfit", "baseline"),
    } <= ALLOWED_PREDICTORS
    assert len(ROWS) == 70 and all(i.startswith("oref.H2-") for i in ROWS)
    kinds = {w.params["regime"]: w.kind for w in ROWS.values()}
    assert kinds == {"dense": "llm_decode", "static_offload": "moe_offload_decode",
                     "moe_cache": "moe_offload_decode"}  # fmt: skip
    assert all(i in truth()[0] and guarded(ROWS[i].dump()) for i in ROWS)


def test_tier_bytes_equal_the_referee_features_on_every_offload_row():
    feats, n = referee("features.jsonl"), 0
    for w in ROWS.values():
        if w.kind != "moe_offload_decode" or w.params["oref_metric"] != "tg128":
            continue
        b, f = offload_bytes(w), feats[w.params["oref_row"]]["breakdown"]
        assert b.ram_cpu == pytest.approx(f["bytes_ram"], rel=1e-9, abs=1)
        assert b.link == pytest.approx(f["bytes_cache_upload"], rel=1e-9, abs=1)
        n += 1
    assert n == 15


@pytest.mark.parametrize(
    ("wid", "r", "cpu"),
    [("oref.H2-21.tg128", 30 / 40, 1.0), ("oref.H2-28.tg128", 0.0, 1.0),
     ("oref.H2-34.tg128", 2048 * 2**20 / (24 * 424120320), 0.0)],
)  # fmt: skip
def test_resident_share_by_hand(wid, r, cpu):
    p = ROWS[wid].params
    assert p["resident_share"] == pytest.approx(r, rel=1e-12)
    assert p["cpu_share"] == cpu


def test_oref_offload_reproduces_every_frozen_value():
    m = json.loads((H2 / "manifest.json").read_bytes())
    want = {
        f"oref.{p['row_id']}.{p['metric']}": p["value_tok_s"] for p in m["predictions"]
    }
    for wid, w in ROWS.items():
        est, abst = OrefOffload().predict(Context(w, CARD, CARD, None))
        assert abst is None and est.point == want[wid]
        assert "offload_budget@0.1.0:roofline" in est.notes[0]


def test_oref_llmfit_abstains_without_an_arm_and_a_bad_sha_abstains():
    w = ROWS["oref.H2-21.tg128"]
    _, abst = OrefLlmfit().predict(Context(w, CARD, CARD, None))
    assert "oref_llmfit_arm" in abst.reasons[0]
    bad = w.model_copy(
        update={"params": {**w.params, "oref_manifest_sha256": "0" * 64}}
    )
    _, abst = OrefOffload().predict(Context(bad, CARD, CARD, None))
    assert "sha256" in abst.reasons[0]


def test_rebind_moves_referee_lines_to_the_chipcast_freeze():
    sha = SUITES["oref_ob1"].sha256
    line = {"workload_id": "oref.H2-21.tg128", "freeze_id": "oref.h2.offload_budget.v1",
            "freeze_sha": sha, "run_id": "j1",
            "provider_job": {"provider": "pc4090", "job_id": "j1", "api": "oref-queue"}}  # fmt: skip
    (out,) = rebind("oref_ob1", [line], "oref_ob1.rtx4090.20261205T150000", "abc1234")
    assert (out["freeze_id"], out["freeze_sha"]) == (
        "oref_ob1.rtx4090.20261205T150000",
        "abc1234",
    )
    assert (
        out["provider_job"]["api"] == f"oref-queue oref.h2.offload_budget.v1@{sha[:12]}"
    )
    with pytest.raises(ValueError, match="not a line of referee freeze"):
        rebind("oref_ob1", [{**line, "freeze_sha": "x"}], "f", "s")
    with pytest.raises(ValueError, match="is not in suite"):
        rebind("oref_ob1", [{**line, "workload_id": "oref.H2-99.tg128"}], "f", "s")
