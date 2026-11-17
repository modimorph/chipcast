"""Review S9 P1-6: the estimate and the Modal timeout are one number; the estimate is a
reservation, never booked as spend."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from ledger_support import World

from chipcast.runner_gate import (
    CONTAINER_TIMEOUT_S,
    GateError,
    load_routes,
    validate_timeout,
)
from chipcast.spend import RunRequest, committed, load_budget

ROOT = Path(__file__).resolve().parents[1]
ROUTES = load_routes(ROOT / "config" / "chips.yaml")
BUDGET = load_budget(ROOT / "config" / "budget.yaml")


def load_modal_app():
    spec = importlib.util.spec_from_file_location(
        "modal_app_under_test", ROOT / "runners" / "modal_app.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_validate_timeout_refuses_values_the_estimate_cannot_cover():
    assert validate_timeout(60) == 60.0
    assert validate_timeout(CONTAINER_TIMEOUT_S) == CONTAINER_TIMEOUT_S
    for bad in (0, -1, CONTAINER_TIMEOUT_S + 1, 10_000):
        with pytest.raises(GateError, match="outside"):
            validate_timeout(bad)


def test_the_modal_function_timeout_equals_the_estimated_timeout(monkeypatch):
    fake = MagicMock()
    monkeypatch.setitem(sys.modules, "modal", fake)
    mod = load_modal_app()
    mod.build_app(ROUTES, "chipcast-0123456789abcdef", 60.0)
    kwargs = [c.kwargs for c in fake.App.return_value.function.call_args_list]
    assert kwargs and all(k["timeout"] == 60 for k in kwargs)
    with pytest.raises(GateError):
        mod.build_app(ROUTES, "chipcast-0123456789abcdef", CONTAINER_TIMEOUT_S + 1)


def test_dry_run_plan_uses_the_given_timeout():
    mod = load_modal_app()
    plan = mod.modal_plan(ROUTES["h100_sxm"], "n", "f", "r", 300.0)
    assert plan["timeout_s"] == 300.0


def test_launch_passes_the_estimated_timeout_and_books_no_spend(monkeypatch):
    w = World()
    w.led.commit_and_push = lambda msg: None  # no git push in a unit test
    stored = []
    w.led.store_measurement = lambda *a, **k: stored.append(a)
    monkeypatch.setattr(
        "chipcast.ledger.Ledger.open", classmethod(lambda cls, p, *a, **k: w.led)
    )
    mod = load_modal_app()
    seen = {}

    def fake_build(routes, app_name, timeout_s=None):
        seen["timeout_s"] = timeout_s
        fn = SimpleNamespace(
            remote=lambda payload: {"rc": 0, "jsonl_b64": "", "tsr_b64": ""}
        )
        return SimpleNamespace(
            app_id="ap-1",
            run=lambda: MagicMock(),
        ), {"h100_sxm": fn}

    monkeypatch.setattr(mod, "build_app", fake_build)
    monkeypatch.setitem(sys.modules, "modal", MagicMock())
    args = SimpleNamespace(
        repo=str(ROOT),
        run_id="r1",
        question="settle on H100: the 4090 has no wgmma",
        timeout_s=60.0,
        owner_ok=False,
        yes_spend=True,
    )
    gate = SimpleNamespace(
        freeze_id="v0.h100_sxm.20261120T110000",
        app_name="chipcast-x",
        freeze_sha="abcdef1234",
    )
    assert mod.launch(args, ROUTES["h100_sxm"], ROUTES, gate) == 0
    assert seen["timeout_s"] == 60.0
    assert not w.led.path("ledger", "spend.jsonl").exists()  # not booked as spend
    runs = [
        json.loads(x)
        for x in w.led.path("ledger", "runs.jsonl").read_text().splitlines()
    ]
    assert runs[0]["timeout_s"] == 60.0
    ((_t, usd, prov),) = committed(w.led)
    assert prov == "modal" and usd == pytest.approx(60 / 3600 * 3.95 * 1.3, abs=1e-5)


def test_launch_refuses_a_timeout_above_the_container_limit():
    mod = load_modal_app()
    args = SimpleNamespace(
        repo=str(ROOT),
        run_id="r1",
        question="q" * 30,
        timeout_s=CONTAINER_TIMEOUT_S + 1.0,
        owner_ok=False,
        yes_spend=True,
    )
    assert (
        mod.launch(
            args,
            ROUTES["h100_sxm"],
            ROUTES,
            SimpleNamespace(freeze_id="f", app_name="a", freeze_sha="abcdef1"),
        )
        == 2
    )


def test_close_run_books_the_bill_and_replaces_the_estimate(monkeypatch):
    w = World()
    w.led.commit_and_push = lambda msg: None
    monkeypatch.setattr(
        "chipcast.ledger.Ledger.open", classmethod(lambda cls, p, *a, **k: w.led)
    )
    now = dt.datetime(2026, 11, 20, 12, 0, tzinfo=dt.UTC)
    from chipcast.spend import authorize

    authorize(
        w.led,
        RunRequest(
            "r1", "f", "h100_sxm", "settle on H100: the 4090 has no wgmma", 1200.0
        ),
        ROUTES["h100_sxm"],
        BUDGET,
        now,
    )
    mod = load_modal_app()
    assert mod.main(["--close-run", "r1"]) == 2  # no bill given
    assert (
        mod.main(["--close-run", "r1", "--billed-usd", "0.80", "--repo", str(ROOT)])
        == 0
    )
    ((_t, usd, _prov),) = committed(w.led)
    assert usd == 0.8
