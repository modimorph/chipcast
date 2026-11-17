"""Runners (S8): launch gate, container preflight, dry run. No Modal call, no GPU, no network."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from ledger_support import T0, World

from chipcast.runner_gate import (
    GateError,
    check_launch,
    container_preflight,
    load_routes,
    modal_plan,
)
from chipcast.schema import sha256_hex
from chipcast.witness import app_name_for_manifest

ROOT = Path(__file__).resolve().parents[1]
ROUTES = load_routes(ROOT / "config" / "chips.yaml")


def test_chips_config_routes_and_prices():
    assert set(ROUTES) == {"rtx4090", "h100_sxm", "h200", "b200"}
    h = ROUTES["h100_sxm"]
    assert (h.provider, h.modal_gpu, h.arch, h.price_per_hour_usd) == (
        "modal",
        "H100!",
        "sm_90",
        3.95,
    )
    assert ROUTES["b200"].arch == "sm_100" and ROUTES["rtx4090"].provider == "pc4090"
    raw = yaml.safe_load((ROOT / "config" / "chips.yaml").read_text())["chips"]
    for chip, d in raw.items():
        if d["provider"] == "modal":
            assert (
                d["price_source"].startswith("https://")
                and d["price_date"] == "2026-11-17"
            ), chip


def test_budget_config_has_the_v2_caps():
    b = yaml.safe_load((ROOT / "config" / "budget.yaml").read_text())
    assert (
        b["month_cap_usd"],
        b["per_run_cap_usd"],
        b["day_cap_usd"],
        b["alert_pct"],
    ) == (500, 15, 40, 80)
    assert b["v0_1_cap_usd"] == 5


def test_gate_passes_for_a_verified_freeze_and_binds_the_app_name():
    w = World()
    fr = w.freeze(T0)
    g = check_launch(w.led, fr.freeze_id, "h100_sxm")
    msha = sha256_hex(fr.manifest.read_bytes())
    assert g.manifest_sha256 == msha and g.app_name == app_name_for_manifest(msha)
    assert g.freeze_sha == fr.commit and g.t_freeze_tsa == "2026-11-17T12:00:00Z"


def test_gate_refuses_a_wrong_chip_an_unknown_freeze_and_a_missing_token():
    w = World()
    fr = w.freeze(T0)
    with pytest.raises(GateError, match="not a freeze of chip"):
        check_launch(w.led, fr.freeze_id, "b200")
    with pytest.raises(GateError, match="manifest or token missing"):
        check_launch(w.led, "v0.h100_sxm.20301231T000000", "h100_sxm")
    fr.manifest.with_suffix(".tsr").unlink()
    with pytest.raises(GateError, match="manifest or token missing"):
        check_launch(w.led, fr.freeze_id, "h100_sxm")


def test_gate_refuses_when_the_manifest_is_not_on_origin():
    w = World()
    fr = w.freeze(T0)
    # a local-only manifest: reset the remote ledger branch to before the freeze
    first = w.led.git("rev-list", "--max-parents=0", "HEAD").split()[0]
    subprocess.run(
        ["git", "push", "-q", "--force", str(w.remote), f"{first}:refs/heads/ledger"],
        cwd=w.repo,
        check=True,
    )
    with pytest.raises(GateError):
        check_launch(w.led, fr.freeze_id, "h100_sxm")


def test_container_preflight_checks():
    h = ROUTES["h100_sxm"]
    ok_arch = ["sm_80", "sm_90", "sm_100"]
    container_preflight(ok_arch, "NVIDIA H100 80GB HBM3", h, "abcdef1234")
    with pytest.raises(GateError, match="freeze_sha"):
        container_preflight(ok_arch, "NVIDIA H100 80GB HBM3", h, "")
    with pytest.raises(GateError, match="arch list"):
        container_preflight(["sm_80"], "NVIDIA H100 80GB HBM3", h, "abcdef1234")
    with pytest.raises(GateError, match="upgraded to an H200"):
        container_preflight(ok_arch, "NVIDIA H200", h, "abcdef1234")
    container_preflight(ok_arch, "NVIDIA B200", ROUTES["b200"], "abcdef1234")


def test_plan_names_the_provider_time_field_and_the_binding():
    p = modal_plan(
        ROUTES["h100_sxm"],
        "chipcast-0123456789abcdef",
        "v0.h100_sxm.20261117T120000",
        "r1",
    )
    f = p["provider_time_field"]
    assert (f["start_key"], f["id_key"], f["name_key"]) == (
        "created_at",
        "app_id",
        "description",
    )
    assert "chipcast-0123456789abcdef" in f["binding"]
    assert p["gpu"] == "H100!" and p["timeout_s"] == 1200
    assert any("torch==2.14.1+cu130" in x for x in p["image"]["pip"])


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "runners" / "modal_app.py"), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_modal_dry_run_prints_the_provider_time_field_and_never_imports_modal():
    code = (
        "import sys, runpy; sys.argv = ['modal_app.py', '--dry-run', '--chip', 'h100_sxm']; "
        "rc = 0\n"
        "try:\n    runpy.run_path('runners/modal_app.py', run_name='__main__')\n"
        "except SystemExit as e:\n    rc = e.code\n"
        "print('MODAL_LOADED', 'modal' in sys.modules, rc)"
    )
    p = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "provider-time field it will read: created_at" in p.stdout
    assert "MODAL_LOADED False 0" in p.stdout


def test_modal_launch_is_refused_without_a_freeze_and_while_the_spend_gate_is_missing():
    p = _run("--launch", "--chip", "h100_sxm")
    assert p.returncode == 2 and "needs --freeze-id" in p.stderr
    p = _run("--dry-run", "--launch", "--chip", "h100_sxm")
    assert p.returncode == 2  # exactly one of the two flags
    p = _run("--dry-run", "--chip", "rtx4090")
    assert p.returncode == 2 and "no Modal route" in p.stderr


def test_pc4090_script_is_valid_bash_gated_and_installs_nothing():
    script = ROOT / "runners" / "pc4090.sh"
    assert subprocess.run(["/bin/bash", "-n", str(script)], check=False).returncode == 0
    text = script.read_text()
    assert "runner_gate check" in text  # the gate runs before anything else
    assert text.index("runner_gate check") < text.index("ssh pc")
    assert "net_guard.ps1" in text and "plan40-sglang/bin/python" in text
    assert "pip install" not in text and "uv pip" not in text
    assert (ROOT / "runners" / "net_guard.ps1").exists()


def test_gate_result_json_is_what_the_shell_script_reads():
    w = World()
    fr = w.freeze(T0)
    from dataclasses import asdict

    g = check_launch(w.led, fr.freeze_id, "h100_sxm")
    assert json.loads(json.dumps(asdict(g)))["freeze_sha"] == fr.commit
    assert SimpleNamespace(**asdict(g)).app_name.startswith("chipcast-")
    assert isinstance(dt.datetime.fromisoformat(g.t_freeze_tsa), dt.datetime)
