"""Review S9 P1-5: spend.check fails closed. Only the own machine is free."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
import yaml
from ledger_support import World

from chipcast.runner_gate import ChipRoute, load_routes
from chipcast.spend import RunRequest, SpendRefused, check, load_budget

ROOT = Path(__file__).resolve().parents[1]
BUDGET = load_budget(ROOT / "config" / "budget.yaml")
NOW = dt.datetime(2026, 11, 20, 12, 0, 0, tzinfo=dt.UTC)
Q = "settle freeze on B200: the 4090 has no tcgen05 path"


def route(provider: str, price: float = 6.25) -> ChipRoute:
    return ChipRoute("b200", provider, "sm_100", price)


@pytest.mark.parametrize(
    "provider", ["vast", "lambda", "lium", "hyperstack", "jarvislabs", "Modal", "x"]
)
def test_any_non_own_provider_needs_a_question(provider):
    w = World()
    req = RunRequest("r1", "v0.b200.20261120T110000", "b200", None, 36000.0)
    with pytest.raises(SpendRefused, match="4090 first"):
        check(w.led, req, route(provider), BUDGET, NOW)


@pytest.mark.parametrize("provider", ["vast", "Modal", "x"])
def test_any_non_own_provider_is_costed_and_capped(provider):
    w = World()
    big = RunRequest("r1", "f", "b200", Q, 36000.0)  # 10 h x 6.25 x 1.3 = $81
    with pytest.raises(SpendRefused, match="per-run cap"):
        check(w.led, big, route(provider), BUDGET, NOW)
    small = RunRequest("r2", "f", "b200", Q, 600.0)
    assert check(w.led, small, route(provider), BUDGET, NOW) > 0


def test_only_pc4090_is_free():
    w = World()
    req = RunRequest("r1", "f", "b200", None, 36000.0)
    assert check(w.led, req, route("pc4090", 0.0), BUDGET, NOW) == 0.0


def _write(tmp_path, provider, price):
    f = tmp_path / "chips.yaml"
    f.write_text(
        yaml.safe_dump(
            {
                "chips": {
                    "b200": {
                        "provider": provider,
                        "arch": "sm_100",
                        "price_per_hour_usd": price,
                    }
                }
            }
        )
    )
    return f


@pytest.mark.parametrize("provider", ["Modal", "modall", "", "aws"])
def test_load_routes_rejects_unknown_provider_strings(tmp_path, provider):
    with pytest.raises(ValueError, match="unknown provider"):
        load_routes(_write(tmp_path, provider, 1.0))


def test_load_routes_rejects_a_rented_provider_with_no_price(tmp_path):
    with pytest.raises(ValueError, match="price"):
        load_routes(_write(tmp_path, "vast", 0.0))
    assert load_routes(_write(tmp_path, "vast", 1.0))["b200"].provider == "vast"
