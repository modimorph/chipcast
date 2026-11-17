"""S12 review fixes (18 Nov 2026): P1-1, P1-2 and the three small P2s, one test per finding."""

from __future__ import annotations

import check_sources
from gate_support import ROOT

UP = (ROOT / "UPSTREAMS.md").read_text(encoding="utf-8")
NOTICE = (ROOT / "NOTICE").read_text(encoding="utf-8")
PYPROJECT = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
HAB = "5f01e523a1dc30dbfbaaa39cf4880a534c7781a2"
RIDGE = "90dea3b0178f5a176beb547b9c98dbab9dd1f6e9"
PATH = "src/chipcast/predictors/x.py"


def probs(up=UP, notice=NOTICE, headers=()):
    return check_sources.upstream_problems(up, notice, PYPROJECT, list(headers))


def with_rows(*rows: str) -> str:
    return UP.rstrip("\n") + "\n" + "\n".join(rows) + "\n"


def row(name, role, pinned, lic, cells=8):
    c = [name, role, "https://x.example", pinned, lic, "x", "n/a", "2026-11-18"]
    return "| " + " | ".join(c[:cells]) + " |"


def test_real_tree_is_clean():
    assert probs() == []


# ---- P1-1: a header must match one row exactly, with role, license and commit -------------


def test_p1_1_header_naming_an_idea_only_upstream_fails():
    # the reviewer's scratch case: the Ridgeline header plus a NOTICE line
    for name, commit in (
        ("maxxfuu/Ridgeline", RIDGE),
        ("karpathy/autoresearch", "228791f"),
    ):
        notice = NOTICE + f"\n{name} (adapted)\n"
        out = probs(notice=notice, headers=[(PATH, name, commit)])
        assert any("needs role 'adapted code'" in p for p in out), out
        assert any("allowlist" in p for p in out), out


def test_p1_1_substring_names_do_not_match():
    out = probs(headers=[(PATH, "x", "abcdef1")])
    assert any("has no UPSTREAMS.md row" in p for p in out), out
    out = probs(headers=[(PATH, "geoffxy", HAB[:12])], notice=NOTICE + "geoffxy")
    assert any("has no UPSTREAMS.md row" in p for p in out), out


def test_p1_1_wrong_commit_fails_and_right_commit_passes():
    bad = probs(headers=[(PATH, "geoffxy/habitat", "deadbeefdeadbeef")])
    assert any("differs from the pinned ref" in p for p in bad), bad
    assert probs(headers=[(PATH, "geoffxy/habitat", HAB)]) == []
    assert probs(headers=[(PATH, "geoffxy/habitat", HAB[:7])]) == []


def test_p1_1_a_header_without_a_commit_fails():
    out = probs(headers=[(PATH, "geoffxy/habitat", None)])
    assert any("names no commit" in p for p in out), out


def test_p1_1_role_keyword_needs_a_word_start_not_a_substring():
    up = with_rows(row("evil/lib", "adapted code (was idea-only)", f"`{HAB}`", "none"))
    out = probs(up=up)
    assert any("evil/lib: license 'none'" in p for p in out), out


def test_p1_1_the_full_64_char_sha256_is_compared_not_the_first_40():
    sha = "e00b96f44351cfe48ac1fd6e656ef4a5ed143961af0bc730ca7a0a2ccfbf125b"
    name = "plan40/harness/net_guard.ps1"
    assert probs(headers=[(PATH, name, sha)]) == []
    wrong = sha[:40] + "0" * 24
    out = probs(headers=[(PATH, name, wrong)])
    assert any("differs from the pinned ref" in p for p in out), out
    m = check_sources.ADAPTED.search(f"# Adapted from {name}@{wrong}")
    assert m.group(2) == wrong


# ---- P1-2: event-style rows -----------------------------------------------------------


def test_p1_2_a_later_row_supersedes_the_earlier_one():
    up = with_rows(row("pydantic", "dependency", "2.14.3", "MIT"))
    assert probs(up=up) == []
    eff = check_sources.effective_rows(check_sources.parse_table(up))
    pyd = [r for r in eff if check_sources.col(r, "name") == "pydantic"]
    assert len(pyd) == 1 and check_sources.col(pyd[0], "pinned") == "2.14.3"


def test_p1_2_only_the_last_row_is_license_checked():
    # a later bad row fails; a later good row repairs an earlier bad one
    bad = with_rows(row("pydantic", "dependency", "2.14.3", "GPL-3.0-only"))
    assert any("pydantic: license 'GPL-3.0-only'" in p for p in probs(up=bad))
    fixed = with_rows(
        row("zzz", "dependency", "1", "GPL-3.0-only"),
        row("zzz", "dependency", "2", "MIT"),
    )
    assert probs(up=fixed) == []


# ---- P2 stale NOTICE ---------------------------------------------------------------


def test_p2_notice_has_no_s1_placeholder():
    assert "added in step S12" not in NOTICE
    assert NOTICE.splitlines()[0].startswith("chipcast is licensed under")
    assert NOTICE.splitlines()[1] == "Copyright 2026 modimorph"
    assert "This product includes adapted code" not in NOTICE


# ---- P2 ots row ---------------------------------------------------------------------


def test_p2_ots_license_is_checked():
    up = UP.replace("| LGPL-3.0-or-later |", "| GPL-3.0-only |", 1)
    assert up != UP
    assert any("license must be 'LGPL-3.0-or-later'" in p for p in probs(up=up))


def test_p2_a_name_with_ots_in_it_is_not_exempt():
    up = with_rows(row("leftpad ots", "tool", "1", "GPL-3.0-only"))
    assert any("leftpad ots: license 'GPL-3.0-only'" in p for p in probs(up=up))
    up2 = with_rows(
        row("opentimestamps-client", "dependency", "1", "LGPL-3.0-or-later")
    )
    assert any("only with role 'tool'" in p for p in probs(up=up2))


# ---- P2 malformed rows -------------------------------------------------------------


def test_p2_wrong_cell_count_fails():
    up = with_rows(row("torch", "environment", "2.14.1", "GPL-3.0", cells=6))
    out = probs(up=up)
    assert any("6 cells, the header has 8" in p for p in out), out


def test_p2_a_row_after_a_blank_line_is_not_ignored():
    up = UP.rstrip("\n") + "\n\n" + row("x", "dependency", "1", "GPL-3.0") + "\n"
    out = probs(up=up)
    assert any("outside a recognized table" in p for p in out), out


def test_p2_empty_required_cells_fail():
    up = with_rows(row("empty-lic", "dependency", "1", ""))
    assert any("empty license cell" in p for p in probs(up=up)), probs(up=up)
