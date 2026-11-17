"""P1-1 (b): the cited provider app must carry the manifest hash in its name (S8).

Also pins the real shape of `modal app list --json` as read from the modal 1.6.2 client source.
"""

from __future__ import annotations

import datetime as dt
import json

from ledger_support import T0, World

from chipcast.schema import sha256_hex
from chipcast.witness import (
    app_name_for_manifest,
    parse_provider_app_name,
    parse_provider_start,
)

X = "gemm_bf16.4096x4096x4096"


def s(n: int) -> dt.timedelta:
    return dt.timedelta(seconds=n)


def _settle(w: World, fr, run_id: str = "run-001"):
    from chipcast.settle import settle_run

    return settle_run(w.led, fr.freeze_id, run_id, publish=False, net=w.net)[0]


def _order_check(st):
    return next(c for c in st.checks if c.name == "order")


def test_app_named_for_this_manifest_passes():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    st = _settle(w, fr)
    assert _order_check(st).ok and st.order_witness == "provider"


def test_app_with_another_manifests_name_fails_order():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600), store_raw=False)
    other = app_name_for_manifest("f" * 64)
    w.net.modal_apps[0]["description"] = other
    st = _settle(w, fr)
    c = _order_check(st)
    assert not c.ok and "not bound to this manifest" in c.detail


def test_app_with_no_name_fails_order():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600), store_raw=False)
    del w.net.modal_apps[0]["description"]
    c = _order_check(_settle(w, fr))
    assert not c.ok and "None" in c.detail


def test_name_is_chipcast_plus_16_hex_of_the_manifest_sha256():
    w = World()
    fr = w.freeze(T0)
    assert app_name_for_manifest(sha256_hex(fr.manifest.read_bytes())) == (
        "chipcast-" + sha256_hex(fr.manifest.read_bytes())[:16]
    )


def test_real_modal_json_shape_is_read():
    # keys and time format as produced by modal 1.6.2 (`created_at` rendered with isoformat(sep=" "))
    raw = json.dumps(
        [
            {
                "app_id": "ap-AbC123",
                "description": "chipcast-0123456789abcdef",
                "state": "stopped",
                "tasks": "0",
                "created_at": "2026-11-17 22:40:03+03:00",
                "stopped_at": "2026-11-17 22:46:10+03:00",
            }
        ]
    )
    assert parse_provider_start("modal", "ap-AbC123", raw) == dt.datetime(
        2026, 11, 17, 19, 40, 3, tzinfo=dt.UTC
    )
    assert (
        parse_provider_app_name("modal", "ap-AbC123", raw)
        == "chipcast-0123456789abcdef"
    )
    assert parse_provider_app_name("modal", "ap-other", raw) is None
    assert parse_provider_app_name("runpod", "ap-AbC123", raw) is None
