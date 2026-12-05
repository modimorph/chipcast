"""Issue #83 PR-A: the `copy_h2d` kind (host to device over PCIe), the card field `pcie_gb_s` and its roofline."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from chipcast.cards import load_card
from chipcast.cli import lint_card, main
from chipcast.predictors.base import Context
from chipcast.predictors.eff_transfer import EffTransfer
from chipcast.predictors.roofline_floor import RooflineFloor, floor_ms
from chipcast.predictors.spec_roofline import SpecRoofline, roofline_ms
from chipcast.predictors.wave_scaling import wave_scaling_ms
from chipcast.schema import Card, Workload
from chipcast.workloads import analytic, bw_field

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024


def card(chip: str = "rtx4090") -> Card:
    return load_card(ROOT / "cards" / f"{chip}.yaml")


def raw(chip: str) -> dict:
    return yaml.safe_load((ROOT / "cards" / f"{chip}.yaml").read_text())


def h2d(n: int, pinned: int = 1, **extra) -> Workload:
    params = {"bytes": n, "pinned": pinned, **extra}
    return Workload.model_validate(
        {
            "workload_id": f"copy_h2d.{n}",
            "suite": "t83",
            "kind": "copy_h2d",
            "class": "transferable",
            "params": params,
        }
    )


def d2d(n: int) -> Workload:
    return Workload.model_validate(
        {
            "workload_id": f"copy.{n}",
            "suite": "t83",
            "kind": "copy",
            "class": "transferable",
            "params": {"bytes": n},
        }
    )


@pytest.mark.parametrize(
    ("n", "pinned", "want_bytes"),
    [
        (MIB, 1, 1_048_576.0),
        (64 * MIB, 0, 67_108_864.0),
        (4 * 1024 * MIB, 1, 4_294_967_296.0),
    ],
)
def test_analytic_counts_one_direction_and_no_flops(n, pinned, want_bytes):
    a = analytic(h2d(n, pinned))
    assert a.flops == 0.0
    assert a.bytes == want_bytes
    assert analytic(d2d(n)).bytes == 2 * want_bytes


@pytest.mark.parametrize(
    ("n", "want_ms"),
    [
        (MIB, 1_048_576 / 31.5e9 * 1e3),
        (64 * MIB, 67_108_864 / 31.5e9 * 1e3),
        (12_300_000_000, 390.476),
    ],
)
def test_spec_roofline_uses_the_pcie_bandwidth(n, want_ms):
    assert roofline_ms(h2d(n), card()) == pytest.approx(want_ms, rel=1e-5)


def test_issue_acceptance_390_ms_and_copy_stays_24_40_ms():
    c = card()
    assert abs(roofline_ms(h2d(12_300_000_000), c) - 390.0) <= 1.0
    assert round(roofline_ms(d2d(12_300_000_000), c), 2) == 24.40
    assert bw_field(h2d(1)) == "pcie" and bw_field(d2d(1)) == "bw"


def test_pinned_and_pageable_share_the_pcie_floor():
    c = card()
    assert roofline_ms(h2d(MIB, 0), c) == roofline_ms(h2d(MIB, 1), c)


def test_rtx4090_pcie_field_is_sourced():
    f = card().pcie_gb_s
    assert f is not None and f.value == 31.5 and f.provenance == "spec"
    assert f.source.startswith("https://") and f.date == "2026-12-05"
    assert "Gen 4" in f.note and "128/130" in f.note


@pytest.mark.parametrize("chip", ["b200", "b300", "h100_sxm", "h200"])
def test_cards_without_pcie_still_load_and_spec_roofline_abstains(chip):
    c = card(chip)
    assert c.pcie_gb_s is None
    ctx = Context(workload=h2d(MIB), src_card=c, dst_card=c, src_obs=None)
    est, ab = SpecRoofline().predict(ctx)
    assert est is None and "pcie_gb_s is null" in ab.reasons[0]


def test_the_pcie_field_stays_outside_iter_fields():
    assert len(card().iter_fields()) == 13
    assert "pcie_gb_s" not in dict(card().iter_fields())


@pytest.mark.parametrize(
    ("params", "match"),
    [
        ({"pinned": 1}, "'bytes' must be a positive integer"),
        ({"bytes": 0, "pinned": 1}, "'bytes' must be a positive integer"),
        ({"bytes": 1.5, "pinned": 1}, "'bytes' must be a positive integer"),
        ({"bytes": MIB}, "'pinned' must be 0 or 1"),
        ({"bytes": MIB, "pinned": 2}, "'pinned' must be 0 or 1"),
        (
            {"bytes": MIB, "pinned": 1, "family": "copy_h2d.pageable"},
            "family must be 'copy_h2d.pinned'",
        ),
    ],
)
def test_schema_refuses_a_bad_or_missing_param(params, match):
    with pytest.raises(ValidationError, match=match):
        Workload.model_validate(
            {
                "workload_id": "x",
                "suite": "t83",
                "kind": "copy_h2d",
                "class": "transferable",
                "params": params,
            }
        )


def test_schema_refuses_a_dtype():
    with pytest.raises(ValidationError, match="dtype must be null"):
        Workload.model_validate(
            {
                "workload_id": "x",
                "suite": "t83",
                "kind": "copy_h2d",
                "class": "transferable",
                "dtype": "bf16",
                "params": {"bytes": MIB, "pinned": 1},
            }
        )


def test_schema_accepts_both_families():
    assert h2d(MIB, 1, family="copy_h2d.pinned").params["family"] == "copy_h2d.pinned"
    assert h2d(MIB, 0, family="copy_h2d.pageable").params["pinned"] == 0


def _repo(tmp_path: Path, rows: list[dict]) -> Path:
    (tmp_path / "cards").mkdir()
    (tmp_path / "suites").mkdir()
    shutil.copy(ROOT / "cards" / "rtx4090.yaml", tmp_path / "cards" / "rtx4090.yaml")
    (tmp_path / "suites" / "t83.yaml").write_text(yaml.safe_dump({"workloads": rows}))
    return tmp_path


def _row(params: dict) -> dict:
    return {
        "workload_id": "copy_h2d.x",
        "suite": "t83",
        "kind": "copy_h2d",
        "class": "transferable",
        "params": params,
    }


def test_cli_predict_refuses_a_missing_param_with_error_line(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(_repo(tmp_path, [_row({"bytes": MIB})]))
    assert main(["predict", "--chip", "rtx4090", "--suite", "t83"]) == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert (
        len(err) == 1
        and err[0].startswith("error: ")
        and "'pinned' must be 0 or 1" in err[0]
    )


def test_cli_predict_accepts_a_good_row(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(
        _repo(
            tmp_path,
            [_row({"bytes": 12_300_000_000, "pinned": 1, "family": "copy_h2d.pinned"})],
        )
    )
    assert main(["predict", "--chip", "rtx4090", "--suite", "t83"]) == 0
    assert "1 predictions, 0 abstentions" in capsys.readouterr().out


def _write(tmp_path: Path, data: dict) -> Path:
    p = tmp_path / f"{data['chip']}.yaml"
    p.write_text(yaml.safe_dump(data, sort_keys=False))
    return p


def test_card_lint_demands_pcie_for_rtx4090(tmp_path):
    data = raw("rtx4090")
    del data["pcie_gb_s"]
    problems, _, _ = lint_card(
        _write(tmp_path, data), require_arch_source=True, require_pcie=True
    )
    assert problems == ["pcie_gb_s: required for a chip with copy_h2d rows (issue #83)"]
    assert lint_card(_write(tmp_path, data))[0] == []


def test_card_lint_cli_fails_rtx4090_without_pcie(tmp_path, capsys):
    data = raw("rtx4090")
    del data["pcie_gb_s"]
    assert main(["card", "lint", str(_write(tmp_path, data))]) == 1
    assert "pcie_gb_s: required" in capsys.readouterr().out


def test_card_lint_does_not_demand_pcie_for_other_chips(tmp_path):
    problems, _, _ = lint_card(
        _write(tmp_path, raw("h100_sxm")), require_arch_source=True, require_pcie=True
    )
    assert problems == []


@pytest.mark.parametrize(
    ("change", "want"),
    [
        ({"value": 0}, "pcie_gb_s: needs a positive number, got 0"),
        (
            {"source": "Ada whitepaper"},
            "pcie_gb_s: a spec source must be an http(s) URL",
        ),
        ({"date": "2999-01-01"}, "pcie_gb_s: date 2999-01-01 is in the future"),
    ],
)
def test_card_lint_checks_the_pcie_field_like_any_number(tmp_path, change, want):
    data = copy.deepcopy(raw("rtx4090"))
    data["pcie_gb_s"].update(change)
    problems, _, _ = lint_card(
        _write(tmp_path, data), require_arch_source=True, require_pcie=True
    )
    assert want in problems


def test_other_predictors_never_use_vram_bandwidth_for_copy_h2d():
    c = card()
    with pytest.raises(ValueError, match="no measured pcie bandwidth"):
        floor_ms(h2d(MIB), c)
    ctx = Context(workload=h2d(MIB), src_card=c, dst_card=c, src_obs=None)
    assert RooflineFloor().predict(ctx)[0] is None
    assert EffTransfer().predict(ctx)[0] is None
    h100 = card("h100_sxm").model_copy(
        update={"pcie_gb_s": c.pcie_gb_s.model_copy(update={"value": 63.0})}
    )
    assert wave_scaling_ms(10.0, h2d(MIB), c, h100) == pytest.approx(10.0 * 31.5 / 63.0)
