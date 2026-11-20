"""Issue #33: UPSTREAMS.md rows and top text, NOTICE packaging, and the uv.lock check for ots."""

from __future__ import annotations

import re
import tomllib

import check_sources
from gate_support import ROOT
from test_gate_sources import good_repo

UP = (ROOT / "UPSTREAMS.md").read_text(encoding="utf-8")
ROLE_WORDS = (
    "adapted code",
    "dependency",
    "wrapped tool",
    "data",
    "idea-only",
    "environment",
    "external service",
    "ci tool",
    "tool",
)


def effective(name: str) -> dict[str, str]:
    rows = check_sources.effective_rows(check_sources.parse_table(UP))
    (r,) = [r for r in rows if check_sources.col(r, "name") == name]
    return r


def test_notice_is_packaged_with_the_license():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    files = data["project"]["license-files"]
    assert "LICENSE" in files and "NOTICE" in files  # Apache-2.0 section 4(d)
    assert all((ROOT / f).is_file() for f in files)


def test_the_modal_row_no_longer_claims_a_command_no_code_runs():
    row = effective("modal")
    pinned = check_sources.col(row, "pinned")
    assert "runs it with" not in pinned and "issue 2" in pinned
    # the claim would be true only if some file pinned a version (`--with modal==1.6.2`); none does
    pins = [
        f
        for f in ("runners/modal_app.py", "Makefile", "pyproject.toml")
        if re.search(r"--with modal==\d", (ROOT / f).read_text(encoding="utf-8"))
    ]
    assert pins == []


def test_the_rapidfuzz_row_names_the_file_that_imports_it():
    where = check_sources.col(effective("rapidfuzz"), "where")
    assert "no import yet" not in where
    path = ".claude/skills/chipcast-reinforce/scripts/dedupe.py"
    assert path in where
    assert "rapidfuzz" in (ROOT / path).read_text(encoding="utf-8")


def test_the_habitat_row_lists_the_preconditions_file():
    where = check_sources.col(effective("geoffxy/habitat"), "where")
    path = "src/chipcast/predictors/preconditions.py"
    assert path in where and (ROOT / path).is_file()
    assert "src/chipcast/predictors/wave_scaling.py" in where  # the old entry stays
    assert check_sources.col(effective("geoffxy/habitat"), "role") == "adapted code"


def test_the_top_text_states_the_license_scope_and_all_roles():
    top = UP.split("| Name |")[0]
    assert "covers direct dependencies only" in top
    for role in ("environment", "external service", "CI tool", "`tool`"):
        assert role in top, role


def test_every_role_in_the_effective_rows_is_in_the_vocabulary():
    rows = check_sources.effective_rows(check_sources.parse_table(UP))
    odd = [
        (check_sources.col(r, "name"), check_sources.col(r, "role"))
        for r in rows
        if not check_sources.col(r, "role").lower().lstrip("*` ").startswith(ROLE_WORDS)
    ]
    assert odd == []
    # mutation: an unknown role is caught by the same rule
    assert not "gizmo".startswith(ROLE_WORDS)


LOCK_OK = '[[package]]\nname = "pydantic"\nversion = "2.14.2"\n'
LOCK_OTS = LOCK_OK + '\n[[package]]\nname = "opentimestamps"\nversion = "0.4.5"\n'


def test_a_transitive_lgpl_package_in_uv_lock_fails_the_gate():
    r = good_repo(**{"uv.lock": LOCK_OK})
    assert check_sources.check(r.ctx())[0] == []
    r.write("uv.lock", LOCK_OTS)
    r.commit("lock with a transitive ots library")
    problems = check_sources.check(r.ctx())[0]
    assert any("uv.lock" in p and "opentimestamps" in p for p in problems)


def test_the_real_lock_has_no_opentimestamps_package():
    names = check_sources.locked_packages(
        (ROOT / "uv.lock").read_text(encoding="utf-8")
    )
    assert "pydantic" in names and not [
        n for n in names if n.startswith("opentimestamps")
    ]
    assert check_sources.locked_packages("") == set()
