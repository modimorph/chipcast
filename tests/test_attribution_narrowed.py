"""18 Nov 2026: check_attribution matches real attribution only, not the bare words.

A path like `.claude/hooks/guard.py` or the phrase "the Claude Code guard hook" is ordinary text.
Each real attribution form, a foreign author and a foreign committer still fail.
"""

from __future__ import annotations

import re
import subprocess

import check_attribution
import pytest
from gate_support import ROOT, GateRepo

ME = {
    "GIT_AUTHOR_NAME": "modimorph",
    "GIT_AUTHOR_EMAIL": "101812544+modimorph@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "modimorph",
    "GIT_COMMITTER_EMAIL": "101812544+modimorph@users.noreply.github.com",
}


def problems(msg: str, **over) -> list[str]:
    r = GateRepo({"a": "1"})
    r.write("f.txt", msg)
    r.commit(msg, env={**ME, **over})
    return check_attribution.check(r.ctx())[0]


@pytest.mark.parametrize(
    "msg",
    [
        "S11: edit .claude/hooks/guard.py to block gh pr merge",
        "S11: the Claude Code guard hook blocks the call",
        "fix\n\nsee .claude/skills/chipcast-reinforce/SKILL.md and .claude/settings.json",
        "mention Anthropic and Claude in a sentence",
        "docs: the claude CLI reads CLAUDE.md",
        "note: a Co-Authored-By trailer is never used here",
    ],
)
def test_bare_words_and_claude_paths_pass(msg):
    assert problems(msg) == []


@pytest.mark.parametrize(
    "msg",
    [
        "fix\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
        "fix\n\nco-authored-by: Claude Opus 5.5 <x@example.com>",
        "fix\n\nCo-Authored-By: Anthropic bot <bot@example.com>",
        "fix\n\nmail me at someone@anthropic.com",
        "fix\n\nGenerated with [Claude Code](https://x.example)",
        "fix\n\nGenerated with Claude",
        "fix\n\nsee https://claude.ai/code/session_1",
        "fix\n\nsee https://docs.claude.com/en/docs",
    ],
)
def test_each_real_attribution_form_fails(msg):
    assert any("Claude/Anthropic text" in p for p in problems(msg)), msg


def test_a_foreign_author_fails():
    ps = problems("ok", GIT_AUTHOR_NAME="Claude", GIT_AUTHOR_EMAIL="c@example.com")
    assert any("author is Claude" in p for p in ps)


def test_a_foreign_committer_fails():
    ps = problems(
        "ok", GIT_COMMITTER_NAME="Someone", GIT_COMMITTER_EMAIL="s@example.com"
    )
    assert any("committer is Someone" in p for p in ps)


def test_an_anthropic_address_as_committer_fails():
    ps = problems(
        "ok", GIT_COMMITTER_NAME="Claude", GIT_COMMITTER_EMAIL="noreply@anthropic.com"
    )
    assert ps


def test_the_commit_msg_hook_strips_the_same_forms(tmp_path):
    hook = ROOT / "scripts" / "commit-msg.sh"
    assert hook.is_file()
    forms = [
        "Co-Authored-By: Claude <noreply@anthropic.com>",
        "co-authored-by: Anthropic <x@example.com>",
        "contact someone@anthropic.com",
        "Generated with [Claude Code](https://x.example)",
        "Generated with Claude",
        "see https://claude.ai/code/session_1",
        "see https://claude.com/x",
    ]
    keep = [
        "S11: edit .claude/hooks/guard.py",
        "the Claude Code guard hook",
        "a Co-Authored-By trailer is never used",
    ]
    f = tmp_path / "MSG"
    f.write_text("\n".join(["subject", "", *keep, *forms]) + "\n", encoding="utf-8")
    subprocess.run(["/bin/sh", str(hook), str(f)], check=True)
    out = f.read_text(encoding="utf-8")
    for line in keep:
        assert line in out
    for line in forms:
        assert line not in out
    assert not re.search(r"anthropic\.com|claude\.(ai|com)/", out, re.IGNORECASE)
