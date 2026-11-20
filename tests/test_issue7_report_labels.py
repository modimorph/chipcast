"""Issue #7 (review S9 P2-4, P2-7, P2-8): supply label, counted drops, rank interval label."""

from __future__ import annotations

import datetime as dt
import json

import pytest
import yaml
from ledger_support import T0, World, no_socket  # noqa: F401
from test_score import cell_of, rec

from chipcast.report import (
    RANK_WILSON_NOTE,
    SUPPLY_LABEL,
    render_report,
    write_report,
)
from chipcast.score import (
    UNMATCHED_REASON,
    _suite_families,
    load_records_counted,
    score,
)
from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")


def b300_rows(chip="b300", n=20):
    return [
        rec(
            i,
            chip=chip,
            chip_tier="T2",
            family=f"fam{i % 6}",
            measured=10.0 * 1.2**i,
            point=10.0 * 1.2**i,
        )
        for i in range(n)
    ]


def _t2(md: str) -> str:
    return md.split("## T2 Blackwell")[1].split("## Rough prior")[0]


def test_a_supply_limited_cell_is_labelled_in_the_row_and_in_every_bar():
    cells, dropped = score(b300_rows(), supply_limited=["b300"])
    md, _ = render_report(cells, dropped, title="t")
    t2 = _t2(md)
    assert f"| 20 {SUPPLY_LABEL} |" in t2
    bars = t2.split("Bars (point, 95% interval, n):")[1]
    mdape = next(x for x in bars.splitlines() if "MdAPE" in x)
    assert mdape.endswith(SUPPLY_LABEL)
    assert SUPPLY_LABEL in next(x for x in bars.splitlines() if "coverage" in x)


def test_a_full_n_cell_on_b300_carries_no_supply_label():
    cells, dropped = score(b300_rows(n=36), supply_limited=["b300"])
    md, _ = render_report(cells, dropped, title="t")
    assert SUPPLY_LABEL not in md


def test_only_b300_may_use_the_relaxed_n_of_20():
    for chip in ("h100_sxm", "b200", "h200"):
        cells, _ = score(b300_rows(chip=chip), supply_limited=[chip])
        c = cell_of(cells, im="differs")
        assert not c.sufficient and not c.supply_limited, chip
    cells, _ = score(b300_rows(), supply_limited=["b300"])
    assert cell_of(cells).sufficient


def test_write_report_passes_supply_limited_only_when_asked():
    # no ledger records here: the call itself must accept the option and stay quiet
    w = World()
    mp, _ = write_report(w.led, "t", "t", supply_limited=["b300"])
    assert SUPPLY_LABEL not in mp.read_text()


def _settled_world():
    w = World()
    fr = w.freeze(T0)
    w.measure(
        fr,
        provider_start=T0 + dt.timedelta(seconds=120),
        end=T0 + dt.timedelta(seconds=600),
    )
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    return w


def test_a_settlement_whose_prediction_is_in_no_manifest_is_counted_not_dropped_silently():
    w = _settled_world()
    f = w.led.path("ledger", "settled.jsonl")
    row = json.loads(f.read_text().splitlines()[0])
    f.write_text(f.read_text().replace(row["pred_id"], "ab" * 32))
    recs, refused = load_records_counted(w.led)
    assert recs == [] and refused == {UNMATCHED_REASON: 1}
    mp, jp = write_report(w.led, "t", "t")
    assert f"1 x {UNMATCHED_REASON}" in mp.read_text()
    assert json.loads(jp.read_text())["excluded"] == {UNMATCHED_REASON: 1}


def test_the_family_comes_from_the_suite_the_prediction_names(tmp_path):
    w = World()
    suites = w.repo / "suites"
    suites.mkdir(exist_ok=True)
    wl = {
        "workload_id": "gemm_bf16.mini",
        "suite": "mini",
        "kind": "gemm",
        "class": "transferable",
        "dtype": "bf16",
        "params": {"m": 8, "n": 8, "k": 8, "family": "mini_family"},
    }
    (suites / "mini.yaml").write_text(yaml.safe_dump({"workloads": [wl]}))
    assert _suite_families(w.led, "mini", {}) == {"gemm_bf16.mini": "mini_family"}
    assert (
        _suite_families(w.led, "nope", {}) == {}
    )  # no file: families fall back to kind
    v0 = _suite_families(w.led, "v0", {})
    assert v0["gemm_bf16.4096x4096x4096"] == "gemm_bf16.square"


def test_a_rank_interval_is_labelled_optimistic_wherever_it_is_printed():
    rows = []
    for j in range(9):
        m = 10.0 * 1.5**j
        rows.append(rec(j, family=f"fam{j % 6}", measured=m, point=m))
    rows += [
        rec(
            60 + j,
            kind="gemv",
            family=f"fam{j % 6}",
            measured=100.0,
            point=100.0,
        )
        for j in range(24)
    ]
    cells, dropped = score(rows)
    md, _ = render_report(cells, dropped, title="t")
    assert RANK_WILSON_NOTE == "Wilson over pairs, optimistic"
    table_rank = [x for x in md.splitlines() if "36 pairs" in x and x.startswith("|")]
    assert table_rank and all(RANK_WILSON_NOTE in x for x in table_rank)
    bar = next(x for x in md.splitlines() if "rank accuracy 100%" in x)
    assert "bar >= 80%: pass" in bar and RANK_WILSON_NOTE in bar


def test_the_report_command_passes_supply_limited_to_write_report(
    monkeypatch, tmp_path
):
    from chipcast import cli
    from chipcast import ledger as ledger_mod
    from chipcast import report as report_mod

    seen = {}

    class FakeLed:
        root = tmp_path

        def commit_and_push(self, msg):
            return "abc"

    monkeypatch.setattr(ledger_mod.Ledger, "open", classmethod(lambda c, r: FakeLed()))

    def fake_write(led, name, title, *, supply_limited=()):
        seen["supply_limited"] = tuple(supply_limited)
        return tmp_path / "reports" / f"{name}.md", tmp_path / "x.json"

    monkeypatch.setattr(report_mod, "write_report", fake_write)
    rc = cli.main(["report", "--name", "n", "--title", "t", "--supply-limited", "b300"])
    assert rc == 0 and seen["supply_limited"] == ("b300",)
