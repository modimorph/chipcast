"""Issue #2: the Modal result goes through the same checks as `store-run`, the raw provider answer
is captured while the app is listed, the image has every package the container imports, and the
`modal` client is pinned in one place."""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import re
import shutil
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import measurement_dict
from ledger_support import T0, FakeNet, World, no_socket, sh  # noqa: F401
from test_spend import H100, ROUTES, Q, _launch_args, _modal_app_module
from tsa_fake import FakeTSA

from chipcast import runner_gate
from chipcast.loop import LoopError, store_run
from chipcast.schema import canonical_bytes
from chipcast.settle import settle_run
from chipcast.witness import tsa_stamp

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.usefixtures("no_socket")
WID = "gemm_bf16.4096x4096x4096"


def minutes(n: int) -> dt.datetime:
    return T0 + dt.timedelta(minutes=n)


def jsonl_bytes(fr, run_id="run-001", job_id="ap-123") -> bytes:
    d = measurement_dict(
        run_id=run_id,
        freeze_id=fr.freeze_id,
        freeze_sha=fr.commit,
        provider_job={
            "provider": "modal",
            "job_id": job_id,
            "api": "modal app list --json",
        },
    )
    return canonical_bytes(d) + b"\n"


def stamp(net: FakeNet, tmp: Path, data: bytes, name: str = "x.jsonl") -> bytes:
    f = tmp / name
    f.write_bytes(data)
    return tsa_stamp(net, f).read_bytes()


def provider_answer(w: World, fr, start: dt.datetime, job_id="ap-123") -> bytes:
    w.net.modal_apps = [
        {
            "app_id": job_id,
            "description": w.app_name(fr),
            "created_at": start.isoformat(sep=" ", timespec="seconds"),
            "state": "ephemeral",
        }
    ]
    return w.net.run(["modal", "app", "list", "--json"]).stdout.encode()


def stored(w: World, run_id="run-001") -> dict[str, bool]:
    names = {
        "jsonl": f"ledger/measurements/h100_sxm/{run_id}.jsonl",
        "tsr": f"ledger/measurements/h100_sxm/{run_id}.tsr",
        "ots": f"ledger/measurements/h100_sxm/{run_id}.ots",
        "container": f"ledger/measurements/h100_sxm/{run_id}.container.tsr",
        "raw": f"ledger/witness/provider/{run_id}.json",
        "raw_tsr": f"ledger/witness/provider/{run_id}.tsr",
    }
    return {k: w.led.path(*v.split("/")).exists() for k, v in names.items()}


# ------------------------------------------------------------ store_run on the Modal path


def test_a_good_modal_result_stores_both_tokens_the_ots_proof_and_the_raw_answer(
    tmp_path,
):
    w = World()
    fr = w.freeze(T0)
    data = jsonl_bytes(fr)
    w.tsa.set_time(minutes(10))
    ctsr = stamp(w.net, tmp_path, data)  # stamped inside the provider's machine
    raw = provider_answer(w, fr, minutes(5))
    w.tsa.set_time(minutes(11))  # the host stamps later
    f = tmp_path / "measurements.jsonl"
    f.write_bytes(data)
    t_end, ots_ok = store_run(
        w.led, w.net, "h100_sxm", "run-001", f, container_tsr=ctsr, provider_raw=raw
    )
    assert t_end == minutes(11) and ots_ok
    assert all(stored(w).values()), stored(w)
    assert (
        w.led.path(
            "ledger", "measurements", "h100_sxm", "run-001.container.tsr"
        ).read_bytes()
        == ctsr
    )
    assert w.led.remote_head() == w.led.head()
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    assert res.ok and res.order_witness == "provider"
    # both are UTC `...Z` strings of one shape, so they compare in time order
    assert res.t_start_provider and res.t_freeze_tsa < res.t_start_provider


def test_a_token_from_another_authority_is_refused_and_nothing_is_stored(tmp_path):
    w = World()
    fr = w.freeze(T0)
    data = jsonl_bytes(fr)
    foreign = FakeNet(FakeTSA(now=minutes(10), cn="not-sigstore"))
    bad = stamp(foreign, tmp_path, data)
    head = w.led.head()
    f = tmp_path / "m.jsonl"
    f.write_bytes(data)
    w.tsa.set_time(minutes(11))
    with pytest.raises(LoopError, match="in-container token does not verify"):
        store_run(w.led, w.net, "h100_sxm", "run-001", f, container_tsr=bad)
    assert w.led.head() == head
    assert not any(stored(w).values())


def test_a_token_over_other_bytes_is_refused(tmp_path):
    w = World()
    fr = w.freeze(T0)
    w.tsa.set_time(minutes(10))
    other = stamp(w.net, tmp_path, b"something else\n", "o.jsonl")
    f = tmp_path / "m.jsonl"
    f.write_bytes(jsonl_bytes(fr))
    w.tsa.set_time(minutes(11))
    with pytest.raises(LoopError, match="in-container token does not verify"):
        store_run(w.led, w.net, "h100_sxm", "run-001", f, container_tsr=other)
    assert not any(stored(w).values())


def test_a_container_token_later_than_the_host_token_is_refused(tmp_path):
    w = World()
    fr = w.freeze(T0)
    data = jsonl_bytes(fr)
    w.tsa.set_time(minutes(20))
    late = stamp(w.net, tmp_path, data)
    f = tmp_path / "m.jsonl"
    f.write_bytes(data)
    w.tsa.set_time(minutes(11))
    with pytest.raises(LoopError, match="later than the host token"):
        store_run(w.led, w.net, "h100_sxm", "run-001", f, container_tsr=late)
    assert not any(stored(w).values())


def test_without_the_extra_inputs_store_run_is_what_it_was(tmp_path):
    w = World()
    fr = w.freeze(T0)
    f = tmp_path / "m.jsonl"
    f.write_bytes(jsonl_bytes(fr))
    w.tsa.set_time(minutes(11))
    store_run(w.led, w.net, "h100_sxm", "run-001", f)
    s = stored(w)
    assert s["jsonl"] and s["tsr"] and s["ots"]
    assert not s["container"] and not s["raw"] and not s["raw_tsr"]


# ------------------------------------------------------------ the raw provider answer


def test_capture_provider_answer_returns_the_raw_bytes_only_for_this_app():
    mod = _modal_app_module()
    w = World()
    fr = w.freeze(T0)
    raw = provider_answer(w, fr, minutes(5))
    got, note = mod.capture_provider_answer(w.net, "ap-123", w.app_name(fr))
    assert got == raw and "2026-11-17T12:05:00Z" in note
    got, note = mod.capture_provider_answer(w.net, "ap-999", w.app_name(fr))
    assert got is None and "not in the answer" in note
    got, note = mod.capture_provider_answer(w.net, "ap-123", "chipcast-other")
    assert got is None and "another name" in note


def test_capture_provider_answer_never_raises():
    mod = _modal_app_module()

    class Boom:
        def run(self, argv, cwd=None):
            raise RuntimeError("no cli")

    got, note = mod.capture_provider_answer(Boom(), "ap-1", "n")
    assert got is None and "no cli" in note

    class Failing:
        def run(self, argv, cwd=None):
            from chipcast.witness import CmdResult

            return CmdResult(2, "", "token rejected")

    got, note = mod.capture_provider_answer(Failing(), "ap-1", "n")
    assert got is None and "exited 2" in note


# ------------------------------------------------------------ launch, end to end with fakes


def launch_world(monkeypatch, tmp_path, *, remote):
    """A launch in a throwaway repo with committed config, a fake Modal and the fake network."""
    mod = _modal_app_module()
    w = World()
    (w.repo / "config").mkdir()
    for n in ("budget.yaml", "chips.yaml"):
        shutil.copy(ROOT / "config" / n, w.repo / "config" / n)
    sh(w.repo, "git", "add", "config")
    sh(w.repo, "git", "commit", "-q", "-m", "config")
    mod.ROOT = w.repo
    fr = w.freeze(T0)
    gate = SimpleNamespace(
        freeze_id=fr.freeze_id, app_name=w.app_name(fr), freeze_sha=fr.commit
    )
    monkeypatch.setattr("chipcast.witness.RealNet", lambda **k: w.net)
    monkeypatch.setattr(
        "chipcast.ledger.Ledger.open", classmethod(lambda cls, p, *a, **k: w.led)
    )
    monkeypatch.setitem(
        sys.modules,
        "modal",
        types.SimpleNamespace(enable_output=lambda: contextlib.nullcontext()),
    )
    fn = SimpleNamespace(remote=lambda payload: remote(w, fr, tmp_path, payload))
    app = SimpleNamespace(app_id="ap-123", run=lambda: contextlib.nullcontext())
    monkeypatch.setattr(
        mod, "build_app", lambda routes, name, timeout_s=None: (app, {"h100_sxm": fn})
    )
    return mod, w, fr, gate


def good_remote(w, fr, tmp_path, payload):
    assert payload["app_id"] == "ap-123" and payload["freeze_sha"] == fr.commit
    data = jsonl_bytes(fr, payload["run_id"])
    w.tsa.set_time(minutes(10))
    ctsr = stamp(w.net, tmp_path, data)
    provider_answer(w, fr, minutes(5))  # the app is listed from now on
    w.tsa.set_time(minutes(11))
    return {
        "rc": 0,
        "jsonl_b64": base64.b64encode(data).decode(),
        "tsr_b64": base64.b64encode(ctsr).decode(),
        "stderr": "ENVINFO {}\n",
    }


def test_launch_stores_the_result_like_store_run_and_settles_with_a_provider_witness(
    monkeypatch, tmp_path, capsys
):
    mod, w, fr, gate = launch_world(monkeypatch, tmp_path, remote=good_remote)
    rc = mod.launch(
        _launch_args(w, question=Q, run_id="h100-a", yes_spend=True), H100, ROUTES, gate
    )
    cap = capsys.readouterr()
    out = cap.out
    assert rc == 0, (out, cap.err)
    assert all(stored(w, "h100-a").values()), stored(w, "h100-a")
    assert "provider answer while listed: created_at" in out
    run_dir = w.repo / "runs" / "h100-a"
    assert (run_dir / "provider_at_stop.json").exists()
    assert (run_dir / "notes.log").read_text().startswith("ENVINFO")
    (res,) = settle_run(w.led, fr.freeze_id, "h100-a", publish=False, net=w.net)
    assert res.ok and res.order_witness == "provider"
    assert w.led.remote_head() == w.led.head()


def test_launch_keeps_the_bytes_and_stops_when_the_container_token_is_bad(
    monkeypatch, tmp_path, capsys
):
    def bad_remote(w, fr, tmp, payload):
        res = good_remote(w, fr, tmp, payload)
        foreign = FakeNet(FakeTSA(now=minutes(10), cn="not-sigstore"))
        res["tsr_b64"] = base64.b64encode(
            stamp(foreign, tmp, base64.b64decode(res["jsonl_b64"]), "f.jsonl")
        ).decode()
        return res

    mod, w, _fr, gate = launch_world(monkeypatch, tmp_path, remote=bad_remote)
    rc = mod.launch(
        _launch_args(w, question=Q, run_id="h100-b", yes_spend=True), H100, ROUTES, gate
    )
    err = capsys.readouterr().err
    assert rc == 6 and "STORE REFUSED" in err and "do not launch again" in err
    assert (w.repo / "runs" / "h100-b" / "measurements.jsonl").exists()
    assert not any(stored(w, "h100-b").values())


def test_launch_says_what_to_do_when_the_function_fails_after_booking(
    monkeypatch, tmp_path, capsys
):
    def boom(w, fr, tmp, payload):
        raise RuntimeError("function timed out")

    mod, w, _fr, gate = launch_world(monkeypatch, tmp_path, remote=boom)
    with pytest.raises(RuntimeError, match="timed out"):
        mod.launch(
            _launch_args(w, question=Q, run_id="h100-c", yes_spend=True),
            H100,
            ROUTES,
            gate,
        )
    err = capsys.readouterr().err
    assert "RUN FAILED after booking" in err and "--close-run h100-c" in err
    assert "Do not launch again" in err


# ------------------------------------------------------------ image and client pins


def test_every_third_party_module_the_container_reaches_has_an_image_pin():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "preflight_under_test", ROOT / "runners" / "preflight.py"
    )
    pre = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pre)
    assert pre.missing_image_packages(ROOT / "src") == []
    # without the pydantic pin the function cannot even be loaded in the container
    # (found 20 Nov 2026 by unpickling it in an environment without pydantic)
    short = tuple(p for p in runner_gate.IMAGE_PIP_PINS if "pydantic" not in p)
    assert pre.missing_image_packages(ROOT / "src", short) == ["pydantic"]
    assert {"yaml", "pydantic", "rfc3161_client"} <= pre.container_third_party_imports(
        ROOT / "src", pre.ENTRY_MODULES
    )


def test_the_image_uses_the_one_pin_list_and_pydantic_matches_pyproject():
    text = (ROOT / "runners" / "modal_app.py").read_text()
    assert ".pip_install(*IMAGE_PIP_PINS)" in text
    pyproject = (ROOT / "pyproject.toml").read_text()
    m = re.search(r'"pydantic==([0-9.]+)"', pyproject)
    assert m and m.group(1) == runner_gate.PYDANTIC_PIN
    plan = runner_gate.modal_plan(H100, "chipcast-x", "f", "r")
    assert f"pydantic=={runner_gate.PYDANTIC_PIN}" in plan["image"]["pip"]


def test_the_modal_client_is_pinned_in_one_place_and_make_uses_it():
    mk = (ROOT / "Makefile").read_text()
    m = re.search(r"^MODAL_VERSION = (\S+)$", mk, re.MULTILINE)
    assert m and m.group(1) == runner_gate.MODAL_CLIENT_PIN
    out = subprocess.run(
        ["make", "-n", "bench-modal", "CHIP=h100_sxm", "FREEZE_ID=f", f"QUESTION={Q}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert (
        f"--with modal=={runner_gate.MODAL_CLIENT_PIN} python runners/modal_app.py"
        in out
    )
    header = (ROOT / "runners" / "modal_app.py").read_text()
    assert "uv run --frozen --with modal==<MODAL_CLIENT_PIN>" in header
    assert "1.6.3" in header and runner_gate.MODAL_CLIENT_PIN == "1.6.3"
    assert "modal==" not in (ROOT / "pyproject.toml").read_text()  # not a dependency
    assert runner_gate.modal_plan(H100, "n", "f", "r")["modal_client"].startswith(
        f"modal=={runner_gate.MODAL_CLIENT_PIN}"
    )


def test_the_launch_still_exits_4_when_modal_cannot_import(monkeypatch, capsys):
    w = World()
    mod = _modal_app_module()
    monkeypatch.setitem(sys.modules, "modal", None)
    gate = SimpleNamespace(
        freeze_id="v0.h100_sxm.20261120T110000",
        app_name="chipcast-0123456789abcdef",
        freeze_sha="a" * 40,
    )
    rc = mod.launch(_launch_args(w, question=Q, yes_spend=True), H100, ROUTES, gate)
    assert rc == 4 and not w.led.path("ledger", "runs.jsonl").exists()
