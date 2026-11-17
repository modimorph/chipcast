"""S10: check_no_secrets. Fake tokens are built at run time so no literal sits in the repo."""

from __future__ import annotations

import check_no_secrets
from gate_support import GateRepo

BODY = "x7Kq9ZtR2mLw4VbN8cJf3HdY6sPa1UeG0oXi"  # 36 characters, not a real credential


def fake_github_token(prefix: str = "ghp") -> str:
    return prefix + "_" + BODY


def fake_modal_id() -> str:
    return "ak" + "-" + BODY[:24]


def test_clean_repo_passes_every_part():
    r = GateRepo({"a.py": "x = 1\n"})
    problems, notes = check_no_secrets.check(r.ctx())
    assert problems == [] and notes


def test_a_fake_ghp_token_in_a_commit_fails_content_scan_and_gitleaks():
    r = GateRepo({"a.py": "x = 1\n"})
    r.write("notes.txt", f"token = {fake_github_token()}\n")
    r.commit("add a token")
    problems, _ = check_no_secrets.check(r.ctx())
    text = "\n".join(problems)
    assert "GitHub token" in text and "notes.txt:1" in text  # tracked-file scan
    assert "gitleaks reported leaks" in text  # diff scan
    assert BODY not in text  # the value is never printed


def test_every_github_prefix_and_the_modal_id_are_caught(tmp_path):
    f = tmp_path / "f.txt"
    for p in ("gho", "ghs", "ghu", "ghr"):
        f.write_text(fake_github_token(p))
        assert check_no_secrets.content_problems(tmp_path, ["f.txt"]), p
    f.write_text("github_pat_" + BODY)
    assert check_no_secrets.content_problems(tmp_path, ["f.txt"])
    f.write_text(fake_modal_id())
    assert "Modal token id" in check_no_secrets.content_problems(tmp_path, ["f.txt"])[0]
    f.write_text("-----BEGIN OPENSSH " + "PRIVATE KEY-----\n")
    assert check_no_secrets.content_problems(tmp_path, ["f.txt"])
    f.write_text("as-is, a plain sentence with the word oak-tree in it\n")
    assert check_no_secrets.content_problems(tmp_path, ["f.txt"]) == []


def test_secret_looking_tracked_names_fail_with_the_tsa_chain_exception():
    bad = [
        ".env",
        ".env.local",
        "a/b.pem",
        "keys/id.key",
        "x.p12",
        ".modal.toml",
        "credentials.json",
        "sub/credentials",
    ]
    assert len(check_no_secrets.name_problems(bad)) == len(bad)
    ok = [
        ".env.example",
        "ledger/witness/tsa-chain/sigstore-2026-11-17.pem",
        "gates/check_no_secrets.py",
        "README.md",
    ]
    assert check_no_secrets.name_problems(ok) == []


def test_a_tracked_file_that_gitignore_ignores_fails():
    r = GateRepo({".gitignore": "*secret*\n", "a.py": "x = 1\n"})
    r.write("my_secret_notes.txt", "hello\n")
    # force-add a file the ignore list names (this is what a careless `git add -f` does)
    from gate_support import sh

    sh(r.root, "git", "add", "-f", "my_secret_notes.txt")
    r.commit("force add")
    problems = check_no_secrets.ignored_but_tracked(r.root)
    assert problems and "my_secret_notes.txt" in problems[0]


def test_a_tracked_dotenv_file_fails_the_gate():
    r = GateRepo({"a.py": "x = 1\n"})
    r.write(".env", "FOO=bar\n")
    r.commit("env")
    assert any(".env" in p for p in check_no_secrets.check(r.ctx())[0])


def test_history_mode_scans_commits_before_the_base():
    r = GateRepo({"a.py": "x = 1\n"})
    r.write("old.txt", f"token = {fake_github_token()}\n")
    r.commit("old leak")
    from gate_support import sh

    sh(r.root, "git", "tag", "-f", "base")  # the leak is now before the base
    r.write("b.py", "y = 2\n")
    r.commit("later")
    assert not any("gitleaks" in p for p in check_no_secrets.gitleaks_problems(r.ctx()))
    assert any(
        "gitleaks" in p for p in check_no_secrets.gitleaks_problems(r.ctx(history=True))
    )


def test_missing_or_wrong_gitleaks_fails_closed(monkeypatch):
    r = GateRepo({"a.py": "x = 1\n"})
    monkeypatch.setattr(check_no_secrets.shutil, "which", lambda _: None)
    assert "not on PATH" in check_no_secrets.gitleaks_problems(r.ctx())[0]
