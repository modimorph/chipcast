"""Issue #7 (review S9 P2-11, P2-12, v3 section 5.4): spend gate, v0.1 window, spend and score."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from ledger_support import T0, World, no_socket  # noqa: F401
from test_spend import (
    B200,
    BIG,
    BUDGET,
    H100,
    NOW,
    ROOT,
    ROUTES,
    Q,
    _launch_args,
    _modal_app_module,
    _spent,
    req,
)

from chipcast import spend as spend_mod
from chipcast.cli import main as cli_main
from chipcast.report import render_report, write_report
from chipcast.settle import settle_run
from chipcast.spend import (
    SpendRefused,
    authorize,
    check,
    load_budget,
    owner_approved,
    record_spend,
    render_spend,
    require_chip_in_question,
    summarize,
)

pytestmark = pytest.mark.usefixtures("no_socket")


# ------------------------------------------------------------------ v0.1 window (P2-12)


def test_the_v0_1_cap_has_no_end_by_default_and_ends_on_the_day_set():
    w = World()
    _spent(
        w, "old", 4.5, NOW - dt.timedelta(days=3)
    )  # rented, runpod: 4.5 of the 5 used
    with pytest.raises(SpendRefused, match="v0.1 cap"):
        check(w.led, req(), H100, BUDGET, NOW)  # no end date: still blocks
    last_day = dataclasses.replace(BUDGET, v0_1_until=NOW.date())
    with pytest.raises(SpendRefused, match="v0.1 cap"):
        check(w.led, req(), H100, last_day, NOW)  # the day itself still counts
    past = dataclasses.replace(BUDGET, v0_1_until=NOW.date() - dt.timedelta(days=1))
    assert check(w.led, req(), H100, past, NOW) == pytest.approx(1.711667, abs=1e-6)


def test_after_the_v0_1_window_the_month_cap_still_blocks():
    w = World()
    _spent(w, "old", 4.5, NOW - dt.timedelta(days=3))
    past = dataclasses.replace(
        BUDGET,
        v0_1_until=NOW.date() - dt.timedelta(days=1),
        month_cap_usd=5.0,
    )
    with pytest.raises(SpendRefused, match="month cap"):
        check(w.led, req(), H100, past, NOW)  # 4.5 + 1.71 > 5


def test_load_budget_reads_v0_1_until_as_a_date_or_null(tmp_path):
    src = yaml.safe_load((ROOT / "config" / "budget.yaml").read_text())
    p = tmp_path / "b.yaml"
    p.write_text(yaml.safe_dump({**src, "v0_1_until": "2026-12-31"}))
    assert load_budget(p).v0_1_until == dt.date(2026, 12, 31)
    p.write_text(yaml.safe_dump({k: v for k, v in src.items() if k != "v0_1_until"}))
    assert load_budget(p).v0_1_until is None
    assert BUDGET.v0_1_until is None  # the shipped file keeps the cap all-time


# ------------------------------------------------------------------ the launch gate (P2-11)


def _gate():
    return SimpleNamespace(
        freeze_id="v0.h100_sxm.20261120T110000",
        app_name="chipcast-0123456789abcdef",
        freeze_sha="a" * 40,
    )


def test_a_question_without_the_chip_is_refused_by_the_launch_path(capsys):
    w = World()
    mod = _modal_app_module()
    rc = mod.launch(
        _launch_args(w, question="a" * 25), H100, ROUTES, _gate()
    )  # 25 characters, names nothing
    err = capsys.readouterr().err
    assert rc == 3 and "must name the chip" in err
    assert not w.led.path("ledger", "runs.jsonl").exists()
    # the id and the device name both count; so does any case
    for q in ("settle on H100: the 4090 has no wgmma", "need h100_SXM for wgmma"):
        rc = mod.launch(_launch_args(w, question=q), H100, ROUTES, _gate())
        assert rc == 0
        assert "not launched" in capsys.readouterr().out


def test_require_chip_in_question_names_the_accepted_spellings():
    r = req(question="x" * 30)
    with pytest.raises(SpendRefused, match="'h100_sxm' or 'h100'"):
        require_chip_in_question(r, H100)
    with pytest.raises(SpendRefused, match="'b200'"):
        require_chip_in_question(req(chip="b200", question=Q), B200)  # Q names h100


def _owner_root(tmp_path: Path, **budget_over) -> Path:
    """A root with its own config/budget.yaml (caps out of the way except the month cap)."""
    cfg = tmp_path / "config"
    cfg.mkdir()
    src = yaml.safe_load((ROOT / "config" / "budget.yaml").read_text())
    src.update({"v0_1_cap_usd": 10_000, "day_cap_usd": 10_000, **budget_over})
    (cfg / "budget.yaml").write_text(yaml.safe_dump(src))
    return tmp_path


def _near_alert_world(usd: float = 399.0) -> World:
    w = World()
    now = dt.datetime.now(dt.UTC)
    _spent(w, "big", usd, now.replace(day=1, hour=0, minute=1, second=0, microsecond=0))
    return w  # 399 + 1.71 reaches 80% of the 500 month cap


def test_the_owner_ok_flag_alone_no_longer_lifts_the_80_percent_stop(tmp_path, capsys):
    w = _near_alert_world()
    mod = _modal_app_module()
    mod.ROOT = _owner_root(tmp_path)
    args = _launch_args(w, question=Q, owner_ok=True)
    rc = mod.launch(args, H100, ROUTES, _gate())
    err = capsys.readouterr().err
    assert rc == 3 and "stop and ask the owner" in err and "does not lift" in err


def test_the_owner_file_with_the_run_id_lifts_the_stop_and_no_other_line_does(
    tmp_path, capsys
):
    w = _near_alert_world()
    mod = _modal_app_module()
    root = _owner_root(tmp_path)
    mod.ROOT = root
    ok = root / "config" / "spend_ok.txt"
    ok.write_text("# the owner writes run ids here\nother-run\nr90 extra\n")
    assert mod.launch(_launch_args(w, question=Q), H100, ROUTES, _gate()) == 3
    capsys.readouterr()
    ok.write_text("# comment\nr9  # approved by hand\n")
    assert owner_approved(root, "r9") and not owner_approved(root, "r1")
    rc = mod.launch(_launch_args(w, question=Q), H100, ROUTES, _gate())
    assert rc == 0 and "not launched" in capsys.readouterr().out


def test_two_concurrent_authorizations_cannot_both_pass(monkeypatch):
    w = World()
    tight = dataclasses.replace(
        BUDGET, v0_1_cap_usd=2.0
    )  # room for one 1.71 run, not two
    real_check = spend_mod.check

    def slow_check(*a, **k):
        out = real_check(*a, **k)
        time.sleep(0.4)  # widen the window between check and append
        return out

    monkeypatch.setattr(spend_mod, "check", slow_check)
    results: dict[str, object] = {}

    def run(rid: str) -> None:
        try:
            results[rid] = authorize(w.led, req(run_id=rid), H100, tight, NOW)
        except SpendRefused as e:
            results[rid] = e

    threads = [threading.Thread(target=run, args=(r,)) for r in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    passed = [r for r, v in results.items() if isinstance(v, dict)]
    refused = [r for r, v in results.items() if isinstance(v, SpendRefused)]
    assert len(passed) == 1 and len(refused) == 1, results
    lines = w.led.path("ledger", "runs.jsonl").read_text().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["run_id"] == passed[0]


# ------------------------------------------------------------------ chipcast spend and score


def _spend_world() -> World:
    w = World()
    authorize(w.led, req(run_id="r1"), H100, BUDGET, NOW)
    authorize(w.led, req(run_id="r2"), H100, BUDGET, NOW)
    record_spend(w.led, "r1", 1.0, NOW + dt.timedelta(hours=1), "bill")
    return w


def test_spend_summary_matches_the_ledger_files():
    w = _spend_world()
    s = summarize(w.led, BUDGET, NOW + dt.timedelta(hours=2))
    est = 1200 / 3600 * 3.95 * 1.3
    assert s["month"] == "2026-11"
    assert s["month_usd"] == pytest.approx(1.0 + est, abs=1e-5)
    assert s["month_billed_usd"] == 1.0
    assert s["month_open_estimate_usd"] == pytest.approx(est, abs=1e-5)
    assert [e["run_id"] for e in s["open_runs"]] == ["r2"]
    assert s["month_remaining_usd"] == pytest.approx(500 - 1.0 - est, abs=1e-5)
    assert s["v0_1_remaining_usd"] == pytest.approx(5 - 1.0 - est, abs=1e-5)
    # the same numbers, read straight from the files
    rows = [
        json.loads(x)
        for x in w.led.path("ledger", "spend.jsonl").read_text().splitlines()
    ]
    runs = [
        json.loads(x)
        for x in w.led.path("ledger", "runs.jsonl").read_text().splitlines()
    ]
    assert rows[0]["usd"] == 1.0 and runs[1]["est_usd"] == pytest.approx(est, abs=1e-5)
    assert s["month_usd"] == pytest.approx(
        sum(r["usd"] for r in rows) + runs[1]["est_usd"], abs=1e-5
    )
    assert summarize(w.led, BUDGET, NOW, "2026-10")["month_usd"] == 0.0


def test_spend_summary_marks_the_alert_and_a_closed_v0_1_window():
    w = _near_alert_world(401.0)
    now = dt.datetime.now(dt.UTC)
    past = dataclasses.replace(BIG, v0_1_until=now.date() - dt.timedelta(days=1))
    s = summarize(w.led, past, now)
    assert s["alert_reached"] is True and s["v0_1_in_force"] is False
    text = "\n".join(render_spend(s))
    assert "not in force since" in text and "alert:" in text


def test_the_spend_command_prints_month_total_open_runs_and_remaining_cap(
    monkeypatch, capsys
):
    w = _spend_world()
    monkeypatch.chdir(w.repo)
    rc = cli_main(
        [
            "spend",
            "--budget",
            str(ROOT / "config" / "budget.yaml"),
            "--as-of",
            "2026-11-20T14:00:00+00:00",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "spend 2026-11" in out
    assert "month total: $2.71 (billed $1.00, open estimates $1.71)" in out
    assert "remaining $497.29" in out
    assert "open runs: 1" in out and "  r2 h100_sxm est $1.71" in out
    assert "v0.1 cap: rented total $2.71 of $5.00, remaining $2.29 (no end date)" in out
    assert "r1 h100_sxm est $1.71 billed $1.00" in out


def test_the_spend_command_needs_a_budget_file(monkeypatch, capsys):
    w = World()
    monkeypatch.chdir(w.repo)  # a temp repo without config/budget.yaml
    assert cli_main(["spend"]) == 1
    assert "no budget file" in capsys.readouterr().err


def test_the_report_has_a_spent_vs_needed_section_when_the_repo_has_a_budget():
    w = _spend_world()
    (w.repo / "config").mkdir(exist_ok=True)
    shutil.copy(ROOT / "config" / "budget.yaml", w.repo / "config" / "budget.yaml")
    now = NOW + dt.timedelta(hours=2)
    mp, jp = write_report(w.led, "t", "t", now=now)
    md = mp.read_text()
    sec = md.split("## Spend: spent vs needed")[1].split("\n## ")[0]
    assert "Unspent money is not a target" in sec
    assert "| r1 | h100_sxm | " in sec and "| $1.00 |" in sec
    assert "| r2 | h100_sxm | " in sec and "open (not billed yet)" in sec
    assert "spent vs cap" not in md
    assert json.loads(jp.read_text())["spend"]["month_billed_usd"] == 1.0


def test_a_report_without_a_spend_summary_has_no_spend_section():
    md, js = render_report([], {}, title="t")
    assert "## Spend" not in md and "spend" not in js


def test_the_score_command_prints_the_report_and_writes_nothing(monkeypatch, capsys):
    w = World()
    fr = w.freeze(T0)
    w.measure(
        fr,
        provider_start=T0 + dt.timedelta(seconds=120),
        end=T0 + dt.timedelta(seconds=600),
    )
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    head = w.led.head()
    monkeypatch.chdir(w.repo)
    assert cli_main(["score", "--title", "dry view"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# dry view") and "## T1 Hopper" in out
    assert not w.led.path("reports").exists()  # nothing written
    assert w.led.head() == head  # nothing committed


def test_the_commands_are_listed_in_help(capsys):
    with pytest.raises(SystemExit):
        cli_main(["--help"])
    out = capsys.readouterr().out
    assert "score" in out and "spend" in out


def test_the_owner_file_is_a_protected_path():
    listed = (ROOT / "gates" / "protected_paths.txt").read_text().splitlines()
    assert "config/spend_ok.txt" in listed
