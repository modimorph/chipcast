"""S11: the workflow files parse, pin their actions, and use no provider secret."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted((ROOT / ".github").rglob("*.yml"))


def load(p: Path) -> dict:
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def triggers(p: Path) -> dict:
    d = load(p)
    return d.get("on") or d.get(True)  # YAML reads a bare `on` as the boolean True


def test_every_workflow_file_parses_and_the_expected_files_exist():
    names = {p.name for p in FILES}
    assert {
        "gate.yml",
        "acceptance.yml",
        "approval.yml",
        "ledger.yml",
        "release.yml",
        "action.yml",
    } <= names
    for p in FILES:
        assert isinstance(load(p), dict), p


def test_no_workflow_uses_a_secret_other_than_the_default_token():
    for p in FILES:
        text = p.read_text(encoding="utf-8")
        assert "secrets." not in text, f"{p.name} reads a secret"
        for token in re.findall(r"\$\{\{\s*([^}]*)\}\}", text):
            if "github.token" in token or "GITHUB_TOKEN" in token:
                continue
            assert not re.search(
                r"(modal|runpod|litellm|api[_-]?key|password)", token, re.IGNORECASE
            ), (p.name, token)


def test_every_remote_action_is_pinned_to_a_full_commit_sha():
    for p in FILES:
        for use in re.findall(
            r"^\s*-?\s*uses:\s*(\S+)", p.read_text(encoding="utf-8"), re.MULTILINE
        ):
            if use.startswith("./"):
                assert (ROOT / use.removeprefix("./")).is_dir() or "main-code" in use, (
                    use
                )
            else:
                assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", use), (
                    f"{p.name}: {use} is not pinned"
                )


def test_triggers_match_the_plan():
    g = triggers(ROOT / ".github/workflows/gate.yml")
    assert "pull_request" in g and g["push"]["branches"] == [
        "main"
    ]  # any base: no branch filter
    assert not (g["pull_request"] or {}).get("branches")
    assert "pull_request" in triggers(ROOT / ".github/workflows/acceptance.yml")
    assert triggers(ROOT / ".github/workflows/ledger.yml")["push"]["branches"] == [
        "ledger"
    ]
    assert triggers(ROOT / ".github/workflows/release.yml")["push"]["branches"] == [
        "main"
    ]
    a = triggers(ROOT / ".github/workflows/approval.yml")
    assert "issue_comment" in a and "pull_request" in a


def test_job_names_are_the_check_contexts_the_plan_names():
    assert list(load(ROOT / ".github/workflows/gate.yml")["jobs"]) == ["gate"]
    assert list(load(ROOT / ".github/workflows/acceptance.yml")["jobs"]) == [
        "acceptance"
    ]
    assert list(load(ROOT / ".github/workflows/ledger.yml")["jobs"]) == ["ledger"]
    appr = (ROOT / ".github/workflows/approval.yml").read_text()
    assert "context=approval" in appr  # a commit status, not a check run
    assert "default_branch" in appr  # PR code never runs in the approval job


def test_gate_runs_strict_on_pull_requests_and_with_relief_only_on_push():
    steps = load(ROOT / ".github/workflows/gate.yml")["jobs"]["gate"]["steps"]
    pr = next(s for s in steps if s.get("if") == "github.event_name == 'pull_request'")
    push = next(s for s in steps if s.get("if") == "github.event_name == 'push'")
    assert "--build-phase" not in pr["run"] and "--build-phase" in push["run"]
    assert "--history" in pr["run"]


def test_gitleaks_install_is_checksummed_and_pinned():
    text = (ROOT / ".github/actions/setup-chipcast/action.yml").read_text()
    assert (
        "8.30.1" in text
        and "sha256sum -c" in text
        and re.search(r"sha=[0-9a-f]{64}", text)
    )
