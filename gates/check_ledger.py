#!/usr/bin/env python3
"""Ledger gate (v3 S10). Runs on the `ledger` branch (`ledger.yml`), not in `make gate`.

    uv run python gates/check_ledger.py --root <checkout of the ledger branch> [--prev <git ref>]

1. Hash chains of settled, runs, spend, abstentions: canonical bytes, prev link, hash.
2. Prefix property against the previous remote head (`--prev`, a git ref in the checkout):
   chained files only grow at the end; manifests, measurements, tokens and witness files are
   identical or new; nothing is deleted (`reports/` may change).
3. Every manifest validates, its file hashes match, it has a TSA token that verifies against the
   pinned root (offline, from the archived chain), and `prev_manifest_sha256` links to the previous
   manifest in freeze_id order, as freeze writes it. Every measurement file has a verifying token.
4. Every settlement is re-derived from the stored raw files: the prediction and the manifest it
   names, the measured value (signed and absolute error, interval hit), `t_freeze_tsa`,
   `t_end_tsa`, the provider start time and `provider_raw_sha256`, the order rule, `ok` equal to
   all checks ok. A settlement that cannot be re-derived fails.
5. For a freeze that has a settlement, every abstention its manifest lists is in
   `abstentions.jsonl` (an abstention cannot be hidden from the report count), and no row names an
   abstention the manifest does not list. A freeze with NO settlement whose listed abstention rows
   are still missing after a grace period (`--grace-hours`, default 24) fails too.
6. Re-run (issue #17): the settle checks run again from stored files only (`settle.evaluate`:
   hashes, TSA tokens, the order rule from the stored provider record, calibration, run file) and
   must give the same ok as the stored settlement, and `tier`, `slice`, `instr_match_observed` and
   `precondition_violated` must equal their re-derived values (review P1-3). A rented-chip row
   with `order_witness=self` is valid (v3 line 324, `settle.unproven_rented`, the rule `settle`
   writes under): it is a note here and a go-bar item 1 failure in the report, never an error.
   `runs.jsonl` holds each run id once. Skipped, and printed as skipped: anything that
   needs the network (fetching a missing provider record, `ots verify` unless `--ots-verify`) and
   `bookkeeping_ancestry` (it compares with `origin/ledger`, which a checkout does not have).
7. OpenTimestamps: the state of every manifest proof is printed (pending, or attested "not
   verified against a block", from the file itself, offline; only `ots verify` confirms). A proof that does not commit to its manifest fails. A manifest behind a
   valid settlement on a rented chip (a headline record) needs a proof; one still pending after
   `--ots-grace-days` (default 3) fails. `ots-upgrade` may replace a `.ots` file only by an
   upgrade of the same proof (same digest, never confirmed -> pending). A real proof is parsed as
   a timestamp tree (no trailing bytes) and may be replaced only by a strict extension of itself.

An empty ledger (only `ledger/.keep`) passes: nothing to verify yet.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from chipcast.ledger import LedgerError, verify_chain
from chipcast.ots import extension_problems, ots_state, ots_state_bytes
from chipcast.schema import (
    GENESIS_SHA256,
    Manifest,
    Prediction,
    Settlement,
    sha256_hex,
)
from chipcast.settle import (
    SettleError,
    evaluate,
    gather_facts,
    observed_instr_match,
    unproven_rented,
)
from chipcast.witness import (
    SIGSTORE_TRUST,
    TSA_CHAIN_DIR,
    ProviderTimeUnavailable,
    TsaTrust,
    WitnessError,
    parse_provider_start,
    verify_with_archive,
)

CHAINED = ("settled.jsonl", "runs.jsonl", "spend.jsonl", "abstentions.jsonl")
ORDER_SKEW_S = (
    60  # same number as settle.ORDER_SKEW_S; settle is a protected, heavy import
)
TOL = 1e-9


def _utc(t: dt.datetime) -> str:
    return t.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


MAIN_ROOT = Path(__file__).resolve().parents[1]
LEDGER_WORKFLOW = ".github/workflows/ledger.yml"


def workflow_problems(root: Path, main_root: Path = MAIN_ROOT) -> list[str]:
    """The `ledger.yml` that the ledger branch carries must equal main's copy (review P2-3).

    A push trigger runs the workflow of the PUSHED branch, and that file sits outside `ledger/`,
    so the prefix rule never sees it: one ledger push could swap it for a no-op. When the branch
    has a copy and it differs, this fails. (A copy that is missing is caught by the scheduled
    `ledger-watch.yml` on main, which also runs this gate with main's code.)
    """
    src, dst = main_root / LEDGER_WORKFLOW, root / LEDGER_WORKFLOW
    if not src.is_file() or not dst.is_file():
        return []
    if src.read_bytes() != dst.read_bytes():
        msg = (
            f"{LEDGER_WORKFLOW} on the ledger branch differs from main's copy "
            "(it is the branch's own CI); run `chipcast sync-workflow` if main changed it on purpose"
        )
        return [msg]
    return []


def chain_problems(root: Path) -> list[str]:
    out = []
    for name in CHAINED:
        try:
            verify_chain(root / "ledger" / name)
        except LedgerError as e:
            out.append(f"chain: {e}")
    return out


def prefix_problems(root: Path, prev: str, *, strict_ots: bool = False) -> list[str]:
    def git(*a: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *a], cwd=root, capture_output=True, check=False)

    if git("rev-parse", "--verify", "--quiet", prev).returncode != 0:
        return [f"previous head {prev!r} does not resolve"]
    out = []
    names = (
        git("ls-tree", "-r", "--name-only", prev, "--", "ledger")
        .stdout.decode()
        .split("\n")
    )
    for rel in filter(None, names):
        old = git("show", f"{prev}:{rel}").stdout
        f = root / rel
        if not f.is_file():
            out.append(f"{rel}: deleted (the ledger is append-only)")
            continue
        new = f.read_bytes()
        if rel.rsplit("/", 1)[-1] in CHAINED and rel.count("/") == 1:
            if not new.startswith(old):
                out.append(f"{rel}: old bytes are not a prefix of the new file")
        elif rel.endswith(".ots") and new != old:
            out += ots_replacement_problems(rel, old, new, strict=strict_ots)
        elif new != old:
            out.append(f"{rel}: an existing ledger file changed")
    return out


def ots_replacement_problems(
    rel: str, old: bytes, new: bytes, *, strict: bool = False
) -> list[str]:
    """`chipcast ots-upgrade` rewrites a `.ots` file. That is the one allowed change: the new file
    must be a proof of the same digest and must not go from confirmed back to pending.

    When the old file is a real timestamp tree (parsed strictly), the new file must be a real
    tree too and a strict extension of it: every branch of the old proof stays, the new proof
    adds something, and nothing is appended outside the tree (review P1-1: appended bytes used to
    read as a confirmed proof, and a garbage proof of the same digest used to replace a real one).
    """
    a = ots_state_bytes(old, allow_unstructured=not strict)
    b = ots_state_bytes(new, allow_unstructured=not strict)
    if b.status == "invalid" or a.status == "invalid":
        return [f"{rel}: an existing ledger file changed (the new proof is not valid)"]
    if a.digest != b.digest:
        return [f"{rel}: the proof now commits to a different digest"]
    if a.status == "confirmed":
        return [f"{rel}: a confirmed proof must not change"]
    if a.tree is not None:
        if b.tree is None:
            return [
                f"{rel}: the old proof is a real timestamp tree and the new file is not one"
            ]
        why = extension_problems(a.tree, b.tree)
        if why:
            return [
                f"{rel}: the new proof is not a strict extension of the old one: {why[0]}"
            ]
    return []


class Ledger_:
    """Read-only view of a ledger checkout."""

    def __init__(self, root: Path, trust: TsaTrust):
        self.root, self.trust = root, trust
        self.chain_dir = root.joinpath(*TSA_CHAIN_DIR.split("/"))

    def verify(self, path: Path) -> dt.datetime:
        return verify_with_archive(
            path, path.with_suffix(".tsr"), self.chain_dir, trust=self.trust
        )


def duplicate_prediction_problems(root: Path, m: Manifest, name: str) -> list[str]:
    """One prediction per (predictor, workload, chip) in a manifest, and no body under two ids
    (review P1-6; `freeze` refuses both, this finds one that got in anyway)."""
    out: list[str] = []
    meaning: dict[str, str] = {}
    slots: dict[tuple[str, str, str], str] = {}
    for f in m.files:
        p = root / Path(*f.path.split("/"))
        if not p.is_file():
            continue  # manifest_problems reports a missing file
        try:
            docs = json.loads(p.read_text(encoding="utf-8"))
            preds = [
                Prediction.model_validate(d, context={"skip_id_check": True})
                for d in docs
            ]
        except (ValueError, TypeError):
            continue  # settlement_problems reports a file that does not validate
        for pr in preds:
            sem = pr.semantic_id()
            if sem in meaning:
                out.append(
                    f"manifest {name}: predictions {meaning[sem][:8]} and {pr.pred_id[:8]} "
                    "have the same body under two pred_ids"
                )
            meaning[sem] = pr.pred_id
            slot = (pr.predictor.name, pr.workload_id, pr.chip)
            if slot in slots and slots[slot] != pr.pred_id:
                out.append(
                    f"manifest {name}: two predictions for {slot[0]} on {slot[1]} ({slot[2]})"
                )
            slots[slot] = pr.pred_id
    return out


def manifest_problems(
    L: Ledger_,
) -> tuple[list[str], dict[str, tuple[Manifest, dt.datetime | None]]]:
    out: list[str] = []
    found: dict[str, tuple[Manifest, dt.datetime | None]] = {}
    mdir = L.root / "ledger" / "manifests"
    for mf in sorted(mdir.glob("*.json")) if mdir.is_dir() else []:
        try:
            m = Manifest.model_validate_json(mf.read_text(encoding="utf-8"))
        except ValueError as e:
            out.append(f"manifest {mf.name}: does not validate: {str(e)[:120]}")
            continue
        if m.freeze_id != mf.stem:
            out.append(f"manifest {mf.name}: names freeze_id {m.freeze_id}")
        for f in m.files:
            p = L.root / Path(*f.path.split("/"))
            if not p.is_file():
                out.append(f"manifest {mf.name}: file {f.path} is missing")
            elif sha256_hex(p.read_bytes()) != f.sha256:
                out.append(f"manifest {mf.name}: file {f.path} does not match its hash")
        out += duplicate_prediction_problems(L.root, m, mf.name)
        t = None
        try:
            t = L.verify(mf)
        except (WitnessError, OSError) as e:
            out.append(f"manifest {mf.name}: TSA token does not verify: {str(e)[:120]}")
        found[m.freeze_id] = (m, t)
    # `freeze._previous_manifest_sha` links manifests in freeze_id time order (bookkeeping only;
    # freeze_id time is within 300 s of the TSA time, N1). The TSA time decides "earlier" elsewhere.
    ordered = sorted(
        found.values(),
        key=lambda v: (v[0].freeze_id.rsplit(".", 1)[-1], v[0].freeze_id),
    )
    prev = GENESIS_SHA256
    for m, _t in ordered:
        if m.prev_manifest_sha256 != prev:
            out.append(
                f"manifest {m.freeze_id}: prev_manifest_sha256 does not link to the previous manifest"
            )
        prev = sha256_hex((mdir / f"{m.freeze_id}.json").read_bytes())
    return out, found


def measurement_problems(
    L: Ledger_,
) -> tuple[list[str], dict[tuple[str, str], dt.datetime | None]]:
    out: list[str] = []
    times: dict[tuple[str, str], dt.datetime | None] = {}
    mroot = L.root / "ledger" / "measurements"
    for f in sorted(mroot.glob("*/*.jsonl")) if mroot.is_dir() else []:
        t = None
        try:
            t = L.verify(f)
        except (WitnessError, OSError) as e:
            out.append(
                f"measurement {f.parent.name}/{f.name}: TSA token does not verify: {str(e)[:120]}"
            )
        times[(f.parent.name, f.stem)] = t
    return out, times


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x]


def settlement_problems(
    L: Ledger_, manifests, mtimes, notes: list[str] | None = None
) -> list[str]:
    out: list[str] = []
    preds_cache: dict[str, dict[str, Prediction]] = {}
    for n, row in enumerate(_rows(L.root / "ledger" / "settled.jsonl"), start=1):
        tag = f"settled.jsonl line {n}"
        try:
            s = Settlement.model_validate(row)
        except ValueError as e:
            out.append(f"{tag}: does not validate: {str(e)[:120]}")
            continue
        if s.ok != all(c.ok for c in s.checks):
            out.append(f"{tag}: ok={s.ok} does not equal the AND of its checks")
        entry = manifests.get(s.freeze_id)
        if entry is None:
            out.append(f"{tag}: freeze {s.freeze_id} has no manifest")
            continue
        m, t_freeze = entry
        if s.pred_id not in m.pred_ids:
            out.append(f"{tag}: pred_id is not listed in manifest {s.freeze_id}")
            continue
        if s.freeze_id not in preds_cache:
            preds: dict[str, Prediction] = {}
            for f in m.files:
                p = L.root / Path(*f.path.split("/"))
                if p.is_file():
                    try:
                        for d in json.loads(p.read_text(encoding="utf-8")):
                            pr = Prediction.model_validate(
                                d, context={"skip_id_check": True}
                            )
                            preds[pr.pred_id] = pr
                    except ValueError as e:
                        out.append(
                            f"{tag}: prediction file {f.path} does not validate: {str(e)[:100]}"
                        )
            preds_cache[s.freeze_id] = preds
        pred = preds_cache[s.freeze_id].get(s.pred_id)
        if pred is None:
            out.append(
                f"{tag}: prediction {s.pred_id[:10]} is not in the manifest's files"
            )
            continue
        if pred.pred_id != pred.compute_id():
            out.append(
                f"{tag}: the stored prediction was edited (pred_id does not match its body)"
            )
        mt = (
            L.root
            / "ledger"
            / "measurements"
            / s.measurement.chip
            / f"{s.measurement.run_id}.jsonl"
        )
        if not mt.is_file():
            out.append(f"{tag}: measurement file {s.measurement.run_id} is missing")
            continue
        # the LAST line of a workload is the one `settle` reads (a repeated line also fails
        # workload_env, so the value only has to agree with settle's)
        meas = next(
            (
                json.loads(x)
                for x in reversed(mt.read_text(encoding="utf-8").split("\n"))
                if x and json.loads(x).get("workload_id") == s.measurement.workload_id
            ),
            None,
        )
        if meas is None:
            out.append(
                f"{tag}: workload {s.measurement.workload_id} is not in the measurement file"
            )
            continue
        value = float(meas["value"])
        signed = (pred.point - value) / value * 100.0
        if abs(signed - s.signed_pct_error) > TOL * max(1.0, abs(signed)):
            out.append(
                f"{tag}: signed_pct_error {s.signed_pct_error} re-derives as {signed}"
            )
        if abs(abs(signed) - s.abs_pct_error) > TOL * max(1.0, abs(signed)):
            out.append(f"{tag}: abs_pct_error does not re-derive")
        if s.in_interval != (pred.low <= value <= pred.high):
            out.append(f"{tag}: in_interval does not re-derive")
        if t_freeze is not None and s.t_freeze_tsa != _utc(t_freeze):
            out.append(
                f"{tag}: t_freeze_tsa {s.t_freeze_tsa} differs from the verified {_utc(t_freeze)}"
            )
        t_end = mtimes.get((s.measurement.chip, s.measurement.run_id))
        if t_end is not None and s.t_end_tsa != _utc(t_end):
            out.append(
                f"{tag}: t_end_tsa {s.t_end_tsa} differs from the verified {_utc(t_end)}"
            )
        if s.order_witness == "provider":
            raw = (
                L.root
                / "ledger"
                / "witness"
                / "provider"
                / f"{s.measurement.run_id}.json"
            )
            if not raw.is_file():
                out.append(
                    f"{tag}: order_witness=provider but no stored provider record"
                )
                continue
            data = raw.read_bytes()
            if s.provider_raw_sha256 != sha256_hex(data):
                out.append(
                    f"{tag}: provider_raw_sha256 does not match the stored record"
                )
            try:
                t_start = parse_provider_start(
                    meas["provider_job"]["provider"],
                    meas["provider_job"]["job_id"],
                    data.decode("utf-8"),
                )
            except (ProviderTimeUnavailable, KeyError, TypeError) as e:
                out.append(f"{tag}: provider start time cannot be re-read: {e}")
                continue
            if s.t_start_provider != _utc(t_start):
                out.append(
                    f"{tag}: t_start_provider {s.t_start_provider} re-reads as {_utc(t_start)}"
                )
            if (
                s.ok
                and t_freeze is not None
                and not (t_start - t_freeze).total_seconds() > ORDER_SKEW_S
            ):
                out.append(
                    f"{tag}: ok=true but the provider start is not after the freeze by more than {ORDER_SKEW_S} s"
                )
        elif unproven_rented(s.tier, s.order_witness):
            # the same rule `settle` writes under (v3 line 324): a valid row, never order-proven,
            # not scored, a failure of go-bar item 1. A note, not a ledger error (review P1-4).
            if s.order_proven:
                out.append(f"{tag}: order_proven=true with order_witness=self")
            if notes is not None:
                notes.append(
                    f"{tag}: rented chip with order_witness=self: fails go-bar item 1 "
                    "(not scored)"
                )
    return out


def run_problems(root: Path) -> list[str]:
    """A run id appears once in `runs.jsonl` (review P0-1): a reused id hid open runs from the
    spend caps. `spend.check` refuses the booking; this finds an entry that got in anyway."""
    seen: dict[str, int] = {}
    for r in _rows(root / "ledger" / "runs.jsonl"):
        rid = str(r.get("run_id"))
        seen[rid] = seen.get(rid, 0) + 1
    return [
        f"runs.jsonl: run_id {rid} appears {n} times (a run id is used once)"
        for rid, n in seen.items()
        if n > 1
    ]


ABSTENTION_GRACE_S = 24 * 3600
OTS_GRACE_S = 3 * 24 * 3600


def abstention_problems(
    root: Path,
    manifests,
    *,
    now: dt.datetime | None = None,
    grace_s: float = ABSTENTION_GRACE_S,
) -> list[str]:
    out: list[str] = []
    settled = {r.get("freeze_id") for r in _rows(root / "ledger" / "settled.jsonl")} - {
        None
    }
    rows = _rows(root / "ledger" / "abstentions.jsonl")

    def key(pred, wid, fails):
        return (pred, wid, tuple(sorted(fails)))

    by_freeze: dict[str, set] = {}
    for r in rows:
        by_freeze.setdefault(r.get("freeze_id", ""), set()).add(
            key(r.get("predictor"), r.get("workload_id"), r.get("failed_checks") or [])
        )
    for fid, (m, _t) in manifests.items():
        listed = {
            key(a.predictor, a.workload_id, a.failed_checks) for a in m.abstentions
        }
        have = by_freeze.get(fid, set())
        for extra in sorted(have - listed):
            out.append(
                f"abstentions.jsonl: {extra[0]} on {extra[1]} ({fid}) is not listed in the manifest"
            )
        if fid in settled:
            for missing in sorted(listed - have):
                out.append(
                    f"abstentions.jsonl: manifest {fid} lists {missing[0]} on {missing[1]} but the row is missing"
                )
        elif now is not None and _t is not None:
            age = (now - _t).total_seconds()
            if age > grace_s:
                for missing in sorted(listed - have):
                    out.append(
                        f"abstentions.jsonl: manifest {fid} (no settlement yet, stamped "
                        f"{age / 3600:.0f} h ago) lists {missing[0]} on {missing[1]} but the "
                        f"row is still missing after the {grace_s / 3600:g} h grace period"
                    )
    for fid in set(by_freeze) - set(manifests):
        out.append(
            f"abstentions.jsonl: rows name freeze {fid!r}, which has no manifest"
        )
    return out


class _RootView:
    """What `settle.gather_facts` needs from a ledger: `path` and `tsa_trust`. Read-only."""

    def __init__(self, root: Path, trust: TsaTrust):
        self.root, self.tsa_trust = root, trust

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)


def recheck_problems(L: Ledger_, notes: list[str]) -> list[str]:
    """Re-run the settle checks for every stored settlement from stored files (issue #17)."""
    out: list[str] = []
    view = _RootView(L.root, L.trust)
    facts: dict[tuple[str, str], object] = {}
    n_rows = 0
    for n, row in enumerate(_rows(L.root / "ledger" / "settled.jsonl"), start=1):
        tag = f"settled.jsonl line {n}"
        try:
            s = Settlement.model_validate(row)
        except ValueError:
            continue  # settlement_problems reports it
        key = (s.freeze_id, s.measurement.run_id)
        if key not in facts:
            try:
                facts[key] = gather_facts(
                    view,  # type: ignore[arg-type]
                    s.freeze_id,
                    s.measurement.run_id,
                    check_ancestry=False,
                )
            except (SettleError, ValueError, OSError) as e:
                facts[key] = str(e)
        f = facts[key]
        if isinstance(f, str):
            out.append(
                f"{tag}: the checks cannot be re-run from stored files: {f[:160]}"
            )
            continue
        pred = next((p for p in f.preds if p.pred_id == s.pred_id), None)  # type: ignore[attr-defined]
        meas = f.by_workload.get(s.measurement.workload_id)  # type: ignore[attr-defined]
        if pred is None or meas is None:
            continue  # settlement_problems reports a missing prediction or measurement
        n_rows += 1
        ev = evaluate(pred, meas, f)  # type: ignore[arg-type]
        stored = {c.name: c for c in s.checks}
        for c in ev.checks:
            was = stored.get(c.name)
            if was is None:
                out.append(
                    f"{tag}: check {c.name} is missing from the stored settlement"
                )
            elif was.ok != c.ok:
                out.append(
                    f"{tag}: check {c.name} re-runs as ok={c.ok} ({c.detail[:120]}) "
                    f"but the stored settlement says ok={was.ok}"
                )
        if s.order_proven is not None:
            order_ok = next(c.ok for c in ev.checks if c.name == "order")
            proven = bool(order_ok and ev.witness == "provider")
            if s.order_proven != proven:
                out.append(
                    f"{tag}: order_proven={s.order_proven} re-derives as {proven}"
                )
        if s.order_witness != ev.witness:
            out.append(
                f"{tag}: order_witness {s.order_witness} re-derives as {ev.witness}"
            )
        want_held = bool(pred.held_out and ev.held_out and not ev.target_seen)
        if s.held_out != want_held:
            out.append(f"{tag}: held_out={s.held_out} re-derives as {want_held}")
        # tier, slice and the precondition feed scoring; the "blind" T3 claim rests on tier
        # (review P1-3, P2-8). Same formulas as settle_run.
        want_tier = "T0" if meas.provider == "pc4090" else f.chip_tier  # type: ignore[attr-defined]
        if s.tier != want_tier:
            out.append(f"{tag}: tier {s.tier} re-derives as {want_tier}")
        observed = observed_instr_match(
            meas.kernel_classes, pred.inputs.expected_instr_class
        )
        if s.instr_match_observed != observed:
            out.append(
                f"{tag}: instr_match_observed {s.instr_match_observed} re-derives as {observed}"
            )
        if s.slice != pred.slice:
            out.append(
                f"{tag}: slice {s.slice} differs from the prediction's {pred.slice}"
            )
        want_pre = bool(pred.predictor.tier == "rough_prior" and observed != "same")
        if s.precondition_violated != want_pre:
            out.append(
                f"{tag}: precondition_violated={s.precondition_violated} re-derives as {want_pre}"
            )
    notes.append(
        f"re-ran the settle checks for {n_rows} settlement(s) from stored files; "
        "skipped: bookkeeping_ancestry (needs origin/ledger), every network call "
        "(provider record fetch, ots verify unless --ots-verify)"
    )
    return out


def ots_problems(
    L: Ledger_,
    manifests,
    notes: list[str],
    *,
    now: dt.datetime | None = None,
    grace_s: float = OTS_GRACE_S,
    run_verify: bool = False,
    strict_ots: bool = False,
) -> list[str]:
    """State of every manifest's OpenTimestamps proof; see the module docstring (7)."""
    out: list[str] = []
    rows = _rows(L.root / "ledger" / "settled.jsonl")
    headline = {
        r["freeze_id"]
        for r in rows
        if r.get("ok") and r.get("tier") not in (None, "T0")
    }
    for fid in sorted(manifests):
        _m, t = manifests[fid]
        mf = L.root / "ledger" / "manifests" / f"{fid}.json"
        proof = mf.with_suffix(".ots")
        is_head = fid in headline
        tag = f"manifest {fid}" + (" (headline)" if is_head else "")
        if not proof.is_file():
            notes.append(f"ots {tag}: no .ots file")
            if is_head:
                out.append(
                    f"{tag}: has no OpenTimestamps proof (go-bar item 1 needs one)"
                )
            continue
        st = ots_state(proof, allow_unstructured=not strict_ots)
        notes.append(f"ots {tag}: {st.describe()}")
        if st.status == "invalid":
            out.append(f"{tag}: the OpenTimestamps proof is not valid: {st.detail}")
            continue
        if st.digest != sha256_hex(mf.read_bytes()):
            out.append(f"{tag}: the OpenTimestamps proof commits to a different file")
            continue
        if st.status == "pending" and is_head and now is not None and t is not None:
            age = (now - t).total_seconds()
            if age > grace_s:
                out.append(
                    f"{tag}: proof still pending {age / 86400:.1f} days after the stamp "
                    f"(grace {grace_s / 86400:g} days); run `chipcast ots-upgrade`"
                )
        if is_head and st.status == "confirmed" and not run_verify:
            notes.append(
                f"ots {tag}: the Bitcoin block is claimed by the file, not checked; go-bar "
                "item 1 holds only after `ots verify` (check_ledger --ots-verify)"
            )
        if run_verify and st.status == "confirmed":
            p = subprocess.run(
                ["ots", "verify", str(proof)],
                capture_output=True,
                text=True,
                check=False,
            )
            first = (p.stdout + p.stderr).strip().splitlines()
            notes.append(f"ots verify {tag}: {first[-1] if first else 'no output'}")
            if p.returncode != 0:
                out.append(f"{tag}: `ots verify` failed")
    return out


def check_ledger(
    root: Path,
    *,
    prev: str | None = None,
    trust: TsaTrust = SIGSTORE_TRUST,
    now: dt.datetime | None = None,
    notes: list[str] | None = None,
    abstention_grace_s: float = ABSTENTION_GRACE_S,
    ots_grace_s: float = OTS_GRACE_S,
    ots_verify: bool = False,
    strict_ots: bool = False,
) -> list[str]:
    """All problems found in the ledger checkout at `root` (empty list: pass).

    `strict_ots` refuses a proof file that is not a real timestamp tree (the command line always
    sets it); a Python caller keeps the older byte-scan reading for the test helpers' files.
    `trust` exists for tests (a throwaway TSA root). The command line never passes it.
    `now` switches on the checks that depend on the real clock or on real OpenTimestamps
    proofs: the abstention grace period and every OTS problem (the notes with the OTS state are
    always collected). The command line passes the real time; the tests' fake `ots` writes a
    placeholder, so a call without `now` does not judge proofs. `notes` collects informational
    lines (OTS state per manifest, what was skipped).
    """
    if not (root / "ledger").is_dir():
        return [
            f"{root} has no ledger/ folder (is this a checkout of the ledger branch?)"
        ]
    L = Ledger_(root, trust)
    out = chain_problems(root)
    out += workflow_problems(root)
    if prev:
        out += prefix_problems(root, prev, strict_ots=strict_ots)
    mp, manifests = manifest_problems(L)
    ep, mtimes = measurement_problems(L)
    out += mp + ep
    notes = notes if notes is not None else []
    out += settlement_problems(L, manifests, mtimes, notes)
    out += run_problems(root)
    out += abstention_problems(root, manifests, now=now, grace_s=abstention_grace_s)
    out += recheck_problems(L, notes)
    ots_out = ots_problems(
        L,
        manifests,
        notes,
        now=now,
        grace_s=ots_grace_s,
        run_verify=ots_verify,
        strict_ots=strict_ots,
    )
    return out + (ots_out if now is not None else [])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument(
        "--prev", default=None, help="previous remote head (git ref in the checkout)"
    )
    ap.add_argument("--grace-hours", type=float, default=24.0)
    ap.add_argument("--ots-grace-days", type=float, default=3.0)
    ap.add_argument(
        "--ots-verify",
        action="store_true",
        help="also run `ots verify` on confirmed proofs (needs the ots program and the network)",
    )
    a = ap.parse_args(argv)
    notes: list[str] = []
    try:
        problems = check_ledger(
            a.root.resolve(),
            prev=a.prev,
            now=dt.datetime.now(dt.UTC),
            notes=notes,
            abstention_grace_s=a.grace_hours * 3600,
            ots_grace_s=a.ots_grace_days * 86400,
            ots_verify=a.ots_verify,
            strict_ots=True,
        )
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        # a ledger file with a row of the wrong shape: fail closed with one clean line, no traceback
        print(
            f"error: a ledger file is malformed ({type(e).__name__}: {str(e)[:160]}); "
            "run with --root on a checkout of the ledger branch and look at the row it names",
            file=sys.stderr,
        )
        return 1
    for n in notes:
        print(f"  note: {n}")
    if problems:
        print("FAIL check_ledger")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("OK   check_ledger")
    return 0


if __name__ == "__main__":
    sys.exit(main())
