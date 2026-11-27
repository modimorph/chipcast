"""`chipcast try` part B1b (issue #65): hardened git reads, and the command-error tests moved from B1. Temp dirs only."""

import os

import pytest
import test_issue65_try_cli as b1

from chipcast import try_loop as tl
from chipcast.freeze_order import truth

fails, git = b1.fails, b1.git
go, real = b1.go, b1.real  # the B1 fixtures, reused as they are


# Moved here unchanged from the previous PR (line budget): command-boundary errors.
@pytest.mark.parametrize("text, msg", [("", "empty"), (None, "held out")])
def test_odd_id_lists_give_one_line_and_read_nothing(go, tmp_path, capsys, text, msg):
    f = tmp_path / "ids.txt"
    f.write_text(min(truth()[1]) + "\n" if text is None else text)
    assert msg in fails(go, capsys, "--ids", str(f)) and go.loads == 0
    for ids in ("/no/such/file", str(tmp_path)):  # missing; a directory
        assert "cannot read the id list" in fails(go, capsys, "--ids", ids)


@pytest.mark.parametrize("args", [[], ["--candidate"], ["--candidate", "x", "--nope"]])
def test_usage_errors_are_one_line(args, capsys):
    assert tl.main(args) == 2
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1 and err.startswith("chipcast try: ")


@pytest.mark.parametrize(
    "exc", [OSError("gone\nsecond line"), StopIteration(), KeyError("k")]
)
def test_unexpected_failures_are_one_line(go, monkeypatch, capsys, exc):
    def boom(led, ids):
        raise exc

    monkeypatch.setattr(tl, "load_rows", boom)
    fails(go, capsys)


@pytest.mark.parametrize("root", ["/no/such/dir", __file__])
def test_a_missing_or_unreadable_ledger_root_is_one_line(go, capsys, root):
    assert (
        "no ledger checkout at" in fails(go, capsys, "--ledger-root", root)
        and go.loads == 0
    )


def test_git_runs_in_a_fixed_environment_and_starts_no_hook(
    go, real, monkeypatch, tmp_path
):
    git(real, "config", "core.fsmonitor", f"echo x > {tmp_path / 'ran'} #")
    monkeypatch.setenv("GIT_INDEX_FILE", str(real / "ledger/m.jsonl"))
    monkeypatch.setenv("GIT_DIR", str(tmp_path))
    assert go() == 0 and not (tmp_path / "ran").exists()


def test_git_missing_from_path_is_one_line(go, real, capsys, monkeypatch):
    monkeypatch.setenv("PATH", "/no/such/dir")
    assert "git cannot run" in fails(go, capsys)


def test_the_line_names_the_commit_the_cards_come_from(go, real, capsys, monkeypatch):
    assert go() == 0 and "cards: commit not determined" in capsys.readouterr().out
    monkeypatch.setattr(tl, "REPO", real)
    (real / "research").mkdir()  # the later attempts log lives under REPO
    (real / "cards").mkdir()
    (real / "cards/x.yaml").write_text("a: 1\n")
    assert (
        go() == 0
        and f"cards: {git(real, 'rev-parse', 'HEAD')[:12]} dirty\n"
        in capsys.readouterr().out
    )


def test_a_closed_stdout_pipe_exits_quietly(go, capsys, monkeypatch):
    r, w = os.pipe()
    os.close(r)
    monkeypatch.setattr("sys.stdout", os.fdopen(w, "w", buffering=1))
    assert go() == 0
    assert capsys.readouterr().err == ""


def test_the_unit_error_line_names_the_row_and_echoes_no_value():
    row = tl.Row("c", "w9", "f", "k", 123.456)
    with pytest.raises(tl.TryError) as e:
        tl.evaluate([row], lambda r: 5.0, lambda r: 1.234e-9)
    t = str(e.value)
    assert "123.456" not in t and "1.234e-09" not in t
    assert "candidate" in t and "w9" in t and "within 1e6x of the measured" in t


def test_the_help_and_the_line_say_the_ref_is_local_and_movable(go, real, capsys):
    assert go() == 0 and "not proof against the server" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        tl.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "LOCAL origin/ledger ref" in text and "moved by hand" in text


def test_a_tag_named_like_the_remote_ref_does_not_stand_in_for_it(go, real, capsys):
    git(real, "update-ref", "-d", b1.REF)
    git(real, "tag", b1.REF, "HEAD")  # refs/tags/refs/remotes/origin/ledger
    assert go() == 5 and "no origin/ledger ref" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["replace", "grafts"])
def test_replace_refs_and_grafts_give_unverified_source(go, real, capsys, kind):
    if kind == "replace":
        git(real, "commit", "-q", "--allow-empty", "-m", "2")
        git(real, "update-ref", b1.REF, "HEAD")
        git(real, "replace", "HEAD~1", "HEAD")
    else:
        (real / ".git/info").mkdir(exist_ok=True)
        (real / ".git/info/grafts").write_text("")
    assert go() == 5
    assert f"{kind}" in capsys.readouterr().out
