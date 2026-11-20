"""Issue #17, lines 7-8: rough_prior by (name, tier) list; stable ids when the schema grows.

The fixtures in `tests/fixtures/s13/` are the real S13 files from the `ledger` branch
(manifest, spec_roofline prediction file, first settlement row), copied byte for byte.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import make_pred, prediction_dict
from ledger_support import T0, World, no_socket, sh  # noqa: F401
from pydantic import ValidationError

from chipcast.freeze import FreezeError, freeze
from chipcast.ledger import verify_chain
from chipcast.report import render_report
from chipcast.schema import (
    ALLOWED_PREDICTORS,
    Manifest,
    Prediction,
    PredictorRef,
    Settlement,
    make_prediction,
    sha256_hex,
)
from chipcast.score import Rec, headline_cells, score

FIX = Path(__file__).parent / "fixtures" / "s13"
SKIP = {"skip_id_check": True}


# ------------------------------------------------------------ line 7: E12


@pytest.mark.parametrize(
    ("name", "tier"),
    [
        ("eff_transfer_v2", "default"),
        ("eff-transfer", "default"),
        (
            "eff_transfer_v2",
            "rough_prior",
        ),  # a second rough prior needs a list entry first
        ("eff_transfer", "candidate"),
        ("spec_roofline", "rough_prior"),
    ],
)
def test_unknown_name_tier_pair_is_refused_by_prediction(name, tier):
    with pytest.raises(ValidationError, match="not an allowed pair"):
        PredictorRef(name=name, version="x", tier=tier)
    with pytest.raises(ValidationError):
        make_prediction(
            prediction_dict(predictor={"name": name, "version": "x", "tier": tier})
        )


def test_allowed_list_has_exactly_one_rough_prior():
    assert [p for p in ALLOWED_PREDICTORS if p[1] == "rough_prior"] == [
        ("eff_transfer", "rough_prior")
    ]


def test_freeze_refuses_a_pair_that_got_around_the_schema():
    w = World()
    p = make_pred()
    forged = p.model_copy(
        update={
            "predictor": PredictorRef.model_construct(
                name="eff_transfer_v2", version="x", tier="default"
            )
        }
    )
    with pytest.raises(FreezeError, match="not an allowed"):
        freeze(w.led, w.net, [forged], "v0", "h100_sxm", [])


def rec(i: int, **over) -> Rec:
    d = {
        "pred_id": f"{i:064x}",
        "chip": "h100_sxm",
        "chip_tier": "T1",
        "klass": "transferable",
        "instr_match": "same",
        "slice": "in",
        "kind": "gemm",
        "predictor": "spec_roofline",
        "predictor_tier": "baseline",
        "transfer_mode": "zero_shot",
        "held_out": True,
        "family": f"fam{i % 6}",
        "workload_id": f"w{i}",
        "point": 1.0,
        "measured": 1.1,
        "signed_pct_error": -9.0,
        "abs_pct_error": 9.0,
        "in_interval": True,
        "order_witness": "provider",
        "order_proven": True,
    }
    d.update(over)
    return Rec(**d)


def test_second_rough_prior_never_reaches_headline_cells():
    recs = [rec(i) for i in range(40)] + [
        rec(100 + i, predictor="second_prior", predictor_tier="rough_prior")
        for i in range(40)
    ]
    cells, _ = score(recs)
    names = {c.key[5] for c in cells if c.sufficient}
    assert names == {"spec_roofline", "second_prior"}  # both are scored
    heads = headline_cells(cells)
    assert heads and {c.key[5] for c in heads} == {"spec_roofline"}
    md, _js = render_report(cells, {}, title="t")
    tier_part = md.split("## Rough prior")[0]
    assert "second_prior" not in tier_part
    assert "second_prior" in md.split("## Rough prior")[1]


def test_rough_prior_cell_keeps_its_tier():
    cells, _ = score([rec(i, predictor_tier="rough_prior") for i in range(40)])
    assert {c.predictor_tier for c in cells} == {"rough_prior"}
    assert all(c.as_dict()["predictor_tier"] == "rough_prior" for c in cells)


# ------------------------------------------------------------ line 8: stable ids


def real_predictions() -> list[dict]:
    return json.loads((FIX / "predictions.json").read_text())


def test_real_s13_predictions_still_verify():
    d = real_predictions()
    assert len(d) > 50
    for x in d:
        p = Prediction.model_validate(x, context=SKIP)
        assert p.compute_id() == x["pred_id"]
        Prediction.model_validate(x)  # the strict path (id check on) accepts it too


def test_real_s13_ids_survive_a_new_optional_prediction_field():
    class FuturePrediction(Prediction):
        brand_new_optional: str | None = None

    for x in real_predictions():
        p = FuturePrediction.model_validate(x, context=SKIP)
        assert p.compute_id() == x["pred_id"], (
            "an added optional field changed an old id"
        )
        FuturePrediction.model_validate(x)


def test_real_s13_manifest_and_files_survive_a_new_optional_manifest_field():
    class FutureManifest(Manifest):
        brand_new_optional: str | None = None

    raw = (FIX / "manifest.json").read_text()
    m = FutureManifest.model_validate_json(raw)
    f = m.files[0]
    assert sha256_hex((FIX / "predictions.json").read_bytes()) == f.sha256
    assert len(m.pred_ids) == len(real_predictions())
    assert m.freeze_id == "v0.rtx4090.20261117T214513"


def test_real_s13_settlement_row_survives_a_new_optional_field(tmp_path):
    class FutureSettlement(Settlement):
        brand_new_optional: str | None = None

    text = (FIX / "settled_first.jsonl").read_text()
    row = FutureSettlement.model_validate_json(text)
    assert row.order_proven is None  # an old row: the field is simply absent
    f = tmp_path / "ledger" / "settled.jsonl"
    f.parent.mkdir()
    f.write_text(text)
    assert verify_chain(f) == 1  # the chain is over the stored bytes, not a re-dump


def test_new_record_hashes_every_field_it_writes():
    """The id of a made record equals the id of its on-disk form read back."""
    d = prediction_dict()
    d.pop("precondition_reasons", None)  # a defaulted field left out of the input
    d.pop("slice")
    d["slice"] = "out"
    d["precondition_reasons"] = ["instr_class differs: wgmma vs mma_sync"]
    p = make_prediction(d)
    again = Prediction.model_validate(json.loads(json.dumps(p.dump())))
    assert again.pred_id == p.pred_id == again.compute_id()
    assert "expected_instr_class" in p.dump()["inputs"]
    assert (
        "expected_instr_class"
        in p.model_dump(by_alias=True, mode="json", exclude_unset=True)["inputs"]
    )
