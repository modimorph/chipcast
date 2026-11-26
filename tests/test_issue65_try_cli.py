"""`chipcast try` part B1 (issue #65): the read-only command, its errors and its output. Temp dirs only."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_issue65_try import gaming, half, mk, times

from chipcast import cli
from chipcast import try_loop as tl
from chipcast.freeze_order import truth

real_predict_fn, real_provenance = tl.predict_fn, tl.provenance


@pytest.fixture
def go(tmp_path, monkeypatch):
    """The module entry on synthetic data. The repo, its ledger checkout and its research folder are temp dirs."""

    def run(*a):
        return tl.main(
            ["--candidate", "wave_scaling", "--ledger-root", str(run.led), *a]
        )

    def load(led, ids):
        run.loads += 1
        return run.rows

    repo = tmp_path / "repo"
    run.led, run.loads, run.rows = repo / ".ledger", 0, mk(12)
    (run.led / "ledger").mkdir(parents=True)
    (repo / "research").mkdir()
    monkeypatch.setattr(tl, "REPO", repo)
    monkeypatch.setattr(tl, "load_rows", load)
    monkeypatch.setattr(
        tl, "predict_fn", lambda n, *a: times(0.7 if n == "spec_roofline" else 0.9)
    )
    monkeypatch.setattr(tl, "provenance", lambda led: ("ledger: -", "ledger", ""))
    return run


def fails(go, capsys, *a):
    """Exit 2, nothing on stdout, exactly one line on stderr; returns that line."""
    assert go(*a) == 2
    cap = capsys.readouterr()
    assert cap.out == "" and len(cap.err.splitlines()) == 1
    assert "Traceback" not in cap.err and cap.err.startswith("chipcast try: ")
    return cap.err


def test_output_carries_the_chip_scope_and_the_assumptions(go, capsys):
    assert go() == 0
    out = capsys.readouterr().out
    assert "chip scope all chips in the id list" in out  # an unscoped run says so
    assert "exchangeability under sign flip of family medians is assumed" in out
    assert (
        "not a held-out result" in out and "VERDICT: IMPROVED (chips h100_sxm;" in out
    )
    assert go("--chip", "h100_sxm") == 0
    assert "chip scope h100_sxm\n" in capsys.readouterr().out


def test_incomparable_through_the_command_withholds_the_numbers(
    go, monkeypatch, capsys
):
    rows, base, full = gaming()
    go.rows = rows
    monkeypatch.setattr(
        tl, "predict_fn", lambda n, *a: base if n == "spec_roofline" else half(full)
    )
    assert go() == 3
    out = capsys.readouterr().out
    assert (
        "VERDICT: INCOMPARABLE" in out
        and "effect: withheld" in out
        and "effect +" not in out
    )


def test_chip_without_rows_zero_pairs_and_unknown_predictor(go, monkeypatch, capsys):
    assert "no settled rows on chip 'zz'" in fails(go, capsys, "--chip", "zz")
    monkeypatch.setattr(
        tl,
        "predict_fn",
        lambda n, *a: times(0.7) if n == "spec_roofline" else (lambda r: None),
    )
    err = fails(go, capsys)
    assert "no pairs" in err and not any(
        v in err
        for v in ("IMPROVED", "NOT SHOWN", "REGRESSED", "INSUFFICIENT", "INCOMPARABLE")
    )
    monkeypatch.setattr(tl, "predict_fn", real_predict_fn)
    assert "unknown predictor 'nope'" in fails(go, capsys, "--baseline", "nope")


def test_held_out_decision_precedes_the_ledger(go, tmp_path, monkeypatch, capsys):
    f, touched = tmp_path / "ids.txt", []
    f.write_text(min(truth()[1]) + "\n")
    monkeypatch.setattr(
        "chipcast.ledger.Ledger.__init__", lambda *a, **k: touched.append(a)
    )
    assert "held out" in fails(go, capsys, "--ids", str(f)) and not touched


def test_default_root_is_the_repo_checkout_and_no_worktree_is_ever_opened(
    go, monkeypatch, capsys
):
    monkeypatch.setattr(
        "chipcast.ledger.Ledger.open",
        lambda *a, **k: pytest.fail("can create a worktree"),
    )
    assert tl.main(["--candidate", "wave_scaling"]) == 0
    assert "VERDICT: IMPROVED" in capsys.readouterr().out
    (go.led / "ledger").rmdir()
    assert tl.main(["--candidate", "wave_scaling"]) == 2
    err = capsys.readouterr().err
    assert (
        len(err.splitlines()) == 1 and "pass --ledger-root DIR" in err and go.loads == 1
    )


def test_the_cli_command_runs_the_same_entry(go, capsys):
    assert (
        cli.main(["try", "--candidate", "wave_scaling", "--ledger-root", str(go.led)])
        == 0
    )
    assert "VERDICT: IMPROVED" in capsys.readouterr().out
    assert cli.main(["try"]) == 2 and len(capsys.readouterr().err.splitlines()) == 1


def git(cwd, *a):
    p = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True)
    return p.stdout.strip()


REF = "refs/remotes/origin/ledger"


def put(root, name, text="y\n"):
    (root / "ledger" / name).write_text(text)


@pytest.fixture
def real(go, tmp_path, monkeypatch):
    """A real checkout on branch `ledger` with one committed file under ledger/, as the ledger root."""
    root = go.led = tmp_path / "led"
    (root / "ledger").mkdir(parents=True)
    put(root, "m.jsonl", "x\n")
    git(root, "init", "-q", "-b", "ledger")
    for kv in ("user.name t", "user.email t@t", "commit.gpgsign false"):
        git(root, "config", *kv.split())
    git(root, "add", ".")
    git(root, "commit", "-qm", "m")
    git(root, "update-ref", REF, "HEAD")  # the remote-tracking ref a clone has
    monkeypatch.setattr(tl, "provenance", real_provenance)
    return root


def test_clean_ledger_checkout_prints_provenance_before_the_verdict(go, real, capsys):
    assert go() == 0
    out, sha = capsys.readouterr().out, git(real, "rev-parse", "HEAD")
    line = f"ledger: {real} @ {sha} (branch ledger; origin/ledger (local ref, not fetched): ahead 0, behind 0)"
    assert line in out and out.index(line) < out.index("VERDICT: IMPROVED")
    assert f"; ledger {sha[:12]}, branch ledger)" in out.splitlines()[-1]
    assert "dirty" not in out


DIRTY = ("dirty (branch ledger", "uncommitted or untracked changes under ledger/")
NOGIT = ("(not a git checkout, commit not determined)", "not a git checkout")
BRANCH = ("(branch feature;", "is on 'feature'")
UNREAD = ("status unreadable (", "git status failed")
C = ("commit", "-q", "--allow-empty", "-m", "2")
BEHIND = [C, ("update-ref", REF, "HEAD"), ("reset", "-q", "--hard", "HEAD~1")]
AHEAD = ("ahead 1, behind 0", "1 local commits not on origin/ledger")
DIVERGED = ("ahead 1, behind 1", AHEAD[1])  # HEAD is not an ancestor of the ref
NOREF = (
    "no origin/ledger ref)",
    "no origin/ledger ref: source not shown to be the ledger",
)
NEWEST = ("ahead 0, behind 1: not the newest ledger", "behind 1: not the newest ledger")
TAG = (
    "tag",
    "origin/ledger",
    "HEAD",
)  # a tag called origin/ledger is not the remote ref
DROP = ("update-ref", "-d", REF)


def steps(*args):
    return lambda r: [git(r, *a) for a in args]


# (edit, exit code, text on the provenance line, reason text)
CASES = [
    (lambda r: put(r, "m.jsonl", "tampered\n"), 5, *DIRTY),
    (lambda r: put(r, "extra.jsonl"), 5, *DIRTY),
    (lambda r: git(r, "checkout", "-q", "-b", "feature"), 5, *BRANCH),
    (lambda r: shutil.rmtree(r / ".git"), 5, *NOGIT),
    (lambda r: (r / "in/ledger").mkdir(parents=True) or r / "in", 5, *NOGIT),
    (lambda r: (r / ".git/index").write_text("junk"), 5, *UNREAD),
    (steps(C), 5, *AHEAD),
    (steps(C, TAG), 5, *AHEAD),
    (steps(*BEHIND, C[:-1] + ("3",)), 5, *DIVERGED),
    (steps(DROP), 5, *NOREF),
    (steps(*BEHIND), 0, *NEWEST),
]


@pytest.mark.parametrize("edit, rc, line, why", CASES)
def test_a_verdict_word_needs_committed_data_the_remote_ref_has(
    go, real, capsys, edit, rc, line, why
):
    moved = edit(real)
    go.led = moved if isinstance(moved, Path) else real
    assert go() == rc  # the numbers stay, the verdict word goes
    out = capsys.readouterr().out
    assert "effect +" in out and (rc == 0) == ("VERDICT: IMPROVED" in out)
    assert ("VERDICT: UNVERIFIED SOURCE (" in out) == bool(rc)
    assert (rc == 0) or "IMPROVED" not in out and "REGRESSED" not in out
    assert line in out and why in out and "ledger" in out.splitlines()[-1]
    nr = "\nnot a result: the data read is not shown to be the committed ledger"
    assert (rc == 0) != (nr in out)


def test_provenance_reads_git_without_writing(go, real, capsys):
    """A stale stat entry makes a plain `git status` rewrite the index."""
    os.utime(real / "ledger/m.jsonl", ns=(1, 1))
    snap = lambda: [p.stat().st_mtime_ns for p in real.rglob("*")]
    before = snap()
    assert go() == 0 and snap() == before


def test_exit_codes_and_the_help_text_that_states_them(go, capsys):
    go.rows = mk(3)  # too few families
    assert go() == 4
    out = capsys.readouterr().out
    assert "VERDICT: INSUFFICIENT" in out and "smallest two-sided p" not in out
    assert "p is" not in out and "0.25" not in out  # no p bound for a non-result
    with pytest.raises(SystemExit):
        tl.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert all(f"exit {n}" in text for n in (0, 2, 3, 4, 5))
    assert "UNVERIFIED SOURCE" in text and "never fetched" in text
    assert (
        "--no-optional-locks" in text and "v1x workloads cannot be compared yet" in text
    )
