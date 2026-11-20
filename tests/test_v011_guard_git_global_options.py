"""Issue #17 (v0.1.1): the guard reads `git push` through git's global options.

`git -C <dir> push origin main` and `git -c k=v push ...` used to pass the hook, because it matched
`git push` as two adjacent words. The cases that were blocked or allowed before stay the same.
"""

import importlib.util
import subprocess
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "guard.py"


def _guard():
    spec = importlib.util.spec_from_file_location("chipcast_guard_v011", GUARD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


G = _guard()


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


def _tag(work):
    _git(work, "tag", "v0.1.0")
    _git(work, "push", "origin", "v0.1.0")


def _forms(work):
    w = str(work)
    return [
        "git push origin main",
        f"git -C {w} push origin main",
        f"git -C {w} push",
        "git -c k=v push origin main",
        "git -c user.name=a -c user.email=b push origin main",
        f"git -c k=v -C {w} push origin main",
        f"git -C {w} -c k=v push origin main",
        f"git -C{w} push origin main",
        "git -ck=v push origin main",
        "git --no-pager push origin main",
        "git -P push origin HEAD:main",
        f"git --git-dir={w}/.git push origin main",
        f"git --git-dir {w}/.git --work-tree {w} push origin main",
        f"cd /tmp && git -C {w} push origin main",
        "echo ok; git -c k=v push origin main",
    ]


def test_every_form_is_blocked_once_the_tag_exists(tmp_path):
    work = _repo_with_origin(tmp_path)
    _tag(work)
    for cmd in _forms(work):
        assert G.reasons(cmd, str(work)), cmd


def test_every_form_is_allowed_before_the_tag(tmp_path):
    work = _repo_with_origin(tmp_path)
    for cmd in _forms(work):
        assert G.reasons(cmd, str(work)) == [], cmd


def test_dash_c_dir_is_judged_by_that_repository_not_by_the_hook_cwd(tmp_path):
    work = _repo_with_origin(tmp_path)
    _tag(work)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    # no ref named: the branch of `work` (main) decides, not the branch of the hook's cwd
    assert G.reasons(f"git -C {work} push", str(elsewhere))
    assert G.reasons(f"git -C {work} push origin main", str(elsewhere))


def test_a_feature_branch_push_stays_allowed_with_global_options(tmp_path):
    work = _repo_with_origin(tmp_path)
    _tag(work)
    _git(work, "checkout", "-b", "topic")
    for cmd in [
        "git push origin topic",
        f"git -C {work} push origin topic",
        f"git -C {work} push",
        "git -c k=v push origin topic",
        "git --no-pager push -u origin topic",
    ]:
        assert G.reasons(cmd, str(work)) == [], cmd


def test_force_all_mirror_and_delete_stay_blocked_with_global_options(tmp_path):
    work = _repo_with_origin(tmp_path)
    for cmd in [
        "git -c k=v push --force origin topic",
        f"git -C {work} push -f origin topic",
        "git -c k=v push --force-with-lease origin topic",
        f"git -C {work} push --delete origin topic",
        "git -c k=v push --all",
        f"git -C {work} push --mirror",
        "git -c k=v push origin +topic",
    ]:
        assert G.reasons(cmd, str(work)), cmd


def test_strip_git_globals_keeps_the_words_before_and_after():
    f = G.strip_git_globals
    assert f("git -C d -c k=v push origin main") == ("git push origin main", "d")
    assert f("git -Cd push") == ("git push", "d")
    assert f("git -c k=v push") == ("git push", None)
    assert f("git --no-pager --bare push x") == ("git push x", None)
    assert f("git --git-dir=a --work-tree b push") == ("git push", None)
    assert f("env A=1 git -P push origin main") == (
        "env A=1 git push origin main",
        None,
    )
    assert f("git push origin main") == ("git push origin main", None)
    assert f("ls -la") == ("ls -la", None)
    # an unbalanced quote does not crash the hook
    assert f("git -c 'k=v push")[0].startswith("git ")


@pytest.mark.parametrize(
    "cmd",
    [
        "git -C . checkout HEAD -- config/budget.yaml",
        "git -c k=v restore config/chips.yaml",
        "git -C . stash -- config/spend_ok.txt",
    ],
)
def test_spend_config_writes_through_git_global_options_are_blocked(cmd):
    assert G.reasons(cmd, ".")


@pytest.mark.parametrize(
    "cmd",
    [
        "git -C . diff config/budget.yaml",
        "git -c k=v show HEAD:config/budget.yaml",
        "git -C . log -p config/chips.yaml",
        "git -c k=v status",
        "git -C . add src/chipcast/cli.py",
    ],
)
def test_read_only_git_with_global_options_stays_allowed(cmd):
    assert G.reasons(cmd, ".") == []
