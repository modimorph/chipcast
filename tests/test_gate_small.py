"""S10: check_trust_pin (N4), check_diff_budget, check_attribution, check_approval."""

from __future__ import annotations

import check_approval
import check_attribution
import check_diff_budget
import check_trust_pin
from gate_support import GateRepo, sh

# ------------------------------------------------------------------ N4


def scan(src: str):
    return check_trust_pin.scan_source("src/chipcast/x.py", src)


def test_trust_pin_allows_pass_throughs_and_signature_defaults():
    assert scan("def f(*, trust=SIGSTORE_TRUST):\n    return g(trust=trust)\n") == []
    assert scan("def f(led):\n    return g(1, trust=led.tsa_trust)\n") == []
    assert (
        scan("class L:\n    def m(self):\n        return g(tsa_trust=self.tsa_trust)\n")
        == []
    )
    assert scan("x = Ledger.open(repo)\n") == []


def test_trust_pin_refuses_a_chosen_trust_in_production_code():
    assert scan("x = verify(a, trust=TsaTrust(roots=1))\n")
    assert scan("x = Ledger.open(repo, tsa_trust=my_root)\n")
    assert scan("x = verify(a, trust=fake.trust())\n")
    assert scan("x = verify(a, trust=None)\n")


def test_trust_pin_on_the_real_tree_is_clean():
    from _common import Ctx
    from gate_support import ROOT

    problems, notes = check_trust_pin.check(Ctx(root=ROOT))
    assert problems == [] and "scanned" in notes[0]


def test_trust_pin_only_scans_production_folders():
    r = GateRepo(
        {
            "tests/t.py": "x = v(trust=Evil())\n",
            "src/chipcast/a.py": "x = v(trust=Evil())\n",
        }
    )
    problems, _ = check_trust_pin.check(r.ctx())
    assert len(problems) == 1 and problems[0].startswith("src/chipcast/a.py")


# ------------------------------------------------------------------ diff budget

PYPROJECT = (
    '[project]\nname = "x"\nversion = "0.1.0"\ndependencies = ["pydantic==2.14.2"]\n'
)


def test_diff_budget_counts_lines_outside_research_and_ignores_uv_lock():
    r = GateRepo({"pyproject.toml": PYPROJECT})
    r.write("research/big.jsonl", "x\n" * 5000)
    r.write("uv.lock", "y\n" * 5000)
    r.write("src/a.py", "z = 1\n" * 399)
    r.commit("ok")
    assert check_diff_budget.check(r.ctx())[0] == []
    r.write("src/b.py", "z = 1\n" * 2)
    r.commit("over")
    assert "401 changed lines" in check_diff_budget.check(r.ctx())[0][0]


def test_diff_budget_allows_one_new_runtime_dependency_not_two():
    r = GateRepo({"pyproject.toml": PYPROJECT})
    r.write(
        "pyproject.toml",
        PYPROJECT.replace('"pydantic==2.14.2"', '"pydantic==2.14.2", "rich==1.0"'),
    )
    r.commit("one")
    assert check_diff_budget.check(r.ctx())[0] == []
    r.write(
        "pyproject.toml",
        PYPROJECT.replace(
            '"pydantic==2.14.2"', '"pydantic==2.14.2", "rich==1.0", "attrs>=2"'
        ),
    )
    r.commit("two")
    assert "2 new runtime dependencies" in check_diff_budget.check(r.ctx())[0][0]


def test_diff_budget_build_phase_flag_is_explicit():
    r = GateRepo({"pyproject.toml": PYPROJECT})
    r.write("src/a.py", "z = 1\n" * 500)
    r.commit("big")
    assert check_diff_budget.check(r.ctx())[0]
    problems, notes = check_diff_budget.check(r.ctx(build_phase_flag=True))
    assert problems == [] and any("BUILD PHASE" in n for n in notes)


# ------------------------------------------------------------------ attribution

ME = {
    "GIT_AUTHOR_NAME": "modimorph",
    "GIT_AUTHOR_EMAIL": "101812544+modimorph@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "modimorph",
    "GIT_COMMITTER_EMAIL": "101812544+modimorph@users.noreply.github.com",
}


def commit_as(r: GateRepo, msg: str, **over):
    r.write(f"f{len(msg)}{abs(hash(msg)) % 999}.txt", msg)
    r.commit(msg, env={**ME, **over})


def attribution(r):
    return check_attribution.check(r.ctx())[0]


def test_modimorph_only_passes():
    r = GateRepo({"a": "1"})
    commit_as(r, "S10: gates")
    assert attribution(r) == []


def test_another_author_or_committer_fails():
    r = GateRepo({"a": "1"})
    commit_as(
        r, "by someone", GIT_AUTHOR_NAME="Someone", GIT_AUTHOR_EMAIL="s@example.com"
    )
    assert any("author is Someone" in p for p in attribution(r))
    r2 = GateRepo({"a": "1"})
    commit_as(
        r2,
        "committed by a bot",
        GIT_COMMITTER_NAME="bot",
        GIT_COMMITTER_EMAIL="b@example.com",
    )
    assert any("committer is bot" in p for p in attribution(r2))


def test_claude_or_anthropic_text_fails_anywhere_in_the_message():
    for msg in (
        "fix\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
        "fix\n\nGenerated with Claude Code",
        "fix\n\nsee https://claude.ai/code/session_1",
        "fix with ANTHROPIC help",
    ):
        r = GateRepo({"a": "1"})
        commit_as(r, msg)
        assert any("Claude/Anthropic text" in p for p in attribution(r)), msg


def test_github_web_committer_is_accepted_only_for_a_modimorph_author():
    r = GateRepo({"a": "1"})
    commit_as(
        r,
        "squash",
        GIT_COMMITTER_NAME="GitHub",
        GIT_COMMITTER_EMAIL="noreply@github.com",
    )
    assert attribution(r) == []
    r2 = GateRepo({"a": "1"})
    commit_as(
        r2,
        "web author",
        GIT_AUTHOR_NAME="GitHub",
        GIT_AUTHOR_EMAIL="noreply@github.com",
        GIT_COMMITTER_NAME="GitHub",
        GIT_COMMITTER_EMAIL="noreply@github.com",
    )
    assert attribution(r2)


def test_attribution_has_no_build_phase_relief():
    r = GateRepo({"a": "1"})
    commit_as(r, "x\n\nCo-Authored-By: Claude <c@anthropic.com>")
    assert check_attribution.check(r.ctx(build_phase_flag=True))[0]


def test_only_the_range_is_checked_not_the_history_before_the_base():
    r = GateRepo({"a": "1"})
    commit_as(r, "old\n\nCo-Authored-By: Claude <c@anthropic.com>")
    sh(r.root, "git", "tag", "-f", "base")
    commit_as(r, "new, clean")
    assert attribution(r) == []


# ------------------------------------------------------------------ approval

SHA = "a" * 40
OTHER = "b" * 40


def c(login, body, i=1):
    return {"id": i, "user": {"login": login}, "body": body}


def test_approval_needs_modimorph_and_the_exact_current_sha():
    assert check_approval.approved([c("modimorph", f"/approve {SHA}")], SHA)[0]
    assert check_approval.approved([c("modimorph", f"/approve {SHA}\n")], SHA)[
        0
    ]  # trailing newline


def test_approval_refuses_everything_else():
    no = check_approval.approved
    assert not no([], SHA)[0]
    assert not no([c("modimorph", f"/approve {OTHER}")], SHA)[0]  # stale: another head
    assert "earlier" in no([c("modimorph", f"/approve {OTHER}")], SHA)[1]
    assert not no([c("github-actions[bot]", f"/approve {SHA}")], SHA)[0]
    assert not no([c("someone", f"/approve {SHA}")], SHA)[0]
    assert not no([c("modimorph", f"please /approve {SHA}")], SHA)[0]
    assert not no([c("modimorph", f"/approve {SHA[:10]}")], SHA)[0]  # short sha
    assert not no([c("modimorph", f"/approve {SHA} thanks")], SHA)[0]
    assert not no([c("Modimorph", f"/approve {SHA}")], SHA)[0]  # exact login
    assert not no([c("modimorph", f"/approve {SHA}")], "abc")[0]  # bad head sha


def test_approval_cli_reads_a_comments_file(tmp_path, capsys):
    f = tmp_path / "c.json"
    import json

    f.write_text(json.dumps([c("modimorph", f"/approve {SHA}")]))
    assert check_approval.main(["--comments-file", str(f), "--sha", SHA]) == 0
    assert check_approval.main(["--comments-file", str(f), "--sha", OTHER]) == 1
    assert "FAIL check_approval" in capsys.readouterr().out
