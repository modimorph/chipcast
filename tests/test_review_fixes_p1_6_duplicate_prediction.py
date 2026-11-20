"""Review 20 Nov 2026, P1-6: one prediction must not enter a freeze twice or count twice in n."""

from __future__ import annotations

import json
from pathlib import Path

import check_ledger
import pytest
from conftest import make_pred, prediction_dict
from ledger_support import T0, World
from test_score import rec

from chipcast.freeze import FreezeError
from chipcast.schema import GENESIS_SHA256, Manifest, Prediction
from chipcast.score import DUPLICATE_REASON, split_eligible

FIX = Path(__file__).parent / "fixtures" / "s13"
SKIP = {"skip_id_check": True}
X = "gemm_bf16.4096x4096x4096"


def alias_of(p: Prediction) -> Prediction:
    """The review's `r_alias.py`: the same body with the optional `schema` field left out. Its
    hash (`exclude_unset`) differs, so it gets another pred_id."""
    d = {k: v for k, v in p.dump().items() if k not in ("schema", "pred_id")}
    d["pred_id"] = GENESIS_SHA256
    q = Prediction.model_validate(d, context=SKIP)
    return q.model_copy(update={"pred_id": q.compute_id()})


def test_the_alias_has_another_id_but_the_same_meaning():
    p = make_pred()
    q = alias_of(p)
    assert q.pred_id != p.pred_id
    assert q.pred_id == q.compute_id() and p.pred_id == p.compute_id()  # both verify
    assert q.semantic_id() == p.semantic_id()


def test_freeze_refuses_the_same_body_under_two_ids():
    w = World()
    p = make_pred()
    with pytest.raises(FreezeError, match="same body under two pred_ids"):
        w.freeze(T0, [p, alias_of(p)])
    assert not w.led.path("ledger", "manifests").exists() or not list(
        w.led.path("ledger", "manifests").glob("*.json")
    )


def test_freeze_refuses_two_predictions_for_one_predictor_workload_and_chip():
    w = World()
    low = make_pred(point=1.0, low=0.9, high=1.1)
    high = make_pred(point=2.0, low=1.9, high=2.1)  # a hedge: another point, same slot
    assert low.semantic_id() != high.semantic_id()
    with pytest.raises(
        FreezeError, match="one prediction per .predictor, workload, chip"
    ):
        w.freeze(T0, [low, high])


def test_other_predictors_and_other_workloads_still_freeze_together():
    w = World()
    preds = [
        make_pred(),
        make_pred(workload_id="gemm_bf16.8192x8192x8192"),
        make_pred(
            predictor={"name": "wave_scaling", "version": "1", "tier": "candidate"}
        ),
    ]
    fr = w.freeze(T0, preds)
    assert fr.freeze_id.startswith("v0.h100_sxm.")


def test_the_55_real_prediction_ids_still_verify_and_are_distinct():
    docs = json.loads((FIX / "predictions.json").read_text())
    assert len(docs) == 55
    preds = [Prediction.model_validate(d) for d in docs]  # checks pred_id on load
    assert all(p.pred_id == p.compute_id() for p in preds)
    assert len({p.semantic_id() for p in preds}) == 55
    assert len({(p.predictor.name, p.workload_id, p.chip) for p in preds}) == 55


@pytest.mark.skipif(
    not Path(".ledger/ledger").is_dir(), reason="no local ledger checkout"
)
def test_every_stored_prediction_of_the_real_ledger_verifies():
    n = 0
    for f in Path(".ledger/ledger/predictions").rglob("*.json"):
        for d in json.loads(f.read_text()):
            p = Prediction.model_validate(d)
            assert p.pred_id == p.compute_id()
            n += 1
    assert n >= 55


# ------------------------------------------------------------ scoring dedupes defensively


def test_scoring_counts_one_prediction_per_freeze_predictor_workload_chip():
    a = rec(0, freeze_id="f1", workload_id="w0", t_end_tsa="2026-11-20T10:00:00Z")
    b = rec(1, freeze_id="f1", workload_id="w0", t_end_tsa="2026-11-20T10:00:00Z")
    keep, dropped = split_eligible([a, b])
    assert keep == [a] and dropped == {DUPLICATE_REASON: 1}


def test_another_freeze_chip_or_predictor_is_not_a_duplicate():
    base = {"freeze_id": "f1", "workload_id": "w0"}
    rows = [
        rec(0, **base),
        rec(1, **{**base, "freeze_id": "f2"}),
        rec(2, **{**base, "chip": "h200"}),
        rec(3, **{**base, "predictor": "wave_scaling"}),
    ]
    keep, dropped = split_eligible(rows)
    assert len(keep) == 4 and dropped == {}


def test_rows_without_a_freeze_id_are_not_merged_by_the_key():
    keep, _ = split_eligible([rec(0, workload_id="w"), rec(1, workload_id="w")])
    assert len(keep) == 2


# ------------------------------------------------------------ the ledger gate finds one that got in


def _manifest_for(tmp_path: Path, preds: list[Prediction]) -> Manifest:
    from chipcast.schema import canonical_bytes, sha256_hex

    rel = "ledger/predictions/2026-11/x.json"
    f = tmp_path / rel
    f.parent.mkdir(parents=True)
    data = canonical_bytes([p.dump() for p in preds]) + b"\n"
    f.write_bytes(data)
    return Manifest.model_validate(
        {
            "freeze_id": "v0.h100_sxm.20261120T110000",
            "files": [{"path": rel, "sha256": sha256_hex(data)}],
            "pred_ids": sorted(p.pred_id for p in preds),
            "calibration_points": [],
            "prev_manifest_sha256": GENESIS_SHA256,
            "git_parent": "0" * 40,
        }
    )


def test_check_ledger_flags_an_alias_pair_and_a_hedge_in_a_stored_manifest(tmp_path):
    p = make_pred()
    m = _manifest_for(tmp_path, [p, alias_of(p)])
    got = check_ledger.duplicate_prediction_problems(tmp_path, m, "x.json")
    assert any("same body under two pred_ids" in g for g in got), got
    tmp2 = tmp_path / "two"
    tmp2.mkdir()
    m2 = _manifest_for(
        tmp2, [make_pred(), make_pred(**prediction_dict(point=3.0, low=2.9, high=3.1))]
    )
    got2 = check_ledger.duplicate_prediction_problems(tmp2, m2, "x.json")
    assert any("two predictions for" in g for g in got2), got2
    tmp3 = tmp_path / "three"
    tmp3.mkdir()
    m3 = _manifest_for(
        tmp3, [make_pred(), make_pred(workload_id="gemm_bf16.8192x8192x8192")]
    )
    assert check_ledger.duplicate_prediction_problems(tmp3, m3, "x.json") == []
