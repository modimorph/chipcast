"""Issue #2: the pre-launch checklist (`runners/preflight.py`) fails closed and prints no secret."""

from __future__ import annotations

import importlib.util
import stat
import sys
from pathlib import Path

import pytest
from ledger_support import no_socket  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.usefixtures("no_socket")


@pytest.fixture(scope="module")
def pre():
    spec = importlib.util.spec_from_file_location(
        "preflight_checklist", ROOT / "runners" / "preflight.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_script_is_executable_and_lists_its_checks_in_the_docstring(pre):
    mode = (ROOT / "runners" / "preflight.py").stat().st_mode
    assert mode & stat.S_IXUSR
    for word in ("modal", "toml", "origin/main", "spend", "sigstore", "image"):
        assert word in pre.__doc__


def test_modal_that_does_not_import_is_a_fail_with_the_command_to_use(pre, monkeypatch):
    monkeypatch.setitem(sys.modules, "modal", None)
    ok, detail = pre.check_modal_import()
    assert not ok and "uv run --with modal==" in detail


def test_a_wrong_client_version_is_a_fail(pre, monkeypatch):
    import types

    monkeypatch.setitem(
        sys.modules, "modal", types.SimpleNamespace(__version__="0.0.1")
    )
    ok, detail = pre.check_modal_import()
    assert not ok and "0.0.1" in detail


def test_a_missing_token_file_is_a_fail_and_the_message_never_names_a_token(
    pre, tmp_path
):
    ok, detail = pre.check_modal_profile(home=tmp_path)
    assert not ok and ".modal.toml is missing" in detail
    assert "token_secret" not in detail and "ak-" not in detail


def test_the_h100_route_and_the_image_pass_and_a_plain_h100_would_not(pre):
    ok, detail = pre.check_route_and_image("h100_sxm")
    assert ok and "H100!" in detail and "pydantic==" in detail
    ok, detail = pre.check_route_and_image("rtx4090")
    assert not ok and "no Modal route" in detail


def test_one_broken_check_does_not_hide_the_others(pre, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        pre, "check_modal_import", lambda: (_ for _ in ()).throw(KeyError("x"))
    )
    monkeypatch.setattr(pre, "check_modal_profile", lambda: (True, "fine"))
    for name in (
        "check_tree_clean",
        "check_config_at_head",
        "check_ots",
    ):
        monkeypatch.setattr(pre, name, lambda: (True, "fine"))
    monkeypatch.setattr(pre, "check_route_and_image", lambda chip: (True, "fine"))
    monkeypatch.setattr(pre, "check_function_serializes", lambda chip: (True, "fine"))
    monkeypatch.setattr(pre, "check_freeze", lambda chip, f: (False, "no freeze"))
    monkeypatch.setattr(pre, "check_spend", lambda *a: (True, "fine"))
    args = SimpleNamespace(
        chip="h100_sxm",
        freeze_id="f",
        run_id="r",
        question="q",
        network=False,
        run_gates=False,
    )
    got = dict(pre.run_checks(args))
    assert got["modal import"][0] is False and "KeyError" in got["modal import"][1]
    assert got["freeze"] == (False, "no freeze") and got["modal profile"][0] is True
