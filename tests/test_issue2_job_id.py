"""Issue #2, found by the first real H100 launch (20 Nov 2026): the app id exists only once
`app.run()` has started. The payload was built before that, so every measurement line carried the
run id as its job id, `settle` could not find the app in the provider answer, and all 110 records
settled with order_witness=self. The fakes of the first tests had an app id from the start, which
hid it. These tests use an app whose id appears only inside `run()`, like Modal's."""

from __future__ import annotations

import base64
import contextlib
from types import SimpleNamespace

import pytest
from ledger_support import no_socket  # noqa: F401
from test_issue2_modal_path import (
    good_remote,
    jsonl_bytes,
    launch_world,
    minutes,
    provider_answer,
    stamp,
    stored,
)
from test_spend import H100, ROUTES, Q, _launch_args

from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")


class LateIdApp:
    """`app_id` is empty until `run()` is entered, as on Modal."""

    def __init__(self, real_id: str = "ap-123") -> None:
        self.app_id = ""
        self._real = real_id

    @contextlib.contextmanager
    def run(self):
        self.app_id = self._real
        yield self


def use_app(monkeypatch, mod, app, fn):
    monkeypatch.setattr(
        mod, "build_app", lambda routes, name, timeout_s=None: (app, {"h100_sxm": fn})
    )


def test_the_function_gets_the_app_id_that_exists_only_after_run_starts(
    monkeypatch, tmp_path, capsys
):
    seen = {}

    def remote(w, fr, tmp, payload):
        seen.update(payload)
        # the container writes the app id it was given into every line, as run_suite does
        data = jsonl_bytes(fr, payload["run_id"], job_id=payload["app_id"])
        w.tsa.set_time(minutes(10))
        ctsr = stamp(w.net, tmp, data)
        provider_answer(w, fr, minutes(5), job_id=payload["app_id"])
        w.tsa.set_time(minutes(11))
        return {
            "rc": 0,
            "jsonl_b64": base64.b64encode(data).decode(),
            "tsr_b64": base64.b64encode(ctsr).decode(),
        }

    mod, w, fr, gate = launch_world(monkeypatch, tmp_path, remote=remote)
    fn = SimpleNamespace(remote=lambda payload: remote(w, fr, tmp_path, payload))
    use_app(monkeypatch, mod, LateIdApp(), fn)
    rc = mod.launch(
        _launch_args(w, question=Q, run_id="h100-j", yes_spend=True), H100, ROUTES, gate
    )
    cap = capsys.readouterr()
    assert rc == 0, (cap.out, cap.err)
    assert seen["app_id"] == "ap-123"  # not "" and not the run id
    assert all(stored(w, "h100-j").values())
    (res,) = settle_run(w.led, fr.freeze_id, "h100-j", publish=False, net=w.net)
    assert res.ok and res.order_witness == "provider"  # failed on the real run


def test_an_app_without_an_id_stops_before_the_paid_call(monkeypatch, tmp_path, capsys):
    called = []
    mod, w, _fr, gate = launch_world(monkeypatch, tmp_path, remote=good_remote)
    fn = SimpleNamespace(remote=lambda payload: called.append(payload))
    use_app(monkeypatch, mod, LateIdApp(real_id=""), fn)
    with pytest.raises(RuntimeError, match="no id yet"):
        mod.launch(
            _launch_args(w, question=Q, run_id="h100-k", yes_spend=True),
            H100,
            ROUTES,
            gate,
        )
    assert called == []  # the function was never called
    assert "RUN FAILED after booking" in capsys.readouterr().err


def test_lines_with_another_job_id_are_not_stored(monkeypatch, tmp_path, capsys):
    def remote(w, fr, tmp, payload):
        data = jsonl_bytes(fr, payload["run_id"], job_id=payload["run_id"])  # the bug
        w.tsa.set_time(minutes(10))
        ctsr = stamp(w.net, tmp, data)
        provider_answer(w, fr, minutes(5))
        w.tsa.set_time(minutes(11))
        return {
            "rc": 0,
            "jsonl_b64": base64.b64encode(data).decode(),
            "tsr_b64": base64.b64encode(ctsr).decode(),
        }

    mod, w, _fr, gate = launch_world(monkeypatch, tmp_path, remote=remote)
    rc = mod.launch(
        _launch_args(w, question=Q, run_id="h100-m", yes_spend=True), H100, ROUTES, gate
    )
    err = capsys.readouterr().err
    assert rc == 6 and "not the app id" in err
    assert (w.repo / "runs" / "h100-m" / "measurements.jsonl").exists()
    assert not any(stored(w, "h100-m").values())
