"""The push-to-main exception of `.claude/hooks/guard.py` (build phase, 17 Nov 2026)."""

import importlib.util
import subprocess
from pathlib import Path

GUARD = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "guard.py"


def _guard():
    spec = importlib.util.spec_from_file_location("chipcast_guard", GUARD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def _repo_with_origin(tmp_path):
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    subprocess.run(
        ["git", "init", "--bare", str(origin)], check=True, capture_output=True
    )
    subprocess.run(
        ["git", "init", "-b", "main", str(work)], check=True, capture_output=True
    )
    _git(work, "remote", "add", "origin", str(origin))
    _git(
        work,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "--allow-empty",
        "-m",
        "x",
    )
    _git(work, "push", "origin", "main")
    return work


def test_push_to_main_is_allowed_before_the_tag(tmp_path):
    work = _repo_with_origin(tmp_path)
    g = _guard()
    assert g.reasons("git push origin main", str(work)) == []
    assert g.reasons("git push", str(work)) == []


def test_push_to_main_is_blocked_once_the_tag_exists(tmp_path):
    work = _repo_with_origin(tmp_path)
    _git(work, "tag", "v0.1.0")
    _git(work, "push", "origin", "v0.1.0")
    g = _guard()
    assert g.reasons("git push origin main", str(work))
    assert g.reasons("git push", str(work))


def test_unreachable_origin_blocks_push_to_main(tmp_path):
    work = _repo_with_origin(tmp_path)
    _git(work, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    assert _guard().reasons("git push origin main", str(work))


def test_force_push_and_other_blocks_stay_in_every_phase(tmp_path):
    work = _repo_with_origin(tmp_path)
    g = _guard()
    assert g.reasons("git push -f origin main", str(work))
    assert g.reasons("git push --force-with-lease origin main", str(work))
    assert g.reasons("git push --all", str(work))
    assert g.reasons("gh pr merge 3", str(work))
    assert g.reasons("gh pr review 3 --approve", str(work))
    assert g.reasons("gh pr comment 3 --body '/approve abc'", str(work))
