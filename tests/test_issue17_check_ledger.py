"""Issue #17, lines 4-5: check_ledger re-runs the settle checks and reads OTS state;
`chipcast ots-upgrade` upgrades pending proofs and stores them on `ledger`.

The real S13 proof is `tests/fixtures/s13/manifest.ots` (pending, stamped 17 Nov 2026).
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path

import check_ledger
import pytest
from ledger_support import T0, FakeNet, World, no_socket, sh  # noqa: F401
from test_issue17_settle_guards import line, store_run

from chipcast import cli
from chipcast.ledger import chain_hash
from chipcast.ots import (
    BITCOIN_TAG,
    MAGIC,
    PENDING_TAG,
    ots_state,
    ots_state_bytes,
    proof_matches,
    upgrade_pending,
)
from chipcast.predictors.base import Abstention
from chipcast.schema import canonical_json, sha256_hex
from chipcast.settle import settle_run
from chipcast.witness import CmdResult

pytestmark = pytest.mark.usefixtures("no_socket")

FIX = Path(__file__).parent / "fixtures" / "s13"
X = "gemm_bf16.4096x4096x4096"
Y = "gemm_bf16.8192x8192x8192"


def s(x: float) -> dt.timedelta:
    return dt.timedelta(seconds=x)


# ------------------------------------------------------------ proof bytes


def _varuint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        out.append(b | (0x80 if v else 0))
        if not v:
            return bytes(out)


def proof(digest: bytes, *, confirmed: bool = False, height: int = 912345) -> bytes:
    """A real-shaped `.ots` file, as `ots` writes it: header, sha256 step, then one attestation
    with a length-prefixed payload (a calendar URI, or the Bitcoin block height)."""
    head = MAGIC + b"\x01" + b"\x08" + digest
    if confirmed:
        payload = _varuint(height)
        return head + b"\x08" + b"\x00" + BITCOIN_TAG + bytes([len(payload)]) + payload
    uri = b"https://example.invalid"
    inner = bytes([len(uri)]) + uri
    return head + b"\x08" + b"\x00" + PENDING_TAG + bytes([len(inner)]) + inner


def manifest_digest(w: World, fid: str) -> bytes:
    return bytes.fromhex(
        sha256_hex(w.led.path("ledger", "manifests", f"{fid}.json").read_bytes())
    )


def put_proof(w: World, fid: str, data: bytes, *, commit: bool = True) -> Path:
    p = w.led.path("ledger", "manifests", f"{fid}.ots")
    p.write_bytes(data)
    if commit:
        w.led.commit_and_push("proof")
    return p


def problems(w, **kw):
    return check_ledger.check_ledger(w.led.root, trust=w.tsa.trust(), **kw)


# ------------------------------------------------------------ OTS state, offline


def test_real_s13_proof_reads_as_pending_and_matches_its_manifest():
    st = ots_state(FIX / "manifest.ots")
    assert st.status == "pending"
    assert st.digest == sha256_hex((FIX / "manifest.json").read_bytes())
    assert proof_matches(FIX / "manifest.ots", FIX / "manifest.json")


def test_confirmed_proof_reads_height_and_garbage_is_invalid():
    st = ots_state_bytes(proof(b"\x11" * 32, confirmed=True, height=912345))
    assert (st.status, st.block_height) == ("confirmed", 912345)
    assert ots_state_bytes(b"OTS-PENDING").status == "invalid"
    assert ots_state_bytes(MAGIC + b"\x01\x08" + b"\x00" * 32).status == "invalid"


# ------------------------------------------------------------ line 4: re-run the checks


def forged_world():
    """A settlement whose workload_env really FAILS (a repeated workload line), then forged to say ok."""
    w = World()
    fr = w.freeze(T0)
    store_run(
        w, fr, [line(fr, 1.0), line(fr, 1.1)], "run-001", T0 + s(120), T0 + s(600)
    )
    (res,) = settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    assert res.ok is False
    return w, fr


def rewrite(w, edit):
    path = w.led.path("ledger", "settled.jsonl")
    prev, out = "0" * 64, []
    for ln in path.read_text().splitlines():
        row = json.loads(ln)
        row.pop("sha256")
        row.pop("prev_sha256")
        edit(row)
        sha = chain_hash(prev, row)
        out.append(canonical_json({**row, "prev_sha256": prev, "sha256": sha}))
        prev = sha
    path.write_text("\n".join(out) + "\n")


def test_an_honest_failed_settlement_passes_the_re_run():
    w, _ = forged_world()
    assert problems(w) == []


def test_doctored_settlement_fails_with_the_check_named():
    w, _ = forged_world()

    def lie(row):
        for c in row["checks"]:
            c["ok"] = True
        row["ok"] = True  # AND of the checks, so the old rules see nothing wrong

    rewrite(w, lie)
    found = problems(w)
    assert any(
        "check workload_env re-runs as ok=False" in p and "says ok=True" in p
        for p in found
    ), found


def test_forged_order_proven_and_witness_are_caught():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    assert problems(w) == []
    rewrite(w, lambda r: r.update(order_proven=False))
    assert any("order_proven=False re-derives as True" in p for p in problems(w))


def test_the_re_run_says_what_it_skipped():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    notes: list[str] = []
    assert problems(w, notes=notes) == []
    text = "\n".join(notes)
    assert "re-ran the settle checks for 1 settlement" in text
    assert "skipped: bookkeeping_ancestry" in text and "network" in text


def abst(workload):
    return Abstention(
        workload_id=workload,
        predictor="eff_transfer",
        chip="h100_sxm",
        failed_checks=["instr_class"],
        reasons=["r"],
    )


def test_freeze_without_settlement_and_missing_abstention_rows_fails_after_the_grace_period():
    w = World()
    fr = w.freeze(T0, w.preds(workloads=(X,)), abstentions=[abst(Y)])
    put_proof(w, fr.freeze_id, proof(manifest_digest(w, fr.freeze_id)), commit=False)
    assert problems(w) == []  # no clock given: not judged
    assert problems(w, now=T0 + s(3600)) == []  # inside the 24 h grace
    late = problems(w, now=T0 + s(2 * 86400))
    assert any(
        "no settlement yet" in p and "grace period" in p and "eff_transfer" in p
        for p in late
    ), late


# ------------------------------------------------------------ line 4/5: OTS in check_ledger


def headline_world():
    w = World()
    fr = w.freeze(T0)
    w.measure(fr, provider_start=T0 + s(120), end=T0 + s(600))
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    return w, fr


def test_ots_state_of_every_manifest_is_printed_and_judged_only_with_a_clock():
    w, fr = headline_world()
    put_proof(w, fr.freeze_id, proof(manifest_digest(w, fr.freeze_id)), commit=False)
    notes: list[str] = []
    assert problems(w, notes=notes) == []
    assert any(f"ots manifest {fr.freeze_id} (headline): pending" in n for n in notes)
    # a clock inside the grace period: pending is fine; past it: a headline manifest fails
    assert problems(w, now=T0 + s(3600)) == []
    late = problems(w, now=T0 + s(5 * 86400))
    assert any("still pending" in p and "ots-upgrade" in p for p in late), late


def test_confirmed_proof_passes_and_a_proof_for_another_file_fails():
    w, fr = headline_world()
    put_proof(
        w,
        fr.freeze_id,
        proof(manifest_digest(w, fr.freeze_id), confirmed=True),
        commit=False,
    )
    notes: list[str] = []
    assert problems(w, now=T0 + s(9 * 86400), notes=notes) == []
    assert any(
        "attested (not verified against a block): claims Bitcoin block 912345" in n
        for n in notes
    )
    assert not any("confirmed (Bitcoin block" in n for n in notes)
    put_proof(w, fr.freeze_id, proof(b"\x22" * 32, confirmed=True), commit=False)
    assert any(
        "commits to a different file" in p for p in problems(w, now=T0 + s(86400))
    )


def test_headline_manifest_without_a_proof_or_with_an_invalid_one_fails():
    w, fr = headline_world()
    w.led.path("ledger", "manifests", f"{fr.freeze_id}.ots").unlink()
    assert any("has no OpenTimestamps proof" in p for p in problems(w, now=T0 + s(60)))
    put_proof(w, fr.freeze_id, b"garbage", commit=False)
    assert any("proof is not valid" in p for p in problems(w, now=T0 + s(60)))


# ------------------------------------------------------------ prefix rule for .ots


def test_an_ots_file_may_be_replaced_only_by_an_upgrade_of_the_same_proof():
    w, fr = headline_world()
    d = manifest_digest(w, fr.freeze_id)
    put_proof(w, fr.freeze_id, proof(d))
    prev = w.led.head()
    # pending -> confirmed, same digest: allowed
    put_proof(w, fr.freeze_id, proof(d, confirmed=True), commit=False)
    assert problems(w, prev=prev) == []
    # a different digest: not allowed
    put_proof(w, fr.freeze_id, proof(b"\x33" * 32, confirmed=True), commit=False)
    assert any("different digest" in p for p in problems(w, prev=prev))
    # confirmed -> anything else: not allowed
    put_proof(w, fr.freeze_id, proof(d, confirmed=True))
    prev2 = w.led.head()
    put_proof(w, fr.freeze_id, proof(d), commit=False)
    assert any("confirmed proof must not change" in p for p in problems(w, prev=prev2))
    # garbage in place of a proof: not allowed
    put_proof(w, fr.freeze_id, b"garbage", commit=False)
    assert any("not valid" in p for p in problems(w, prev=prev))


# ------------------------------------------------------------ line 5: ots-upgrade


class UpgradeNet(FakeNet):
    """`ots upgrade` confirms the proof (or stays pending, or writes a proof for another file)."""

    def __init__(self, tsa, mode: str = "confirm") -> None:
        super().__init__(tsa)
        self.mode = mode

    def run(self, argv, cwd=None):
        if argv[:2] == ["ots", "upgrade"]:
            self.runs.append(argv)
            path = Path(argv[2])
            if self.mode == "pending":
                return CmdResult(1, "", "Pending confirmation in Bitcoin blockchain")
            d = ots_state(path).digest
            digest = bytes.fromhex(d) if self.mode == "confirm" else b"\x44" * 32
            path.write_bytes(proof(digest, confirmed=True))
            return CmdResult(0, "Success! Timestamp complete", "")
        return super().run(argv, cwd)


def upgrade_world():
    w, fr = headline_world()
    put_proof(w, fr.freeze_id, proof(manifest_digest(w, fr.freeze_id)))
    w.led.push()
    return w, fr


def test_upgrade_pending_stores_the_confirmed_proof_on_origin_ledger():
    w, fr = upgrade_world()
    prev = w.led.head()
    rel = f"ledger/manifests/{fr.freeze_id}.ots"
    rep = upgrade_pending(w.led, UpgradeNet(w.tsa))
    assert rep.upgraded == [rel] and rep.still_pending == [] and rep.failed == []
    assert rep.commit == w.led.remote_head() != prev
    stored = subprocess.run(
        ["git", "show", f"ledger:{rel}"], cwd=w.remote, capture_output=True, check=True
    ).stdout
    assert stored == w.led.path(*rel.split("/")).read_bytes()
    assert ots_state(w.led.path(*rel.split("/"))).status == "confirmed"
    # the ledger gate accepts the replaced file, and a second run has nothing to do
    assert problems(w, prev=prev) == []
    again = upgrade_pending(w.led, UpgradeNet(w.tsa))
    assert again.upgraded == [] and again.confirmed_before == [rel]
    assert again.commit is None


def test_upgrade_still_pending_commits_nothing_and_says_how_many():
    w, _fr = upgrade_world()
    head = w.led.remote_head()
    rep = upgrade_pending(w.led, UpgradeNet(w.tsa, "pending"))
    assert len(rep.still_pending) == 1 and rep.upgraded == [] and rep.commit is None
    assert w.led.remote_head() == head


def test_an_upgrade_that_commits_to_another_file_is_restored_and_reported():
    w, fr = upgrade_world()
    rel = f"ledger/manifests/{fr.freeze_id}.ots"
    before = w.led.path(*rel.split("/")).read_bytes()
    rep = upgrade_pending(w.led, UpgradeNet(w.tsa, "wrong"))
    assert rep.upgraded == [] and len(rep.failed) == 1 and rep.commit is None
    assert w.led.path(*rel.split("/")).read_bytes() == before


def test_cli_ots_upgrade_prints_the_counts(monkeypatch, capsys):
    w, _fr = upgrade_world()
    monkeypatch.chdir(w.repo)
    from chipcast import witness

    monkeypatch.setattr(witness, "RealNet", lambda: UpgradeNet(w.tsa))
    assert cli.main(["ots-upgrade"]) == 0
    out = capsys.readouterr().out
    assert "upgraded 1, still pending 0, failed 0" in out and "ledger_commit=" in out
    monkeypatch.setattr(witness, "RealNet", lambda: UpgradeNet(w.tsa, "pending"))
    assert cli.main(["ots-upgrade"]) == 0
    assert "already confirmed 1, upgraded 0" in capsys.readouterr().out
