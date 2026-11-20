"""Issue #17 (go-bar 13): `ledger.yml` scans the whole `ledger` history with gitleaks.

The workflow step is run as written, in a throwaway repo laid out like the CI workspace
(the ledger checkout with `main-code/` beside its files).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from ledger_support import World, no_socket, sh  # noqa: F401

from chipcast.ledger import LEDGER_WORKFLOW

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "ledger.yml"
BODY = "x7Kq9ZtR2mLw4VbN8cJf3HdY6sPa1UeG0oXi"  # not a real credential


def steps() -> list[dict]:
    return yaml.safe_load(WF.read_text(encoding="utf-8"))["jobs"]["ledger"]["steps"]


def gitleaks_step() -> dict:
    return next(s for s in steps() if "gitleaks" in s.get("run", ""))


def test_ledger_workflow_has_a_gitleaks_step_after_the_pinned_install():
    names = [s.get("name") or s.get("uses", "") for s in steps()]
    i_setup = next(
        i for i, s in enumerate(steps()) if "setup-chipcast" in s.get("uses", "")
    )
    i_scan = steps().index(gitleaks_step())
    assert i_setup < i_scan, (
        names
    )  # gitleaks 8.30.1 (checksummed) comes from that action
    run = gitleaks_step()["run"]
    assert "gitleaks git" in run
    assert (
        '--log-opts "HEAD"' in run
    )  # the full history of the checked-out ledger branch
    assert "--exit-code 1" in run
    assert (
        "main-code/.gitleaks.toml" in run
    )  # main's rules, never rules the ledger carries
    assert "secrets." not in WF.read_text()


@pytest.mark.skipif(shutil.which("gitleaks") is None, reason="gitleaks not installed")
def test_the_step_is_green_on_a_clean_history_and_red_once_a_token_was_ever_committed(
    tmp_path,
):
    ws = tmp_path / "ws"
    ws.mkdir()
    sh(ws, "git", "init", "-q", "-b", "ledger")
    for k, v in (("user.name", "modimorph"), ("user.email", "t@example.invalid")):
        sh(ws, "git", "config", k, v)
    (ws / "main-code").mkdir()
    shutil.copy(ROOT / ".gitleaks.toml", ws / "main-code" / ".gitleaks.toml")
    (ws / "ledger").mkdir()
    (ws / "ledger" / "settled.jsonl").write_text("")
    sh(ws, "git", "add", "ledger")
    sh(ws, "git", "commit", "-q", "-m", "ledger: init")
    script = gitleaks_step()["run"]
    env = {**os.environ, "GITHUB_WORKSPACE": str(ws)}

    def run() -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "-c", script],
            check=False,
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
        )

    assert run().returncode == 0
    (ws / "ledger" / "note.txt").write_text(f"token = ghp_{BODY}\n")
    sh(ws, "git", "add", "ledger")
    sh(ws, "git", "commit", "-q", "-m", "ledger: add a note")
    red = run()
    assert red.returncode != 0 and BODY not in red.stdout + red.stderr
    # removing the token in a later commit does not help: the history is scanned
    (ws / "ledger" / "note.txt").unlink()
    sh(ws, "git", "add", "-A", "ledger")
    sh(ws, "git", "commit", "-q", "-m", "ledger: remove the note")
    assert run().returncode != 0


def test_sync_workflow_replaces_the_ledger_copy_with_mains_and_only_that_file():
    w = World()
    wf_main = w.repo / ".github" / "workflows"
    wf_main.mkdir(parents=True)
    (wf_main / "ledger.yml").write_text("name: v1\n")
    (w.led.path("ledger") / "x.txt").write_text("x")
    w.led.commit_and_push("ledger: first")  # the workflow is copied once
    assert w.led.path(*LEDGER_WORKFLOW.split("/")).read_text() == "name: v1\n"
    (wf_main / "ledger.yml").write_text("name: v2\n")
    assert w.led.sync_workflow() is not None
    assert w.led.path(*LEDGER_WORKFLOW.split("/")).read_text() == "name: v2\n"
    changed = sh(w.led.root, "git", "show", "--name-only", "--format=", "origin/ledger")
    assert changed.split() == [LEDGER_WORKFLOW]
    assert w.led.sync_workflow() is None  # already in sync: nothing to commit
