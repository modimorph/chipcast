"""Issue #63, freeze side: a pre-registered bar committed into the stamped freeze, no verdict."""

from __future__ import annotations

import datetime as dt
import json
import shlex

import pytest
from ledger_support import T0, World, no_socket, sh  # noqa: F401
from test_issue60_rescore import rescore

from chipcast import cli, loop, score
from chipcast.freeze import FreezeError, _previous_manifest_sha
from chipcast.ledger import LedgerError
from chipcast.prereg import (
    HEADER,
    LATER,
    BarError,
    bar_file,
    bar_path,
    load_bar,
    report_section,
)
from chipcast.report import build_report

BAR = json.loads(
    '{"metric": "mdape_pct", "comparison": "at_most", "threshold": 20.0, "suite": "v0", '
    '"predictor": "spec_roofline", "tier": "T1", "class": "transferable", "kind": "all", '
    '"instr_match": "differs", "slice": "out", "transfer_mode": "zero_shot", "min_n": 30, '
    '"min_families": 5}'
)


ODD = [("threshold", v) for v in (None, "20", float("nan"), -1.0, 1e300, True)] + [
    ("min_n", 29), ("min_families", 4), ("min_families", 5.0), ("metric", "mape"),
    ("comparison", "at_least"), ("predictor", "my_model"), ("extra", 1),
]  # fmt: skip


@pytest.mark.parametrize(("field", "value"), ODD)
def test_odd_field_values_are_refused_with_one_line(field, value):
    with pytest.raises(BarError, match=f"pre-registered bar refused: {field}"):
        load_bar({**BAR, field: value})
    assert (score.MIN_N, score.MIN_FAMILIES) == (30, 5)  # the bar's floors


def test_cli_freeze_refuses_a_bad_bar_before_the_ledger(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bad, broken = tmp_path / "bad.json", tmp_path / "broken.json"
    bad.write_text(json.dumps({**BAR, "threshold": None}))
    broken.write_text("{not json")
    for path, want in ((bad, "bar refused: threshold"), (broken, "cannot read")):
        assert cli.main(["freeze", "--chip", "h100_sxm", "--bar", str(path)]) == 1
        err = capsys.readouterr().err
        assert err.startswith("freeze: ") and want in err and "Traceback" not in err
    assert not (tmp_path / ".ledger").exists()


def test_bar_file_refuses_another_suite_or_an_empty_cell():
    p = World().preds()
    with pytest.raises(BarError, match="suite"):
        bar_file(p, {**BAR, "suite": "v1x"}, "v0")
    for over in ({"kind": "copy"}, {"predictor": "wave_scaling"}):
        with pytest.raises(BarError, match="falls in the bar's cell"):
            bar_file(p, {**BAR, **over}, "v0")


def test_tier_duplicate_keys_and_deep_nesting_are_refused_in_one_line(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    for chip, tier in (
        ("h100_sxm", "T2"),
        ("new_chip", "T1"),
    ):  # new_chip: no known tier
        with pytest.raises(BarError, match="falls in the bar's cell"):
            bar_file(World().preds(chip=chip), {**BAR, "tier": tier}, "v0")
    f = tmp_path / "b.json"
    deep, nl, dup = "[" * 100_000, r'{"x\nPASS\nx": 1}', '{"a": 1, "a": 2}'
    for text, want in ((dup, "duplicate key"), (deep, "too deep"), (nl, "PASS")):
        f.write_text(text)
        assert cli.main(["freeze", "--chip", "h100_sxm", "--bar", str(f)]) == 1
        err = capsys.readouterr().err
        assert want in err and "Traceback" not in err and len(err.splitlines()) == 1
    for args, want in ((["--suite", "v1x"], "v0 T1"), (["--chip", "b200"], "T2")):
        f.write_text(json.dumps(BAR))
        assert cli.main(["freeze", "--chip", "h100_sxm", *args, "--bar", str(f)]) == 1
        assert want in capsys.readouterr().err and not (tmp_path / ".ledger").exists()


def _slot(w: World, fid: str):
    m = json.loads(w.led.path("ledger", "manifests", f"{fid}.json").read_text())
    rel = bar_path(m["prev_manifest_sha256"], "h100_sxm")
    return m["git_parent"], rel, w.led.root / rel


def _world(monkeypatch) -> World:
    """freeze_chip runs at T0, T0 + 60 s, ... and predicts for the suite it is given."""
    w, real, times = World(), loop.freeze, iter(range(0, 1800, 60))
    (w.repo / "suites").mkdir()
    (w.repo / "suites" / "v1x.yaml").write_text("x\n")
    monkeypatch.setattr(loop, "predict", lambda *a, **k: (w.preds(suite=a[2]), []))

    def at(*a, **k):
        t = T0 + dt.timedelta(seconds=next(times))
        w.tsa.set_time(t)
        return real(*a, now=t, **k)

    monkeypatch.setattr(loop, "freeze", at)
    return w


def _freeze(w: World, bar=None, suite="v0") -> str:
    res = loop.freeze_chip(w.led, w.net, w.repo, "h100_sxm", suite, bar=bar)
    return res[0].freeze_id


def test_the_bar_is_in_the_stamped_commit_and_a_failed_freeze_takes_it_back(
    no_socket,  # noqa: F811
    monkeypatch,
):
    w = _world(monkeypatch)

    def failed_then(bar=None, suite="v0"):
        head, w.net.tsa_fails = w.led.head(), True
        with pytest.raises(FreezeError, match="no stamp"):
            loop.freeze_chip(w.led, w.net, w.repo, "h100_sxm", bar=BAR)
        assert w.led.head() == head and "bars" not in w.led.git("status", "-s")
        w.net.tsa_fails = False
        return _freeze(w, bar, suite)

    fid = failed_then()  # a retry without a bar has no bar
    assert not _slot(w, fid)[2].exists()
    fid = failed_then({**BAR, "threshold": 30.0})  # a retry with another bar
    parent, rel, f = _slot(w, fid)
    assert load_bar(json.loads(f.read_bytes())).threshold == 30.0
    assert sh(w.led.root, "git", "show", f"{parent}:{rel}") == f.read_text().strip()
    fid = failed_then(suite="v1x")  # another suite later: no bar
    assert not _slot(w, fid)[2].exists()
    md, js = build_report(w.led, "t")
    assert "PASS" not in md and len(js["preregistered_bars"]) == 3
    assert not {"PASS", "FAIL"} & {r["status"] for r in js["preregistered_bars"]}
    left = w.led.path(*bar_path(_previous_manifest_sha(w.led), "h100_sxm").split("/"))
    left.write_bytes(bar_file(w.preds(), BAR, "v0"))  # left by a killed process
    with pytest.raises(loop.LoopError, match="another bar holds"):
        loop.freeze_chip(w.led, w.net, w.repo, "h100_sxm")  # never inherited
    w.net.tsa_fails = True  # a slot file that was there before the freeze stays
    with pytest.raises(FreezeError, match="no stamp"):
        loop.freeze_chip(w.led, w.net, w.repo, "h100_sxm", bar=BAR)
    assert left.read_bytes() == bar_file(w.preds(), BAR, "v0")


def test_a_refused_bar_commit_leaves_the_ledger_as_it_was(no_socket, monkeypatch):  # noqa: F811
    w = _world(monkeypatch)
    (hook := w.repo / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\nexit 1\n")
    for bar in (BAR, {**BAR, "threshold": 30.0}, None):
        head = w.led.head()
        hook.chmod(0o755)
        with pytest.raises(LedgerError):
            loop.freeze_chip(w.led, w.net, w.repo, "h100_sxm", bar=BAR)
        assert w.led.head() == head and "bars" not in w.led.git("status", "-s")
        hook.chmod(0o644)  # off: a retry with the same bar, another bar, no bar
        assert _slot(w, _freeze(w, bar))[2].exists() == (bar is not None)
    (w.repo / ".git" / "info" / "exclude").write_text("ledger/bars/\n")
    with pytest.raises(loop.LoopError, match="was not committed"):
        _freeze(w, BAR)  # a bar git ignores is never frozen
    assert "bars" not in w.led.git("status", "-s", "--ignored")


def test_a_bar_commit_left_by_a_killed_freeze_names_its_undo(no_socket, monkeypatch):  # noqa: F811
    w = _world(monkeypatch)
    slot = w.led.path(*bar_path(_previous_manifest_sha(w.led), "h100_sxm").split("/"))
    slot.parent.mkdir(parents=True)
    slot.write_bytes(bar_file(w.preds(), BAR, "v0"))
    w.led.commit(f"bar: {slot.name} for v0 h100_sxm")  # then SIGKILL: no stamp, no undo
    undo = f"git -C {shlex.quote(str(w.led.root))} reset --keep HEAD~1"
    for bar in (None, {**BAR, "threshold": 30.0}):
        with pytest.raises(loop.LoopError) as e:
            _freeze(w, bar)
        assert "stopped before its stamp" in str(e.value) and undo in str(e.value)
    sh(w.led.root, "git", "reset", "--keep", "HEAD~1")
    assert not slot.exists() and not _slot(w, _freeze(w))[2].exists()


def test_the_section_lists_bar_files_and_checks_nothing(no_socket, monkeypatch):  # noqa: F811
    w = _world(monkeypatch)
    f1, f2, f3 = _freeze(w), _freeze(w, BAR), _freeze(w)
    _slot(w, f3)[2].write_bytes(bar_file(w.preds(), BAR, "v0"))
    w.led.commit_and_push("a bar after the freeze")
    rows = [f"- {f}: bar file {_slot(w, f)[1]} (not verified)" for f in (f2, f3)]
    want = ["## Pre-registered bars", "", HEADER, LATER, ""]
    assert report_section(w.led.root)[0] == [*want, f"- {f1}: no bar file", *rows, ""]
    assert "not checked" in HEADER  # no claim about when a file was committed


def test_rescore_of_a_report_from_before_the_section_keeps_its_status():
    (w := World()).freeze(T0)
    js = build_report(w.led, "t")[1]
    old = {k: v for k, v in js.items() if k != "preregistered_bars"}
    assert "preregistered_bars" in js and rescore.diff(old, js) == []
