"""Issue #83 offload kinds: `nvme_read` (host NVMe to RAM) and `moe_offload_decode` (one decoded token of a MoE model whose experts sit partly in host RAM), with hand-computed bytes."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from chipcast.cards import load_card
from chipcast.cli import main
from chipcast.freeze_order import guarded
from chipcast.predictors.base import Context
from chipcast.predictors.decode_budget import DecodeBudget
from chipcast.predictors.roofline_floor import RooflineFloor
from chipcast.predictors.spec_roofline import SpecRoofline
from chipcast.predictors.wave_scaling import WaveScaling
from chipcast.schema import Workload
from chipcast.workloads import OffloadBytes, analytic, bw_field, family, offload_bytes

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
GIB = 1024 * MIB


def wl(kind: str, params: dict, dtype: str | None = None) -> Workload:
    return Workload.model_validate(
        {"workload_id": f"{kind}.x", "suite": "t83o", "kind": kind,
         "class": "transferable", "dtype": dtype, "params": params}
    )  # fmt: skip


def moe(
    expert: int, dense: int, r: float, cpu: float, cache: int = 0, **extra
) -> Workload:
    params = {"expert_bytes": expert, "dense_bytes": dense, "resident_share": r,
              "cpu_share": cpu, "moe_cache_mib": cache, "metric": "tok_s", **extra}  # fmt: skip
    return wl("moe_offload_decode", params)


@pytest.mark.parametrize(
    ("n", "direct", "fam"),
    [(MIB, 1, "nvme_read.direct"), (256 * MIB, 0, "nvme_read.buffered"),
     (7 * GIB, 1, "nvme_read.direct")],
)  # fmt: skip
def test_nvme_read_counts_one_read_and_no_flops(n, direct, fam):
    w = wl("nvme_read", {"bytes": n, "direct": direct})
    a = analytic(w)
    assert (a.flops, a.bytes) == (0.0, float(n))
    assert family(w) == fam and bw_field(w) == "nvme"


@pytest.mark.parametrize(
    ("w", "want"),
    [
        (moe(1_000_000_000, 500_000_000, 1.0, 0.0), OffloadBytes(1.5e9, 0.0, 0.0)),
        (moe(1_200_000_000, 300_000_000, 0.75, 1.0), OffloadBytes(1.2e9, 3.0e8, 0.0)),
        (moe(2_000_000_000, 100_000_000, 0.5, 0.25, 4096), OffloadBytes(1.1e9, 2.5e8, 7.5e8)),
    ],
)  # fmt: skip
def test_moe_offload_bytes_split_by_tier(w, want):
    got = offload_bytes(w)
    assert got.vram == pytest.approx(want.vram, rel=1e-12)
    assert got.ram_cpu == pytest.approx(want.ram_cpu, rel=1e-12)
    assert got.link == pytest.approx(want.link, rel=1e-12)
    total = w.params["expert_bytes"] + w.params["dense_bytes"]
    assert got.vram + got.ram_cpu + got.link == pytest.approx(total, rel=1e-12)


def test_moe_offload_has_no_single_call_roofline():
    with pytest.raises(ValueError, match="per-token tier split"):
        analytic(moe(10, 0, 0.5, 1.0))
    with pytest.raises(ValueError, match="no offload tier split"):
        offload_bytes(wl("nvme_read", {"bytes": MIB, "direct": 1}))


@pytest.mark.parametrize(
    ("params", "match"),
    [
        ({"bytes": MIB}, "'direct' must be 0 or 1"),
        ({"bytes": 0, "direct": 1}, "'bytes' must be a positive integer"),
        ({"bytes": True, "direct": 1}, "must be numeric"),
        ({"bytes": MIB, "direct": 1, "family": "nvme_read.buffered"}, "family must be"),
    ],
)  # fmt: skip
def test_nvme_read_refuses_bad_params(params, match):
    with pytest.raises(ValidationError, match=match):
        wl("nvme_read", params)


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"expert_bytes": 0}, "'expert_bytes' must be an integer >= 1"),
        ({"dense_bytes": -1}, "'dense_bytes' must be an integer >= 0"),
        ({"resident_share": 1.5}, "'resident_share' must be a number in"),
        ({"cpu_share": True}, "must be numeric"),
        ({"moe_cache_mib": 1.5}, "'moe_cache_mib' must be an integer"),
        ({"metric": "time_ms"}, "'metric' must be one of"),
    ],
)  # fmt: skip
def test_moe_offload_refuses_bad_params(change, match):
    params = {"expert_bytes": 10, "dense_bytes": 0, "resident_share": 0.5,
              "cpu_share": 1, "moe_cache_mib": 0, "metric": "tok_s", **change}  # fmt: skip
    with pytest.raises(ValidationError, match=match):
        wl("moe_offload_decode", params)


def test_moe_offload_refuses_a_dtype():
    with pytest.raises(ValidationError, match="dtype must be null"):
        wl("moe_offload_decode", moe(10, 0, 0.5, 1.0).params, "bf16")


def test_existing_predictors_abstain_on_both_kinds():
    card = load_card(ROOT / "cards" / "rtx4090.yaml")
    rows = [wl("nvme_read", {"bytes": GIB, "direct": 1}), moe(10**9, 10**8, 0.5, 1.0)]
    for w in rows:
        for p in (SpecRoofline(), RooflineFloor(), DecodeBudget(), WaveScaling()):
            est, abst = p.predict(Context(w, card, card, None))
            assert est is None and abst is not None, (p.name, w.kind)
    _, abst = SpecRoofline().predict(Context(rows[0], card, card, None))
    assert "nvme_read_gb_s" in abst.reasons[0]


def test_new_kinds_must_be_frozen_before_they_are_measured():
    for w in (wl("nvme_read", {"bytes": MIB, "direct": 0}), moe(10, 0, 1.0, 0.0)):
        assert guarded(w.dump())


def test_cli_predict_refuses_a_missing_param_with_error_line(
    tmp_path, monkeypatch, capsys
):
    (tmp_path / "cards").mkdir()
    (tmp_path / "suites").mkdir()
    shutil.copy(ROOT / "cards" / "rtx4090.yaml", tmp_path / "cards" / "rtx4090.yaml")
    row = {"workload_id": "m", "suite": "t83o", "kind": "moe_offload_decode",
           "class": "transferable", "params": {"expert_bytes": 10}}  # fmt: skip
    (tmp_path / "suites" / "t83o.yaml").write_text(yaml.safe_dump({"workloads": [row]}))
    monkeypatch.chdir(tmp_path)
    assert main(["predict", "--chip", "rtx4090", "--suite", "t83o"]) == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("error: ") and "dense_bytes" in err[0]
