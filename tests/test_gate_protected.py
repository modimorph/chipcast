"""S10: check_protected, build-phase behavior, append-only files."""

from __future__ import annotations

import check_protected
import pytest
from gate_support import ROOT, GateRepo, sh

FILES = {
    "src/chipcast/score.py": "x = 1\n",
    "src/chipcast/report.py": "y = 1\n",
    "tests/test_a.py": "def test_a():\n    pass\n",
    "NOTICE": "line one\nline two\n",
    "docs/readme.md": "docs\n",
    "config/budget.yaml": "a: 1\n",
}


def findings(r: GateRepo, **kw):
    return check_protected.check(r.ctx(**kw))[0]


def test_a_clean_tree_passes():
    assert findings(GateRepo(FILES)) == []


def test_editing_a_protected_file_fails_and_names_it():
    r = GateRepo(FILES)
    r.write("src/chipcast/score.py", "x = 2\n")
    r.commit("edit score")
    f = findings(r)
    assert f and "src/chipcast/score.py" in f[0] and "modified" in f[0]


def test_an_unprotected_edit_passes():
    r = GateRepo(FILES)
    r.write("src/chipcast/report.py", "y = 2\n")
    r.write("docs/readme.md", "more\n")
    r.commit("edit report and docs")
    assert findings(r) == []


def test_deleting_renaming_or_adding_under_a_protected_path_fails():
    r = GateRepo(FILES)
    sh(r.root, "git", "rm", "-q", "config/budget.yaml")
    sh(r.root, "git", "mv", "src/chipcast/score.py", "src/chipcast/score2.py")
    r.write("gates/new_gate.py", "pass\n")
    r.write(".github/workflows/x.yml", "on: push\n")
    r.commit("mess")
    text = "\n".join(findings(r))
    for needle in (
        "config/budget.yaml",
        "score.py",
        "gates/new_gate.py",
        ".github/workflows/x.yml",
    ):
        assert needle in text


def test_existing_tests_are_protected_new_tests_are_allowed():
    r = GateRepo(FILES)
    r.write("tests/test_b.py", "def test_b():\n    pass\n")
    r.commit("new test")
    assert findings(r) == []
    r.write("tests/test_a.py", "def test_a():\n    assert True\n")
    r.commit("edit existing test")
    assert any("tests/test_a.py" in x for x in findings(r))


def test_removing_a_line_from_the_list_does_not_unprotect_the_file():
    r = GateRepo(FILES)
    lst = (r.root / "gates" / "protected_paths.txt").read_text()
    r.write("gates/protected_paths.txt", lst.replace("src/chipcast/score.py\n", ""))
    r.write("src/chipcast/score.py", "x = 3\n")
    r.commit("drop the protection, then edit")
    f = "\n".join(findings(r))
    assert (
        "src/chipcast/score.py" in f and "gates/protected_paths.txt" in f
    )  # base list wins


def test_append_only_file_allows_append_and_refuses_edit_or_delete():
    r = GateRepo(FILES)
    r.write("NOTICE", "line one\nline two\nline three\n")
    r.commit("append")
    assert findings(r) == []
    r.write("NOTICE", "LINE one\nline two\nline three\n")
    r.commit("edit")
    assert any("NOTICE" in x and "prefix" in x for x in findings(r))
    sh(r.root, "git", "rm", "-q", "NOTICE")
    r.commit("delete")
    assert any("NOTICE" in x and "deleted" in x for x in findings(r))


def test_a_new_append_only_file_is_fine():
    r = GateRepo(FILES)
    r.write("UPSTREAMS.md", "| Name | Role |\n")
    r.commit("new")
    assert findings(r) == []


# ---- build phase: explicit, logged, and never silent


def test_without_the_flag_a_protected_edit_fails_even_in_the_build_phase():
    r = GateRepo(FILES)
    r.write("src/chipcast/score.py", "x = 2\n")
    r.commit("edit")
    assert findings(r) != []  # origin has no v0.1.0 tag, but the flag is off


def test_with_the_flag_and_no_release_tag_the_edit_is_allowed_and_logged():
    r = GateRepo(FILES)
    r.write("src/chipcast/score.py", "x = 2\n")
    r.commit("edit")
    problems, notes = check_protected.check(r.ctx(build_phase_flag=True))
    assert problems == []
    assert any("BUILD PHASE" in n for n in notes)
    assert any(n.startswith("ALLOWED src/chipcast/score.py") for n in notes)


def test_once_the_release_tag_exists_the_flag_does_nothing():
    r = GateRepo(FILES)
    r.write("src/chipcast/score.py", "x = 2\n")
    r.commit("edit")
    r.tag_release_on_origin()
    assert findings(r, build_phase_flag=True) != []


def test_an_unreachable_origin_fails_closed():
    r = GateRepo(FILES)
    r.write("src/chipcast/score.py", "x = 2\n")
    r.commit("edit")
    sh(r.root, "git", "remote", "set-url", "origin", str(r.root / "nowhere.git"))
    assert findings(r, build_phase_flag=True) != []


def test_cli_exit_codes(capsys):
    r = GateRepo(FILES)
    assert check_protected.main(["--root", str(r.root), "--base", "base"]) == 0
    r.write("src/chipcast/score.py", "x = 2\n")
    r.commit("edit")
    assert check_protected.main(["--root", str(r.root), "--base", "base"]) == 1
    assert "FAIL check_protected" in capsys.readouterr().out
    assert (
        check_protected.main(["--root", str(r.root), "--base", "base", "--build-phase"])
        == 0
    )


def test_the_shipped_list_covers_every_v3_entry():
    lst = check_protected.parse_list(
        (ROOT / "gates" / "protected_paths.txt").read_text()
    )
    prot = set(lst["protected"])
    for e in (
        "tests/",
        "gates/",
        ".github/",
        "config/budget.yaml",
        "src/chipcast/ledger.py",
        "src/chipcast/freeze.py",
        "src/chipcast/settle.py",
        "src/chipcast/score.py",
        ".claude/skills/chipcast-reinforce/",
        "LICENSE",
        "src/chipcast/witness.py",
        "src/chipcast/version.py",
        "src/chipcast/predictors/preconditions.py",
        ".claude/settings.json",
        ".gitleaks.toml",
        ".pre-commit-config.yaml",
    ):
        assert e in prot, e
    assert set(lst["append-only"]) == {
        "NOTICE",
        "UPSTREAMS.md",
        "research/sources.jsonl",
        "CHANGELOG.md",
    }
    with pytest.raises(ValueError):
        check_protected.parse_list("[nope]\nfoo\n")
