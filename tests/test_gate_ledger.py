"""S10: check_ledger on a real (fake-TSA) ledger built by the S4 code, then tampered with."""

from __future__ import annotations

import datetime as dt
import json

import check_ledger
import pytest
from ledger_support import T0, World, no_socket  # noqa: F401

from chipcast.ledger import chain_hash
from chipcast.predictors.base import Abstention
from chipcast.predictors.records import write_abstentions
from chipcast.schema import canonical_json
from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")

X = "gemm_bf16.4096x4096x4096"
Y = "gemm_bf16.8192x8192x8192"


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


def settled_world(**freeze_kw):
    w = World()
    fr = w.freeze(T0, **freeze_kw)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    return w, fr


def problems(w, **kw):
    return check_ledger.check_ledger(w.led.root, trust=w.tsa.trust(), **kw)


def rewrite_settled(w, edit):
    """Edit each settlement body and re-chain the file, so only the re-derivation can catch it."""
    path = w.led.path("ledger", "settled.jsonl")
    prev = "0" * 64
    out = []
    for line in path.read_text().splitlines():
        row = json.loads(line)
        row.pop("sha256")
        row.pop("prev_sha256")
        edit(row)
        sha = chain_hash(prev, row)
        out.append(canonical_json({**row, "prev_sha256": prev, "sha256": sha}))
        prev = sha
    path.write_text("\n".join(out) + "\n")


def test_empty_and_wrong_folders():
    w = World()
    assert problems(w) == []  # only ledger/.keep
    assert "no ledger/ folder" in check_ledger.check_ledger(w.repo / "nowhere")[0]


def test_a_real_settled_ledger_passes():
    w, _ = settled_world()
    assert problems(w) == []


def test_a_tampered_chain_line_fails():
    w, _ = settled_world()
    path = w.led.path("ledger", "settled.jsonl")
    path.write_text(
        path.read_text().replace('"abs_pct_error":', '"abs_pct_error":1', 1)
    )
    assert any(p.startswith("chain:") for p in problems(w))


@pytest.mark.parametrize(
    ("edit", "needle"),
    [
        (
            lambda r: r.update(signed_pct_error=r["signed_pct_error"] + 5),
            "signed_pct_error",
        ),
        (lambda r: r.update(in_interval=not r["in_interval"]), "in_interval"),
        (lambda r: r.update(t_freeze_tsa="2020-01-01T00:00:00Z"), "t_freeze_tsa"),
        (lambda r: r.update(t_end_tsa="2020-01-01T00:00:00Z"), "t_end_tsa"),
        (
            lambda r: r.update(t_start_provider="2020-01-01T00:00:00Z"),
            "t_start_provider",
        ),
        (lambda r: r.update(provider_raw_sha256="f" * 64), "provider_raw_sha256"),
        (lambda r: r["checks"][0].update(ok=False), "AND of its checks"),
        (lambda r: r.update(pred_id="e" * 64), "not listed in manifest"),
    ],
)
def test_a_rechained_forged_settlement_is_caught_by_re_derivation(edit, needle):
    w, _ = settled_world()
    rewrite_settled(w, edit)
    assert any(needle in p for p in problems(w)), problems(w)


def test_an_edited_measurement_or_manifest_loses_its_token():
    w, _fr = settled_world()
    m = w.led.path("ledger", "measurements", "h100_sxm", "run-001.jsonl")
    m.write_text(m.read_text().replace('"value":1.1', '"value":1.0'))
    assert any(
        "measurement h100_sxm/run-001.jsonl: TSA token" in p for p in problems(w)
    )
    w2, fr2 = settled_world()
    man = w2.led.path("ledger", "manifests", f"{fr2.freeze_id}.json")
    man.write_bytes(man.read_bytes().replace(b"v0", b"v9", 1))
    assert any("manifest" in p for p in problems(w2))


def test_a_swapped_provider_record_is_caught():
    w, _ = settled_world()
    raw = w.led.path("ledger", "witness", "provider", "run-001.json")
    raw.write_text(raw.read_text().replace("2026", "2025"))
    assert any("provider_raw_sha256" in p or "re-reads" in p for p in problems(w))


def test_an_edited_prediction_file_breaks_the_manifest_hash():
    w, _fr = settled_world()
    pf = next(w.led.path("ledger", "predictions").rglob("*.json"))
    pf.write_text(pf.read_text().replace('"point":1.0', '"point":2.0'))
    assert any("does not match its hash" in p for p in problems(w))


def test_prefix_property_against_the_previous_head():
    w, _fr = settled_world()
    w.led.commit("settle")
    prev = w.led.head()
    assert problems(w, prev=prev) == []
    # appending is fine
    w.led.append(
        "spend.jsonl",
        {"run_id": "run-001", "usd": 1.0, "utc": "2026-11-20T12:00:00Z", "note": "n"},
    )
    assert problems(w, prev=prev) == []
    # rewriting history of a chained file, rechained so the chain itself still verifies, is not
    rewrite_settled(w, lambda r: r.update(slice="in" if r["slice"] == "out" else "out"))
    out = problems(w, prev=prev)
    assert any("not a prefix" in p for p in out)
    # an existing measurement or manifest may never change; a deletion is a failure
    w.led.path("ledger", "measurements", "h100_sxm", "run-001.tsr").unlink()
    assert any("deleted" in p for p in problems(w, prev=prev))
    assert any("does not resolve" in p for p in problems(w, prev="nope"))


def abst(workload):
    return Abstention(
        workload_id=workload,
        predictor="eff_transfer",
        chip="h100_sxm",
        failed_checks=["instr_class"],
        reasons=["r"],
    )


def test_a_listed_abstention_missing_from_the_jsonl_fails_once_the_freeze_is_settled():
    w = World()
    fr = w.freeze(T0, w.preds(workloads=(X,)), abstentions=[abst(Y)])
    assert problems(w) == []  # not settled yet: the row may still be on its way
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    assert any(
        "lists eff_transfer on" in p and "row is missing" in p for p in problems(w)
    )
    write_abstentions(w.led, [abst(Y)], fr.freeze_id)
    assert problems(w) == []


def test_a_row_the_manifest_does_not_list_fails():
    w = World()
    fr = w.freeze(T0, w.preds(workloads=(X,)), abstentions=[abst(Y)])
    w.led.append(
        "abstentions.jsonl",
        {**abst("gemm_bf16.2048x2048x2048").dump(), "freeze_id": fr.freeze_id},
    )
    assert any("is not listed in the manifest" in p for p in problems(w))
    w.led.append(
        "abstentions.jsonl",
        {**abst(Y).dump(), "freeze_id": "v0.h100_sxm.20990101T000000"},
    )
    assert any("has no manifest" in p for p in problems(w))


def test_cli_prints_ok_and_fail(capsys):
    w, _ = settled_world()
    from chipcast.witness import SIGSTORE_TRUST

    assert SIGSTORE_TRUST is not None
    # the CLI uses the pinned sigstore root, so a fake-TSA ledger must FAIL there (not verify)
    assert check_ledger.main(["--root", str(w.led.root)]) == 1
    assert "FAIL check_ledger" in capsys.readouterr().out
    w0 = World()
    assert check_ledger.main(["--root", str(w0.led.root)]) == 0
