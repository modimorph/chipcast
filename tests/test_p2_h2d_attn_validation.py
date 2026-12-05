from pathlib import Path

import pytest
from pydantic import ValidationError

from chipcast.cards import load_card
from chipcast.predictors.spec_roofline import roofline_ms
from chipcast.schema import Workload
from chipcast.workloads import family


def workload(kind, params, dtype=None):
    return Workload.model_validate(
        {
            "workload_id": "example",
            "suite": "p2",
            "kind": kind,
            "class": "transferable",
            "dtype": dtype,
            "params": params,
        }
    )


def test_copy_numeric_params_reject_booleans():
    for kind, params, key in (
        ("copy_h2d", {"bytes": 1, "pinned": 1}, "bytes"),
        ("copy_h2d", {"bytes": 1, "pinned": 1}, "pinned"),
        ("copy", {"bytes": 1}, "bytes"),
    ):
        for value in (True, False):
            with pytest.raises(ValidationError, match=rf"{kind}: param '{key}'"):
                workload(kind, params | {key: value})


def test_h2d_family_follows_host_memory_type():
    for pinned, expected in ((1, "copy_h2d.pinned"), (0, "copy_h2d.pageable")):
        params = {"bytes": 1, "pinned": pinned}
        assert family(workload("copy_h2d", params)) == expected
        assert family(workload("copy_h2d", params | {"family": expected})) == expected


def test_prefill_rejects_oversize_dimensions_before_roofline():
    card = load_card(Path(__file__).resolve().parents[1] / "cards/rtx4090.yaml")
    params = {"B": 1, "H": 56, "S": 74300, "D": 128, "causal": 0}
    with pytest.raises(ValueError, match=r"attn_prefill: seq_q"):
        roofline_ms(workload("attn_prefill", params | {"S": 10**160}, "bf16"), card)
    for key in ("B", "H", "S", "D"):
        workload("attn_prefill", params | {key: 2**31}, "bf16")
        with pytest.raises(ValidationError, match=r"attn_prefill:"):
            workload("attn_prefill", params | {key: 2**31 + 1}, "bf16")
