"""Review 20 Nov 2026, P1-2: the owner's ok file, the caps and the prices must not be writable
by an agent, and a launch must read them as committed at HEAD."""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest
from ledger_support import World
from test_spend import H100, ROUTES, _launch_args, _modal_app_module

from chipcast.spend import owner_approved, uncommitted_config

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / ".claude" / "hooks" / "guard.py"
Q = "settle freeze v0.h100_sxm on H100: the 4090 has no wgmma"


def _guard():
    spec = importlib.util.spec_from_file_location("chipcast_guard_p12", GUARD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _hook(monkeypatch, payload: dict) -> int:
    g = _guard()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    return g.main()


# ------------------------------------------------------------ the hook: Write and Edit


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize(
    "path",
    [
        "config/spend_ok.txt",
        "/abs/repo/config/budget.yaml",
        "config/../config/chips.yaml",
        "./config/chips.yaml",
    ],
)
def test_the_hook_blocks_write_tools_on_the_three_files(
    monkeypatch, capsys, tool, path
):
    rc = _hook(
        monkeypatch,
        {"tool_name": tool, "cwd": "/abs/repo", "tool_input": {"file_path": path}},
    )
    assert rc == 2
    assert "BLOCKED by chipcast guard" in capsys.readouterr().err


def test_the_hook_blocks_a_symlink_to_a_protected_file(monkeypatch, tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "budget.yaml").write_text("x")
    (tmp_path / "link.txt").symlink_to(tmp_path / "config" / "budget.yaml")
    rc = _hook(
        monkeypatch,
        {
            "tool_name": "Write",
            "cwd": str(tmp_path),
            "tool_input": {"file_path": "link.txt"},
        },
    )
    assert rc == 2


@pytest.mark.parametrize(
    "path", ["config/other.yaml", "src/chipcast/spend.py", "docs/budget.yaml.md", "x"]
)
def test_the_hook_lets_other_writes_through(monkeypatch, path):
    rc = _hook(
        monkeypatch,
        {"tool_name": "Write", "cwd": "/abs/repo", "tool_input": {"file_path": path}},
    )
    assert rc == 0


# ------------------------------------------------------------ the hook: Bash


@pytest.mark.parametrize(
    "cmd",
    [
        "echo r1 > config/spend_ok.txt",
        "echo r1 >> config/spend_ok.txt",
        "printf 'r1\\n' | tee -a config/spend_ok.txt",
        "sed -i '' 's/5.0/500/' config/budget.yaml",
        "sed -i.bak 's/5/500/' config/budget.yaml",
        "cp /tmp/x.yaml config/chips.yaml",
        "mv /tmp/x config/budget.yaml",
        "rm config/spend_ok.txt",
        "rm -rf config",
        "git checkout HEAD~3 -- config/budget.yaml",
        "git restore config/chips.yaml",
        "git show HEAD:config/budget.yaml > config/budget.yaml",
        "python3 -c \"open('config/budget.yaml','w').write('x')\"",
        "uv run python -c \"import pathlib; pathlib.Path('config/chips.yaml').write_text('')\"",
        "truncate -s 0 config/spend_ok.txt",
        "cd config && echo r1 > spend_ok.txt",
    ],
)
def test_the_hook_blocks_bash_writes_to_the_three_files(cmd):
    assert _guard().reasons(cmd, None), cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "cat config/budget.yaml",
        "grep -n cap config/budget.yaml",
        "git diff config/budget.yaml",
        "git log -3 -- config/chips.yaml",
        "git add config/budget.yaml",
        "git commit -m 'budget.yaml now writes the month cap'",
        "uv run pytest tests/test_spend.py",
        "make bench-modal CHIP=h100_sxm FREEZE_ID=f QUESTION='x on H100'",
        "ls config",
    ],
)
def test_the_hook_does_not_block_reading_or_normal_work(cmd):
    assert _guard().reasons(cmd, None) == [], cmd


def test_settings_run_the_hook_for_the_write_tools_too():
    d = json.loads((ROOT / ".claude" / "settings.json").read_text())
    matchers = {h["matcher"] for h in d["hooks"]["PreToolUse"]}
    assert "Bash" in matchers
    assert any(
        all(t in m for t in ("Write", "Edit", "MultiEdit", "NotebookEdit"))
        for m in matchers
    )


# ------------------------------------------------------------ the launch reads HEAD


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


def _repo_with_config(tmp_path: Path, *, ok_text: str | None = None) -> Path:
    root = tmp_path / "root"
    (root / "config").mkdir(parents=True)
    for name in ("budget.yaml", "chips.yaml"):
        shutil.copy(ROOT / "config" / name, root / "config" / name)
    if ok_text is not None:
        (root / "config" / "spend_ok.txt").write_text(ok_text)
    _git(tmp_path / "root", "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "config")
    return root


def test_an_ok_file_that_is_not_committed_approves_nothing(tmp_path):
    root = _repo_with_config(tmp_path)
    (root / "config" / "spend_ok.txt").write_text("r9\n")  # written, never committed
    assert not owner_approved(root, "r9")
    assert "config/spend_ok.txt" in uncommitted_config(root)
    _git(root, "add", "config/spend_ok.txt")  # staged is still not committed
    assert not owner_approved(root, "r9")
    _git(root, "commit", "-q", "-m", "owner approves r9")
    assert owner_approved(root, "r9") and not owner_approved(root, "r1")
    assert uncommitted_config(root) == []


def test_an_edit_after_the_commit_does_not_count(tmp_path):
    root = _repo_with_config(tmp_path, ok_text="r9\n")
    assert owner_approved(root, "r9")
    ok = root / "config" / "spend_ok.txt"
    ok.write_text("r9\nr10\n")  # an added line in the working tree
    assert not owner_approved(root, "r9") and not owner_approved(root, "r10")
    ok.unlink()  # deleted
    assert not owner_approved(root, "r9")


def test_a_root_without_git_keeps_the_plain_file_reading(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "spend_ok.txt").write_text("r9 # by hand\n")
    assert owner_approved(tmp_path, "r9")  # a throwaway folder, as the older tests use


def test_budget_and_chips_edits_are_reported(tmp_path):
    root = _repo_with_config(tmp_path)
    assert uncommitted_config(root) == []
    (root / "config" / "budget.yaml").write_text("month_cap_usd: 99999\n")
    (root / "config" / "chips.yaml").write_text("{}\n")
    assert uncommitted_config(root) == ["config/budget.yaml", "config/chips.yaml"]
    assert uncommitted_config(tmp_path / "nogit") == list(
        __import__("chipcast.spend", fromlist=["x"]).TRUSTED_CONFIG
    )


def _launch_with_stub_modal(monkeypatch, mod, w, **over):
    monkeypatch.setitem(sys.modules, "modal", types.ModuleType("modal"))
    return mod.launch(
        _launch_args(w, question=Q, yes_spend=True, **over), H100, ROUTES, _gate()
    )


def _gate():
    return types.SimpleNamespace(
        freeze_id="v0.h100_sxm.20261120T110000",
        app_name="chipcast-0123456789abcdef",
        freeze_sha="a" * 40,
    )


def _world_with_committed_config(mod) -> tuple[World, Path]:
    """A World whose main checkout carries the committed config, used as the launch ROOT."""
    w = World()
    (w.repo / "config").mkdir(exist_ok=True)
    for name in ("budget.yaml", "chips.yaml"):
        shutil.copy(ROOT / "config" / name, w.repo / "config" / name)
    _git(w.repo, "add", "config")
    _git(w.repo, "commit", "-q", "-m", "config")
    mod.ROOT = w.repo
    return w, w.repo


def test_a_real_launch_refuses_an_edited_budget_before_booking(monkeypatch, capsys):
    mod = _modal_app_module()
    w, root = _world_with_committed_config(mod)
    budget = root / "config" / "budget.yaml"
    budget.write_text(budget.read_text() + "month_cap_usd: 99999\n")
    rc = _launch_with_stub_modal(monkeypatch, mod, w)
    err = capsys.readouterr().err
    assert rc == 3 and "config/budget.yaml" in err and "HEAD" in err
    assert not w.led.path("ledger", "runs.jsonl").exists()


def test_a_real_launch_refuses_an_uncommitted_ok_file_and_a_foreign_repo(
    monkeypatch, capsys
):
    mod = _modal_app_module()
    w, root = _world_with_committed_config(mod)
    (root / "config" / "spend_ok.txt").write_text("r9\n")  # never committed
    rc = _launch_with_stub_modal(monkeypatch, mod, w)
    err = capsys.readouterr().err
    assert rc == 3 and "spend_ok.txt" in err
    assert not w.led.path("ledger", "runs.jsonl").exists()
    # clean config, but a ledger repo that is not this one: refused too
    (root / "config" / "spend_ok.txt").unlink()
    other = World()
    rc = _launch_with_stub_modal(monkeypatch, mod, other, repo=str(other.repo))
    assert rc == 3 and "--repo and --config" in capsys.readouterr().err
    assert not other.led.path("ledger", "runs.jsonl").exists()
    assert uncommitted_config(root) == []
