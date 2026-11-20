"""Issue #33: the README results table is generated from a ledger report and checked against it."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import check_readme_table
import pytest
from _common import Ctx
from gate_support import sh

from chipcast.readme_table import (
    ReadmeTableError,
    check_readme,
    render_table,
    rewrite_readme,
)

ROOT = Path(__file__).resolve().parents[1]
GOOD = {
    "tier": "T0",
    "predictor": "spec_roofline",
    "transfer_mode": "zero_shot",
    "class": "transferable",
    "kind": "all",
    "instr_match": "same",
    "n": 44,
    "n_families": 13,
    "status": "ok",
    "metrics": {
        "mdape_pct": 11.498965942055,
        "mdape_ci95_pct": [8.96426573577505, 16.33082498699111],
        "p90_abs_pct": 63.59972558808474,
    },
}
THIN = {
    **{k: v for k, v in GOOD.items() if k != "metrics"},
    "kind": "copy",
    "n": 3,
    "n_families": 1,
    "status": "INSUFFICIENT",
    "label": "INSUFFICIENT (n=3, families=1), do not trust",
}
ROUGH = {**GOOD, "predictor": "eff_transfer", "predictor_tier": "rough_prior"}
REPORT = {"cells": [GOOD, THIN, ROUGH]}


def make_repo(tmp_path: Path, report=REPORT) -> tuple[Path, str]:
    """A repo with `reports/r.json` committed (the ledger commit) and a README with the block."""
    repo = tmp_path / "repo"
    (repo / "reports").mkdir(parents=True)
    sh(repo, "git", "init", "-q", "-b", "main")
    (repo / "reports" / "r.json").write_text(json.dumps(report))
    sh(repo, "git", "add", "-A")
    sh(
        repo,
        "git",
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "--no-verify",
        "-m",
        "ledger",
    )
    sha = sh(repo, "git", "rev-parse", "HEAD").strip()[:12]
    (repo / "README.md").write_text(
        "# x\n\nintro\n\n"
        f"<!-- results-table:start report=r ledger={sha} -->\n"
        "<!-- results-table:end -->\n\ntail\n"
    )
    return repo, sha


def test_the_table_has_no_percentage_for_an_insufficient_cell_and_no_rough_prior():
    t = render_table(REPORT)
    lines = t.splitlines()
    assert len(lines) == 2 + 2  # head, rule, GOOD, THIN (ROUGH is left out)
    assert "eff_transfer" not in t
    assert "11.5% [9.0%, 16.3%] | 63.6%" in t
    thin = next(ln for ln in lines if "| copy |" in ln)
    assert "%" not in thin and "INSUFFICIENT (n=3, families=1)" in thin


def test_a_fresh_block_fails_then_write_fixes_then_a_hand_edit_fails(tmp_path):
    repo, _ = make_repo(tmp_path)
    readme = repo / "README.md"
    assert check_readme(repo, readme)  # an empty block is not the table
    assert rewrite_readme(repo, readme) is True
    assert check_readme(repo, readme) == []
    assert rewrite_readme(repo, readme) is False  # already current: no change
    text = readme.read_text()
    assert text.startswith("# x\n\nintro\n") and text.endswith("tail\n")
    # a hand edit of one number
    readme.write_text(text.replace("11.5%", "9.9%"))
    problems = check_readme(repo, readme)
    assert problems and "first difference" in problems[-1] and "9.9%" in problems[-1]
    assert rewrite_readme(repo, readme) is True
    assert check_readme(repo, readme) == []


def test_a_row_added_by_hand_fails(tmp_path):
    repo, _ = make_repo(tmp_path)
    readme = repo / "README.md"
    rewrite_readme(repo, readme)
    readme.write_text(
        readme.read_text().replace(
            "\n<!-- results-table:end -->",
            "| T1 | spec_roofline | zero_shot | transferable | all | same | 99 | 9 | 1.0% [0.5%, 2.0%] | 3.0% |\n<!-- results-table:end -->",
        )
    )
    assert check_readme(repo, readme)


def test_a_missing_or_malformed_block_is_an_error(tmp_path):
    repo, _ = make_repo(tmp_path)
    readme = repo / "README.md"
    readme.write_text("# no table here\n")
    with pytest.raises(ReadmeTableError, match="exactly one"):
        check_readme(repo, readme)
    readme.write_text(
        "<!-- results-table:start report=r -->\n<!-- results-table:end -->\n"
    )
    with pytest.raises(ReadmeTableError, match="malformed"):
        check_readme(repo, readme)


def test_a_ledger_commit_the_clone_lacks_fails_and_says_how_to_fetch(tmp_path):
    repo, sha = make_repo(tmp_path)
    readme = repo / "README.md"
    readme.write_text(readme.read_text().replace(sha, "deadbeefcafe"))
    with pytest.raises(ReadmeTableError, match="git fetch origin ledger"):
        check_readme(repo, readme)


def test_the_gate_reports_the_difference_and_passes_when_equal(tmp_path):
    repo, _ = make_repo(tmp_path)
    problems, _ = check_readme_table.check(Ctx(root=repo))
    assert problems  # the block is empty
    rewrite_readme(repo, repo / "README.md")
    problems, notes = check_readme_table.check(Ctx(root=repo))
    assert problems == [] and notes
    (repo / "README.md").unlink()
    assert check_readme_table.check(Ctx(root=repo))[0] == ["README.md not found"]


def test_run_gates_lists_the_readme_gate_and_the_repo_readme_has_one_block():
    import run_gates

    assert "check_readme_table" in [n for n, _ in run_gates.GATES]
    text = (ROOT / "README.md").read_text()
    assert text.count("<!-- results-table:start ") == 1
    assert text.count("<!-- results-table:end -->") == 1


def test_the_cli_checks_and_rewrites(tmp_path):
    repo, _ = make_repo(tmp_path)

    def run(*a):
        return subprocess.run(
            [sys.executable, "-m", "chipcast.cli", "readme-table", *a],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )

    bad = run()
    assert bad.returncode == 1 and "Traceback" not in bad.stderr
    assert bad.stderr.startswith("error: ")
    assert run("--write").returncode == 0
    ok = run()
    assert ok.returncode == 0 and "equals the ledger report" in ok.stdout
