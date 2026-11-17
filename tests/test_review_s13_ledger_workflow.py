"""S13 regression: `ledger.yml` must exist on the `ledger` branch, because a push trigger uses
the workflow file of the pushed branch. Without it `check_ledger` never ran on a ledger push."""

from __future__ import annotations

import pytest
from ledger_support import World, no_socket, sh  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_socket")

WF = ".github/workflows/ledger.yml"


def test_first_ledger_commit_carries_the_workflow_from_main():
    w = World()
    (w.repo / ".github" / "workflows").mkdir(parents=True)
    (w.repo / WF).write_text("name: ledger\n")
    (w.led.path("ledger") / "x.txt").write_text("x")
    w.led.commit_and_push("ledger: test")
    assert w.led.path(*WF.split("/")).read_text() == "name: ledger\n"
    assert WF in sh(w.led.root, "git", "ls-tree", "-r", "--name-only", "origin/ledger")


def test_an_existing_ledger_workflow_is_never_overwritten():
    w = World()
    (w.repo / ".github" / "workflows").mkdir(parents=True)
    (w.repo / WF).write_text("name: from-main\n")
    target = w.led.path(*WF.split("/"))
    target.parent.mkdir(parents=True)
    target.write_text("name: on-ledger\n")
    (w.led.path("ledger") / "x.txt").write_text("x")
    w.led.commit_and_push("ledger: test")
    assert target.read_text() == "name: on-ledger\n"


def test_no_workflow_on_main_means_no_workflow_file_on_ledger():
    w = World()
    (w.led.path("ledger") / "x.txt").write_text("x")
    w.led.commit_and_push("ledger: test")
    assert not w.led.path(*WF.split("/")).exists()
