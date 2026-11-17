"""Regression tests for review P1-5: ledger-worktree commits work with the repo's hooks.

The temp repo gets a REAL `pre-commit install` hook (shared by all worktrees, exactly as in
the real repo) and the real gitleaks. All of these fail on 25dfb8a: the orphan `ledger`
branch had no `.pre-commit-config.yaml`, so every ledger commit died with rc=1.
Skipped only when `gitleaks` 8.30.1 is not on PATH (the repo's own hook needs it too).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from ledger_support import T0, World, no_socket, sh  # noqa: F401

from chipcast.freeze import FreezeError
from chipcast.ledger import LedgerError

REPO_ROOT = Path(__file__).resolve().parents[1]


def _gitleaks_ok() -> bool:
    exe = shutil.which("gitleaks")
    if not exe:
        return False
    out = subprocess.run(
        [exe, "version"], check=False, capture_output=True, text=True
    ).stdout
    return out.strip() == "8.30.1"


pytestmark = [
    pytest.mark.usefixtures("no_socket"),
    pytest.mark.skipif(not _gitleaks_ok(), reason="gitleaks 8.30.1 not on PATH"),
]


def fake_modal_id() -> str:
    # built at run time so this file itself never contains a token-shaped string
    return "a" + "k-" + "Q7x9Lm2Vb4Nc8Rt5Wy3Zd6Hf"


def hooked_world() -> World:
    """A World whose repo has the real pre-commit hook installed (like `pre-commit install`)."""
    w = World()
    for name in (".pre-commit-config.yaml", ".gitleaks.toml"):
        shutil.copy(REPO_ROOT / name, w.repo / name)
    subprocess.run(
        [sys.executable, "-m", "pre_commit", "install", "--hook-type", "pre-commit"],
        cwd=w.repo,
        check=True,
        capture_output=True,
    )
    assert (w.repo / ".git" / "hooks" / "pre-commit").exists()
    return w


def test_freeze_commits_through_the_real_hook_and_pushes():
    w = hooked_world()
    fr = w.freeze(T0)
    assert w.led.remote_head() == fr.commit == w.led.head()
    tracked = w.led.git("ls-files").split()
    assert ".pre-commit-config.yaml" in tracked and ".gitleaks.toml" in tracked
    assert any(t.endswith(".crt") for t in tracked)
    assert not any(t.endswith(".pem") for t in tracked)


def test_the_ledger_hook_really_scans_for_secrets():
    w = hooked_world()
    w.led.path("ledger", "notes.txt").write_text(f"token {fake_modal_id()}\n")
    with pytest.raises(LedgerError) as e:
        w.led.commit("leak")
    assert "modal-token-id" in str(e.value) or "gitleaks" in str(e.value)


def test_a_refused_freeze_commit_leaves_nothing_behind_and_can_be_retried():
    w = hooked_world()
    head = w.led.head()
    leak = w.led.path("ledger", "leak.txt")
    leak.write_text(
        f"token {fake_modal_id()}\n"
    )  # `git add -A` stages it; the hook refuses
    with pytest.raises(FreezeError, match="could not be committed"):
        w.freeze(T0)
    assert w.led.head() == head
    assert not list(w.led.path("ledger", "manifests").glob("*"))
    assert not list(w.led.path("ledger", "predictions").rglob("*.json"))
    assert w.led.git("diff", "--cached", "--name-only") == ""
    leak.unlink()
    fr = w.freeze(T0)  # on 25dfb8a the retry died with "already exists"
    assert w.led.remote_head() == fr.commit
