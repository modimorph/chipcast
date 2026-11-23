"""Owner exception for protected paths and the diff budget (DECISIONS 20 Nov 2026)."""

from __future__ import annotations

import importlib.util
import json

import check_exception as ce
import pytest
import run_gates
import yaml
from gate_support import ROOT, GateRepo, sh

PYPROJECT = '[project]\nname = "x"\nversion = "0.1.0"\ndependencies = ["pydantic==2"]\n'
FILES = {
    "pyproject.toml": PYPROJECT,
    "src/chipcast/score.py": "x = 1\n",
    "src/chipcast/report.py": "y = 1\n",
    "tests/test_a.py": "def test_a():\n    pass\n",
    "gates/check_x.py": "z = 1\n",
    ".github/workflows/gate.yml": "name: gate\n",
    "Makefile": "gate:\n",
    "CHANGELOG.md": "# log\n",
}
T0 = "2026-11-20T18:00:00Z"


def head(r: GateRepo) -> str:
    return sh(r.root, "git", "rev-parse", "HEAD").strip()


def comment(body, login="modimorph", i=1, updated=T0):
    return {
        "id": i,
        "user": {"login": login},
        "body": body,
        "created_at": T0,
        "updated_at": updated,
    }


def declare(paths, lines):
    return (
        "text\n\n```protected-exception\n"
        + "".join(f"{p}\n" for p in paths)
        + f"lines: {lines}\n```\n"
    )


def lines_of(r: GateRepo) -> int:
    return ce.evaluate(r.ctx(), [], "", head(r))["lines"]


def protected_pr():
    """A PR that edits one protected file (score.py) and nothing un-waivable."""
    r = GateRepo(FILES)
    r.write("src/chipcast/score.py", "x = 2\n")
    r.commit("edit score")
    return r


def grant(r):
    return [comment(f"/approve-protected {head(r)}")]


def verdict(r, comments, body=None):
    if body is None:
        body = declare(["src/chipcast/score.py"], lines_of(r))
    return ce.evaluate(r.ctx(), comments, body, head(r))


# ------------------------------------------------------------------ who, which sha, which comment


def test_an_ordinary_pr_needs_nothing_and_is_untouched():
    r = GateRepo(FILES)
    r.write("src/chipcast/report.py", "y = 2\n")
    r.commit("ordinary")
    v = ce.evaluate(r.ctx(), [], "", head(r))
    assert v["state"] == "success" and v["has_findings"] is False
    assert ce.description(v, head(r)) == "no protected change, nothing to waive"


def test_no_comment_leaves_a_protected_change_pending():
    v = verdict(protected_pr(), [])
    assert v["state"] == "pending" and "no `/approve-protected" in v["problems"][0]


def test_a_comment_by_another_login_or_a_bot_does_not_count():
    r = protected_pr()
    for login in ("someone", "github-actions[bot]", "Modimorph"):
        assert (
            verdict(r, [comment(f"/approve-protected {head(r)}", login)])["state"]
            == "pending"
        )


def test_a_comment_for_an_old_sha_does_not_count():
    r = protected_pr()
    old = head(r)
    r.write("src/chipcast/score.py", "x = 3\n")
    r.commit("new push")
    assert verdict(r, [comment(f"/approve-protected {old}")])["state"] == "pending"


def test_an_edited_comment_does_not_count_and_a_deleted_one_is_gone():
    r = protected_pr()
    edited = comment(f"/approve-protected {head(r)}", updated="2026-11-20T18:05:00Z")
    v = verdict(r, [edited])
    assert v["state"] == "pending" and "edited" in v["problems"][0]
    assert verdict(r, [])["state"] == "pending"  # deleted: the API no longer lists it


def test_plain_approve_or_a_loose_body_never_grants():
    r = protected_pr()
    sha = head(r)
    for body in (
        f"/approve {sha}",
        f"/approve-protected {sha[:10]}",
        f"/approve-protected {sha} please",
        f" /approve-protected {sha}",
        f"please /approve-protected {sha}",
    ):
        assert verdict(r, [comment(body)])["state"] == "pending", body
    assert verdict(r, [comment(f"/approve-protected {sha}\n")])["state"] == "success"


def test_text_in_the_pr_body_is_not_a_grant():
    r = protected_pr()
    body = (
        declare(["src/chipcast/score.py"], lines_of(r))
        + f"/approve-protected {head(r)}\n"
    )
    assert verdict(r, [], body)["state"] == "pending"


# ------------------------------------------------------------------ the declaration


def test_a_declaration_that_differs_from_the_diff_fails_even_with_the_grant():
    r = protected_pr()
    n = lines_of(r)
    bad = {
        "missing": declare([], n),
        "extra": declare(["src/chipcast/score.py", "src/chipcast/ledger.py"], n),
        "lines": declare(["src/chipcast/score.py"], n + 1),
        "none": "no block here",
        "two": declare(["src/chipcast/score.py"], n) * 2,
        "open": f"```protected-exception\nsrc/chipcast/score.py\nlines: {n}\n",
    }
    for name, body in bad.items():
        v = verdict(r, grant(r), body)
        assert v["state"] == "failure", name


def test_a_valid_grant_passes_and_lists_what_was_waived():
    r = protected_pr()
    v = verdict(r, grant(r))
    assert v["state"] == "success" and v["files"] == ["src/chipcast/score.py"]
    assert any(
        n.startswith("WAIVED src/chipcast/score.py: modified") for n in v["notes"]
    )
    d = ce.description(v, head(r))
    assert (
        d.startswith(f"waived for {head(r)[:10]}: 1 files")
        and "src/chipcast/score.py" in d
    )


def test_the_line_budget_is_waived_only_with_the_grant_and_the_exact_count():
    r = GateRepo(FILES)
    r.write("src/big.py", "z = 1\n" * 450)
    r.commit("big, not protected")
    sha = head(r)
    assert ce.evaluate(r.ctx(), [], declare([], 450), sha)["state"] == "pending"
    assert ce.evaluate(r.ctx(), grant(r), declare([], 449), sha)["state"] == "failure"
    v = ce.evaluate(r.ctx(), grant(r), declare([], 450), sha)
    assert v["state"] == "success"
    assert "WAIVED diff budget: 450 changed lines (budget 400)" in v["notes"]


# ------------------------------------------------------------------ never waived


@pytest.mark.parametrize(
    "path",
    ["gates/check_x.py", ".github/workflows/gate.yml", "Makefile", "gates/new.py"],
)
def test_verdict_code_stays_red_with_a_valid_grant(path):
    r = GateRepo(FILES)
    r.write(path, "changed\n")
    r.commit("edit verdict code")
    v = ce.evaluate(r.ctx(), grant(r), declare([path], lines_of(r)), head(r))
    assert v["state"] == "failure" and any("never waived" in p for p in v["problems"])


def test_deleting_or_renaming_a_test_stays_red_editing_one_is_waivable():
    r = GateRepo(FILES)
    sh(r.root, "git", "rm", "-q", "tests/test_a.py")
    r.commit("delete a test")
    v = ce.evaluate(r.ctx(), grant(r), declare(["tests/test_a.py"], 2), head(r))
    assert v["state"] == "failure"
    r = GateRepo(FILES)
    r.write("tests/test_a.py", "def test_a():\n    assert True\n")
    r.commit("edit a test")
    v = ce.evaluate(
        r.ctx(), grant(r), declare(["tests/test_a.py"], lines_of(r)), head(r)
    )
    assert v["state"] == "success"


def test_two_new_dependencies_stay_red_with_a_valid_grant():
    r = GateRepo(FILES)
    r.write(
        "pyproject.toml",
        PYPROJECT.replace('"pydantic==2"', '"pydantic==2", "a==1", "b==1"'),
    )
    r.commit("deps")
    v = ce.evaluate(r.ctx(), grant(r), declare([], lines_of(r)), head(r))
    assert v["state"] == "failure" and "dependencies" in v["problems"][0]


def test_a_checkout_at_another_sha_fails():
    r = protected_pr()
    v = ce.evaluate(r.ctx(), grant(r), "", "c" * 40)
    assert v["state"] == "failure" and "not cccccccccc" in v["problems"][0]


def test_other_gates_are_never_skipped_by_the_flag(capsys):
    assert run_gates.OWNER_WAIVABLE == ("check_protected", "check_diff_budget")
    r = protected_pr()
    run_gates.main(["--root", str(r.root), "--base", "base", "--owner-waived"])
    out = capsys.readouterr().out
    assert "SKIP check_protected" in out and "SKIP check_diff_budget" in out
    for name, _ in run_gates.GATES:
        if name not in run_gates.OWNER_WAIVABLE:
            assert f"OK   {name}" in out or f"FAIL {name}" in out, name
    run_gates.main(["--root", str(r.root), "--base", "base"])
    out = capsys.readouterr().out
    assert "SKIP check_" not in out and "FAIL check_protected" in out


# ------------------------------------------------------------------ CLI and status text


def test_cli_writes_the_status_file_and_exit_codes(tmp_path):
    r = protected_pr()
    cf, bf, sf = tmp_path / "c.json", tmp_path / "b.md", tmp_path / "s.json"
    bf.write_text(declare(["src/chipcast/score.py"], lines_of(r)))
    args = ["--root", str(r.root), "--base", "base", "--sha", head(r)]
    args += [
        "--comments-file",
        str(cf),
        "--body-file",
        str(bf),
        "--status-file",
        str(sf),
    ]
    cf.write_text("[]")
    assert ce.main(args) == 1
    assert json.loads(sf.read_text())["state"] == "pending"
    cf.write_text(json.dumps(grant(r)))
    assert ce.main(args) == 0
    s = json.loads(sf.read_text())
    assert (
        s["state"] == "success"
        and s["has_findings"] is True
        and len(s["description"]) <= 140
    )


def test_the_status_text_fits_and_points_to_the_run_log():
    v = {
        "state": "success",
        "files": [f"src/chipcast/m{i:02}.py" for i in range(30)],
        "lines": 999,
        "has_findings": True,
        "problems": [],
    }
    d = ce.description(v, "a" * 40)
    assert len(d) <= 140 and "more in the run log" in d and "src/chipcast/m00.py" in d


# ------------------------------------------------------------------ workflows: main's code only


def _wf(name):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())


def test_gate_runs_mains_exception_code_and_fails_without_a_grant():
    steps = _wf("gate.yml")["jobs"]["gate"]["steps"]
    pr = next(s for s in steps if s.get("if") == "github.event_name == 'pull_request'")
    run = pr["run"]
    assert 'git archive "origin/${DEFAULT_REF}" gates' in run
    assert 'python3 -I "${main_code}/gates/check_exception.py" --root .' in run
    assert "--owner-waived" in run and run.rstrip().endswith('exit "${ex}"')
    assert pr["env"]["DEFAULT_REF"] == "${{ github.event.repository.default_branch }}"


def test_no_workflow_runs_pull_request_target():
    for p in (ROOT / ".github").rglob("*.yml"):
        assert "pull_request_target" not in p.read_text(), p


def test_approval_posts_the_owner_exception_status_from_the_default_branch():
    wf = _wf("approval.yml")
    steps = wf["jobs"]["post-approval-status"]["steps"]
    assert steps[0]["with"]["ref"] == "${{ github.event.repository.default_branch }}"
    run = steps[-1]["run"]
    assert 'python3 -I gates/check_exception.py --root "${RUNNER_TEMP}/pr-head"' in run
    assert "context=owner-exception" in run and "gh run rerun" in run
    assert wf["permissions"]["actions"] == "write"


# ------------------------------------------------------------------ guard hook


def _guard():
    spec = importlib.util.spec_from_file_location(
        "chipcast_guard_exc", ROOT / ".claude" / "hooks" / "guard.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(
    "cmd",
    [
        "gh pr comment 5 --body '/approve-protected " + "a" * 40 + "'",
        "gh issue comment 5 -b '/approve-protected x'",
        "gh api repos/o/r/issues/5/comments -f body='/approve-protected x'",
        "gh api -X PATCH repos/o/r/issues/comments/9 -f body='/approve-protected x'",
        "gh api graphql -f query='mutation{addComment(input:{body:\"/approve-protected x\"})}'",
        "curl -X POST https://api.github.com/repos/o/r/issues/5/comments -d '/approve-protected x'",
        "gh api graphql -f query='mutation{addComment(input:{body:\"/approve x\"})}'",
    ],
)
def test_the_hook_blocks_posting_the_owner_commands(cmd):
    assert _guard().reasons(cmd, None), cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "gh pr view 5 --comments",
        "gh pr create --base main --body-file b.md",
        "gh api graphql -f query='{viewer{login}}'",
    ],
)
def test_the_hook_still_allows_reading_and_opening_prs(cmd):
    assert _guard().reasons(cmd, None) == [], cmd
