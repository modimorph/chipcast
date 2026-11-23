"""Freeze-order guard (#48) with the attacks of the PR #58 reviews. Made-up ledgers and ids `zz.*`
(held out); real `v1y` rows meet only stubbed covers or a refusal, never a run."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import make_pred, measurement_dict
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast import freeze as freeze_mod
from chipcast import freeze_order as fo
from chipcast.loop import LoopError, store_run

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))
import common
import run_suite

pytestmark = pytest.mark.usefixtures("no_socket")
CHIP, A, B, C, V0 = "h100_sxm", "zz.gemm.a", "zz.gemm.b", "zz.gemm.c", "launch.empty"
LATER, S1 = T0 + dt.timedelta(hours=1), dt.timedelta(seconds=1)
ST = "2026-11-17T13:00:00Z"  # a run start one hour after the freeze
Y = common.load_suite(ROOT / "suites" / "v1y.yaml")
YID = Y[0]["workload_id"]


@pytest.fixture
def w(monkeypatch):
    rows = {**fo.truth()[0], **{i: {"workload_id": i} for i in (A, B, C)}}
    monkeypatch.setattr(fo, "truth", lambda: (rows, frozenset({A, B, C}), frozenset()))
    return World()


def fz(w, ids, at=T0, chip=CHIP):
    w.tsa.set_time(at)
    preds = [make_pred(suite="v0", workload_id=i, chip=chip) for i in ids]
    return freeze_mod.freeze(w.led, w.net, preds, "v0", chip, [], now=at).freeze_id


def chk(w, fid, ids, at=LATER):
    return fo.check(CHIP, fid, dict.fromkeys(ids, at), led=w.led)


def refuses(match, *a, **kw):
    with pytest.raises(fo.FreezeOrderError, match=match):
        chk(*a, **kw)


def test_truth_is_the_generator_and_the_bench_copy_agrees():
    rows, ids, ks = fo.truth()
    assert ids == {r["workload_id"] for r in Y} and len(ids) == 204
    assert common.HELD_KEYS == ks and len(ks) == 182
    for n in ("v0", "v1c", "v1x", "v1y"):  # held exactly in v1y, by id and by shape
        for r in common.load_suite(ROOT / "suites" / f"{n}.yaml"):
            assert r == rows[r["workload_id"]]  # the file row is the generator row
            assert fo.held(r) is common.held_out(r) is (n == "v1y")
            assert fo.held(dict(r, workload_id="new")) is (n == "v1y")
    for r in [r for r in Y if r["kind"] != "copy"]:  # m<->n transposes, a GEMV as n=1
        p = dict(r["params"], m=r["params"]["n"], n=r["params"]["m"])
        assert fo.held(t := dict(r, workload_id="t", kind="gemm", params=p))
        assert common.held_out(t)
    odd = [{}, {"kind": "gemm"}, {"kind": "copy", "params": []}, {"kind": "gemv"}]
    odd += [{"kind": "gemv", "params": {"n": "5120", "k": 5120.0}}, {"params": 1}]
    for r in odd:  # the bench copy agrees on unreadable rows too
        assert fo.held(dict(r, workload_id="x")) is common.held_out(r)


def test_pc4090_flat_copy_runs_v0_v1c_v1x_and_refuses_v1y(tmp_path, monkeypatch):
    """Review 2 H1: the exact `runners/pc4090.sh` layout (bench/*.py, suite and card flat).
    Reviews 1-2 H2, M1, M2: no file is read, so renamed and upper-case rows stay held."""
    no_cache = shutil.ignore_patterns("__pycache__")
    shutil.copytree(ROOT / "bench", tmp_path / "bench", ignore=no_cache)
    for f in [*(ROOT / "suites").glob("v*.yaml"), ROOT / "cards" / "rtx4090.yaml"]:
        shutil.copy(f, tmp_path)
    monkeypatch.delitem(sys.modules, "common")
    spec = importlib.util.spec_from_file_location("rs", tmp_path / "bench/run_suite.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "run", lambda args, ws: 42)  # never measure
    monkeypatch.setattr(fo, "open_ledger", lambda repo: int("never opened"))
    argv = ["--chip", "rtx4090", "--card", str(tmp_path / "rtx4090.yaml"), "--provider"]
    argv += ["pc4090", "--run-id", "R", "--freeze-id", "F", "--freeze-sha", "S"]
    new = [dict(r, workload_id="w" + r["workload_id"].replace(".", "-")) for r in Y]
    upper = [dict(r, workload_id=r["workload_id"].upper()) for r in Y]
    for pkg in (sys.modules["chipcast"], None):
        monkeypatch.setitem(sys.modules, "chipcast", pkg)
        for ws in (new, upper, [dict(Y[0], workload_id="b", params={"n": "x"})]):
            assert mod.freeze_order_guard(CHIP, "F", ws)  # a refusal
        for n in ("v0", "v1c", "v1x"):
            assert mod.main(["--suite", str(tmp_path / f"{n}.yaml"), *argv]) == 42
        for only in ([], ["--only", Y[7]["workload_id"]]):
            assert mod.main(["--suite", str(tmp_path / "v1y.yaml"), *only, *argv]) == 5


def test_run_side_checks_every_row_against_a_fresh_clock(monkeypatch):
    now, have = dt.datetime.now(dt.UTC), {r["workload_id"] for r in Y}
    monkeypatch.setattr(fo, "open_ledger", lambda repo: "led")
    for t in (now - S1, now + 60 * S1):
        for cover in (have, have - {Y[-1]["workload_id"]}):
            monkeypatch.setattr(fo, "frozen_cover", lambda *a, t=t, c=cover: (t, c))
            ok = t < now and cover == have
            assert (run_suite.freeze_order_guard(CHIP, "F", Y) is None) is ok
    for cid in (V0, YID):  # review 3 H1: every v1y row relabeled to a covered id
        monkeypatch.setattr(fo, "frozen_cover", lambda *a, c=cid: (now - S1, {c}))
        ws = [dict(r, workload_id=cid) for r in Y]
        assert "not its suite's row" in run_suite.freeze_order_guard(CHIP, "F", ws)


def test_cover_comes_from_the_named_verified_freeze(w):
    f1, f2 = fz(w, [A, B]), fz(w, [C], at=T0 + S1)
    assert chk(w, f1, [A, B]) == [A, B] and chk(w, f1, [A], at=T0 + S1) == [A]
    refuses("2 held-out", w, f2, [A, B])  # another freeze of the chip is no cover
    for at in (T0, T0 - S1):
        refuses("not before", w, f1, [A], at=at)
    for bad in ("v0.h100_sxm.1", "", "x.h100_sxm.a/../b", fz(w, [A], chip="rtx4090")):
        refuses("unusable", w, bad, [A])
    with pytest.raises(ValueError, match="not a freeze id"):
        fo.frozen_cover(w.led, CHIP, "x.h100_sxm.a/../b")
    for p in w.led.path("ledger", "predictions").glob("*/*.json"):
        p.write_bytes(p.read_bytes() + b" ")  # tampered prediction files
    refuses("unusable", w, f1, [A])


def git(*a):  # with an identity: CI has none for `commit-tree`
    me = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    return subprocess.run(["git", *me, *a], capture_output=True, text=True, check=False)


def test_origin_decides_local_only_refused_moved_origin_fetched(w):
    origin = w.led.git("remote", "get-url", "origin")
    before = w.led.git("ls-remote", "origin", "refs/heads/ledger").split()[0]
    f, head = fz(w, [A]), w.led.head()
    git("-C", origin, "update-ref", "refs/heads/ledger", before)
    refuses("not on origin", w, f, [A])
    new = git("-C", origin, "commit-tree", f"{head}^{{tree}}", "-p", head, "-m", "x")
    git("-C", origin, "update-ref", "refs/heads/ledger", new.stdout.strip())
    assert chk(w, f, [A]) == [A]  # origin moved on: the guard fetches before it checks


def test_a_refusal_creates_no_worktree_or_branch(w, monkeypatch):
    fresh = w.repo.parent / "fresh"
    git("clone", "-q", str(w.remote), str(fresh))
    monkeypatch.setattr(fo, "REPO", fresh)
    with pytest.raises(fo.FreezeOrderError, match="no ledger worktree"):
        fo.check(CHIP, "F", {A: LATER})
    assert len(git("-C", fresh, "worktree", "list").stdout.splitlines()) == 1
    assert git("-C", fresh, "rev-parse", "--verify", "-q", "ledger").returncode == 1


def test_store_run_refuses_uncovered_early_odd_mixed_and_lookalike_lines(w, tmp_path):
    f, other = fz(w, [A]), fz(w, [B], at=T0 + S1)
    w.tsa.set_time(LATER + dt.timedelta(hours=2))
    now = dt.datetime.now(dt.UTC)
    head, (fut, soon) = w.led.head(), (f"{now + d * S1:{fo.STAMP}}" for d in (360, 240))

    def m(**kw):
        late = {"workload_id": A, "freeze_id": f, "start_utc_self": ST}
        return json.dumps(measurement_dict(**{**late, **kw}))

    def store(*lines):
        p = tmp_path / f"m{len(list(tmp_path.iterdir()))}.jsonl"
        p.write_text("".join(x + "\n" for x in lines))
        return store_run(w.led, w.net, CHIP, "r", p)

    slips = [YID[:-1], YID[3:], YID.upper(), YID.replace("x", " x"), "\uff56" + YID[1:]]
    slips += [YID.replace("_", "-", 1), YID.replace("x", "\u0445")]
    slips.append(YID[:3] + "\u200b" + YID[3:])
    no_f = {"freeze_id": None}  # with a known id, a look-alike refuses even here
    cases = [
        ([m(freeze_id=other)], "1 held-out"),  # the line names another freeze
        ([m(start_utc_self="2026-11-17T11:00:00Z")], "not before"),
        ([m(), m(start_utc_self="2026-11-17T11:59:59Z")], "not before"),
        ([m(start_utc_self=fut)], "future"),
        ([m(start_utc_self="no start")], "future"),
        ([m(), m(workload_id=B, start_utc_self=fut)], "future"),  # max, not min
        ([m(), m(workload_id=V0, freeze_id=other)], "unusable"),
        ([m(workload_id=V0, **no_f), m(workload_id=A + "x", **no_f)], "suite"),
        ([m(), '{"workload_id": "zz.gemm.a", "value":'], "unreadable"),
    ]
    for lines, msg in cases + [([m(workload_id=s)], "in no suite") for s in slips]:
        with pytest.raises(LoopError, match=msg):
            store(*lines)
    assert w.led.head() == head  # nothing stored
    store(m(), m(start_utc_self=soon))
    assert w.led.path("ledger", "measurements", CHIP, "r.jsonl").is_file()
