"""Issue #33: one-line CLI errors, `verify`, the modal import order, RENTED, dedupe usage, approval.yml."""

from __future__ import annotations

import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from ledger_support import T0, World, no_socket  # noqa: F401
from test_spend import H100, ROUTES, Q, _launch_args, _modal_app_module

from chipcast import cli, runner_gate, settle

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "chipcast.cli", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def one_line_error(p: subprocess.CompletedProcess) -> str:
    assert p.returncode == 1, (p.returncode, p.stderr)
    assert "Traceback" not in p.stdout + p.stderr
    lines = p.stderr.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("error: "), p.stderr
    return lines[0]


# ------------------------------------------------------------------ one-line errors


def test_an_unknown_chip_gives_one_line_not_a_traceback():
    msg = one_line_error(run_cli("predict", "--chip", "nochip"))
    assert "nochip" in msg and "cards" in msg


def test_a_missing_measurement_file_gives_one_line_not_a_traceback(tmp_path):
    missing = tmp_path / "gone.jsonl"
    msg = one_line_error(
        run_cli(
            "store-run", "--chip", "rtx4090", "--run-id", "x", "--file", str(missing)
        )
    )
    assert "gone.jsonl" in msg


def test_a_missing_card_file_for_card_update_gives_one_line(tmp_path):
    (tmp_path / "m.jsonl").write_text("")
    msg = one_line_error(
        run_cli(
            "card", "update", "nochip", "--from", str(tmp_path / "m.jsonl"),
            "--run-id", "r", "--source", "s", "--cards-dir", str(tmp_path),
        )
    )  # fmt: skip
    assert "nochip" in msg


def test_a_ledger_refusal_is_one_line_and_a_bug_keeps_its_traceback(
    monkeypatch, capsys
):
    from chipcast.ledger import LedgerError

    def refuse(args):
        raise LedgerError("no ledger remote")

    def bug(args):
        raise ZeroDivisionError("a real bug")

    monkeypatch.setattr(cli, "cmd_settle", refuse)
    assert cli.main(["settle", "--freeze-id", "f", "--run-id", "r"]) == 1
    err = capsys.readouterr().err
    assert err == "error: no ledger remote\n"
    monkeypatch.setattr(cli, "cmd_settle", bug)
    with pytest.raises(ZeroDivisionError):
        cli.main(["settle", "--freeze-id", "f", "--run-id", "r"])


# ------------------------------------------------------------------ verify


def test_verify_without_a_ledger_checkout_says_so_in_one_line(tmp_path):
    msg = one_line_error(run_cli("verify", "--root", str(tmp_path / "nope")))
    assert "no ledger checkout" in msg


def test_verify_runs_check_ledger_on_a_checkout(tmp_path):
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / ".keep").write_text("")
    p = run_cli("verify", "--root", str(tmp_path))
    assert p.returncode == 0 and "OK   check_ledger" in p.stdout, p.stdout + p.stderr


def test_verify_fails_on_a_broken_chain(tmp_path):
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / "settled.jsonl").write_text(
        '{"freeze_id": "f", "prev_sha256": "0", "sha256": "0", "run_id": "r", "pred_id": "p"}\n'
    )
    p = run_cli("verify", "--root", str(tmp_path))
    assert p.returncode == 1 and "FAIL check_ledger" in p.stdout


# ------------------------------------------------------------------ modal import order


def test_launch_does_not_book_a_run_when_modal_cannot_import(monkeypatch, capsys):
    w = World()
    mod = _modal_app_module()
    monkeypatch.setitem(sys.modules, "modal", None)  # `import modal` raises ImportError
    gate = type(
        "G",
        (),
        {
            "freeze_id": "v0.h100_sxm.20261120T110000",
            "app_name": "chipcast-0123456789abcdef",
            "freeze_sha": "a" * 40,
        },
    )()
    rc = mod.launch(_launch_args(w, question=Q, yes_spend=True), H100, ROUTES, gate)
    assert rc == 4
    assert "nothing was booked" in capsys.readouterr().err
    assert not w.led.path(
        "ledger", "runs.jsonl"
    ).exists()  # no open run at its estimate


# ------------------------------------------------------------------ RENTED


def test_settle_and_the_runner_gate_share_one_rented_list():
    assert settle.RENTED == runner_gate.RENTED_PROVIDERS
    assert {"modal", "runpod", "vast", "lambda", "lium"} <= settle.RENTED


@pytest.mark.parametrize("provider", sorted(runner_gate.RENTED_PROVIDERS - {"modal"}))
def test_every_rented_provider_settles_like_modal_without_a_provider_time(provider):
    w = World()
    fr = w.freeze(T0)
    w.measure(
        fr,
        provider_start=None,
        end=T0 + dt.timedelta(seconds=600),
        provider=provider,
    )  # honest: declares order_witness=self
    (res,) = settle.settle_run(w.led, fr.freeze_id, "run-001")
    order = next(c for c in res.checks if c.name == "order")
    assert order.ok and res.order_witness == "self"
    assert "not eligible for go-bar item 1" in order.detail


# ------------------------------------------------------------------ dedupe usage


def _dedupe_usage_line() -> str:
    src = (ROOT / ".claude/skills/chipcast-reinforce/scripts/dedupe.py").read_text(
        encoding="utf-8"
    )
    (line,) = [ln for ln in src.splitlines() if ln.startswith("Usage:")]
    return line


def test_dedupe_help_shows_the_docstring_usage_and_every_option():
    script = ROOT / ".claude/skills/chipcast-reinforce/scripts/dedupe.py"
    p = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    usage = _dedupe_usage_line()
    assert usage in p.stdout  # --help prints the docstring itself
    assert "KEY" not in usage
    flags = set(re.findall(r"--[a-z-]+", p.stdout)) - {"--help"}
    assert flags and all(f in usage for f in flags), (flags, usage)
    assert usage.startswith("Usage: dedupe.py URL...")


def test_dedupe_docstring_names_the_test_file_that_exists():
    src = (ROOT / ".claude/skills/chipcast-reinforce/scripts/dedupe.py").read_text()
    for name in re.findall(r"tests/(test_\w+\.py)", src):
        assert (ROOT / "tests" / name).is_file(), name


# ------------------------------------------------------------------ approval.yml


def _approval_if() -> str:
    wf = yaml.safe_load((ROOT / ".github/workflows/approval.yml").read_text())
    return wf["jobs"]["post-approval-status"]["if"]


def _evaluates(
    expr: str, *, event: str, pr: bool, body: str = "", old: str = ""
) -> bool:
    """Evaluate the small GitHub expression grammar the workflow uses (no other syntax)."""

    def starts(value: str, prefix: str) -> bool:
        return value.lower().startswith(prefix.lower())  # GitHub compares ignoring case

    py = re.sub(r"startsWith\((github\.[\w.]+), '([^']*)'\)", r"starts(\1, '\2')", expr)
    py = py.replace("||", " or ").replace("&&", " and ")
    ctx = {
        "github.event_name": event,
        "github.event.issue.pull_request": pr,
        "github.event.comment.body": body,
        "github.event.changes.body.from": old,
    }
    for k in sorted(ctx, key=len, reverse=True):
        py = py.replace(k, f"ctx[{k!r}]")
    assert not re.search(r"[A-Za-z_]\w*\.\w", re.sub(r"ctx\['[^']*'\]", "", py)), py
    return bool(eval(py, {"ctx": ctx, "starts": starts}))


def test_a_plain_issue_comment_starts_no_approval_job():
    e = _approval_if()
    for body in ("/approve " + "a" * 40, "looks good", ""):
        assert not _evaluates(e, event="issue_comment", pr=False, body=body)


def test_a_pull_request_comment_starts_the_job_only_for_approve():
    e = _approval_if()
    sha = "/approve " + "a" * 40
    assert _evaluates(e, event="issue_comment", pr=True, body=sha)
    assert not _evaluates(
        e, event="issue_comment", pr=True, body="thanks, merging soon"
    )
    # a withdrawn approval must still re-run the check: edited away, or deleted
    assert _evaluates(e, event="issue_comment", pr=True, body="never mind", old=sha)
    assert _evaluates(
        e, event="issue_comment", pr=True, body=sha
    )  # deleted carries the body


def test_the_pull_request_trigger_and_the_security_shape_are_unchanged():
    text = (ROOT / ".github/workflows/approval.yml").read_text()
    wf = yaml.safe_load(text)
    on = wf.get("on", wf.get(True))
    assert set(on) == {"issue_comment", "pull_request"}
    assert set(on["pull_request"]["types"]) == {
        "opened",
        "synchronize",
        "reopened",
        "ready_for_review",
    }
    assert set(on["issue_comment"]["types"]) == {"created", "edited", "deleted"}
    assert _evaluates(_approval_if(), event="pull_request", pr=False)
    assert "default_branch" in text and "gates/check_approval.py" in text
    # the comment body is only read by the job `if`, never put into a shell command
    assert "comment.body" not in text.split("steps:")[1]


def test_every_workflow_parses_and_has_string_step_names():
    for f in sorted((ROOT / ".github/workflows").glob("*.yml")):
        wf = yaml.safe_load(f.read_text())  # a name with `: ` unquoted fails here
        for job in wf["jobs"].values():
            for step in job["steps"]:
                assert isinstance(step.get("name", ""), str), (f.name, step)
