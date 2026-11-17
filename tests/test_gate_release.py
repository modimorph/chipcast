"""S11: release_check decides when release.yml tags. No test pushes a tag to a real origin."""

from __future__ import annotations

import release_check
from gate_support import GateRepo, sh

PYPROJECT = '[project]\nname = "x"\nversion = "{v}"\ndependencies = []\n'


def repo(v="0.1.0", changelog=None):
    files = {"pyproject.toml": PYPROJECT.format(v=v)}
    if changelog is not None:
        files["CHANGELOG.md"] = changelog
    return GateRepo(files)


def decide(r, before="base"):
    return release_check.decide(r.root, before)


def test_build_phase_push_with_no_changelog_is_a_noop_not_a_failure_and_not_a_tag():
    r = repo()
    r.write("README.md", "x\n")
    r.commit("docs")
    ok, msg = decide(r)
    assert ok and msg.startswith("noop") and "build phase" in msg


def test_the_heading_makes_the_push_create_the_tag():
    r = repo(changelog="# Changelog\n")
    r.write("CHANGELOG.md", "# Changelog\n\n## 0.1.0 (2026-12-01)\n- first\n")
    r.commit("changelog")
    assert decide(r) == (True, "create v0.1.0")


def test_a_version_bump_without_a_heading_fails():
    r = repo(changelog="# Changelog\n")
    r.write("pyproject.toml", PYPROJECT.format(v="0.1.1"))
    r.commit("bump")
    ok, msg = decide(r)
    assert not ok and "no heading '## 0.1.1'" in msg


def test_an_existing_tag_fails_a_bump_to_it_and_is_a_noop_otherwise():
    r = repo(changelog="# Changelog\n\n## 0.1.0\n")
    r.tag_release_on_origin()  # origin now has v0.1.0
    r.write("README.md", "x\n")
    r.commit("docs")
    ok, msg = decide(r)
    assert ok and msg.startswith("noop") and "already released" in msg
    r.write("pyproject.toml", PYPROJECT.format(v="0.2.0"))
    r.write("CHANGELOG.md", "# Changelog\n\n## 0.2.0\n\n## 0.1.0\n")
    r.commit("bump to 0.2.0")
    assert decide(r) == (True, "create v0.2.0")
    # a bump onto a version that is already tagged
    sh(r.root, "git", "tag", "v0.2.0")
    sh(r.root, "git", "push", "-q", "origin", "v0.2.0")
    r.write(
        "pyproject.toml", PYPROJECT.format(v="0.2.0").replace("x", "y")
    )  # same version, other file text
    r.commit("noop edit")
    sh(r.root, "git", "tag", "-f", "mid")
    r.write("pyproject.toml", PYPROJECT.format(v="0.1.0"))
    r.commit("back to 0.1.0")
    ok, msg = decide(r, before="mid")
    assert not ok and "already exists" in msg


def test_a_bad_version_and_an_unreachable_origin_fail():
    r = repo(v="0.1")
    assert not decide(r)[0]
    r2 = repo()
    sh(r2.root, "git", "remote", "set-url", "origin", str(r2.root / "nowhere.git"))
    ok, msg = decide(r2)
    assert not ok and "unreachable" in msg


def test_cli_exit_codes(capsys):
    r = repo()
    assert release_check.main(["--root", str(r.root), "--before", "base"]) == 0
    r.write("pyproject.toml", PYPROJECT.format(v="0.1.1"))
    r.commit("bump")
    assert release_check.main(["--root", str(r.root), "--before", "base"]) == 1
    assert "no heading" in capsys.readouterr().out
