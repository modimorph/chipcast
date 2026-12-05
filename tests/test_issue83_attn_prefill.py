"""Issue #83 prefill arithmetic, schema validation and predictor coverage."""

import shutil
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from chipcast.cards import load_card
from chipcast.cli import main
from chipcast.predictors.base import Context
from chipcast.predictors.eff_transfer import EffTransfer
from chipcast.predictors.roofline_floor import RooflineFloor
from chipcast.predictors.spec_roofline import SpecRoofline
from chipcast.schema import Workload
from chipcast.workloads import analytic

CARD = Path(__file__).resolve().parents[1] / "cards/rtx4090.yaml"
SQUARE = {"B": 1, "H": 56, "S": 74300, "D": 128, "causal": False}


def row(params, dtype="bf16"):
    return {
        "workload_id": "prefill",
        "suite": "prefill",
        "kind": "attn_prefill",
        "class": "transferable",
        "params": params,
        "dtype": dtype,
    }


@pytest.mark.parametrize(
    "b,hq,hkv,sq,skv,d,full,causal,nbytes",
    [
        (1, 1, 1, 2, 2, 4, 64, 48, 64),
        (2, 4, 2, 3, 5, 8, 3840, 3072, 1408),
        (1, 8, 1, 1, 7, 16, 3584, 3584, 960),
    ],
)
def test_hand_counted_shapes(b, hq, hkv, sq, skv, d, full, causal, nbytes):
    params = {
        "batch": b,
        "heads_q": hq,
        "heads_kv": hkv,
        "seq_q": sq,
        "seq_kv": skv,
        "head_dim": d,
    }
    for mask, expected in [(0, full), (1, causal)]:
        cost = analytic(Workload.model_validate(row(dict(params, causal=mask))))
        assert (cost.flops, cost.bytes) == (expected, nbytes)


def test_rtx4090_spec_roofline_958_ms():
    workload = Workload.model_validate(row(SQUARE))
    card = load_card(CARD)
    ctx = Context(workload, card, card, None)
    estimate, abstention = SpecRoofline().predict(ctx)
    assert abstention is None
    assert estimate.point == pytest.approx(958, abs=1)
    for predictor in (RooflineFloor(), EffTransfer()):
        estimate, abstention = predictor.predict(ctx)
        assert estimate is None and abstention.reasons


@pytest.mark.parametrize("key", [*SQUARE, "dtype"])
def test_cli_missing_input(tmp_path, monkeypatch, capsys, key):
    data = row(SQUARE.copy())
    del (data if key == "dtype" else data["params"])[key]
    (tmp_path / "cards").mkdir()
    shutil.copy(CARD, tmp_path / "cards")
    (tmp_path / "suites").mkdir()
    (tmp_path / "suites/prefill.yaml").write_text(yaml.safe_dump({"workloads": [data]}))
    monkeypatch.chdir(tmp_path)
    assert main(["predict", "--chip", "rtx4090", "--suite", "prefill"]) == 1
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1 and lines[0].startswith("error:")


@pytest.mark.parametrize(
    "change",
    [
        {"causal": "false"},
        {"causal": 2},
        {"B": False},
        {"S": 3.5},
        {"D": 0},
        {"H": -1},
        {"heads_q": 8},
    ],
)
def test_invalid_params(change):
    with pytest.raises(ValidationError):
        Workload.model_validate(row(SQUARE | change))


def test_validate_rectangular_mask_and_grouped_heads():
    params = {
        "B": 1,
        "heads_q": 4,
        "heads_kv": 2,
        "D": 4,
        "seq_q": 5,
        "seq_kv": 3,
        "causal": False,
    }
    assert analytic(Workload.model_validate(row(params))).flops == 960
    with pytest.raises(ValidationError, match="seq_q <= seq_kv"):
        Workload.model_validate(row(params | {"causal": True}))
    with pytest.raises(ValidationError, match="divisible"):
        Workload.model_validate(row(params | {"heads_q": 3}))
    with pytest.raises(ValidationError, match="dtype must be bf16"):
        Workload.model_validate(row(params, dtype="fp8"))
