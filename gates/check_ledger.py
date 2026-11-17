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
   abstention the manifest does not list.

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
from chipcast.schema import (
    GENESIS_SHA256,
    Manifest,
    Prediction,
    Settlement,
    sha256_hex,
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


def chain_problems(root: Path) -> list[str]:
    out = []
    for name in CHAINED:
        try:
            verify_chain(root / "ledger" / name)
        except LedgerError as e:
            out.append(f"chain: {e}")
    return out


def prefix_problems(root: Path, prev: str) -> list[str]:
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
        elif new != old:
            out.append(f"{rel}: an existing ledger file changed")
    return out


class Ledger_:
    """Read-only view of a ledger checkout."""

    def __init__(self, root: Path, trust: TsaTrust):
        self.root, self.trust = root, trust
        self.chain_dir = root.joinpath(*TSA_CHAIN_DIR.split("/"))

    def verify(self, path: Path) -> dt.datetime:
        return verify_with_archive(
            path, path.with_suffix(".tsr"), self.chain_dir, trust=self.trust
        )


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


def settlement_problems(L: Ledger_, manifests, mtimes) -> list[str]:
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
        meas = next(
            (
                json.loads(x)
                for x in mt.read_text(encoding="utf-8").split("\n")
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
        elif s.ok and s.tier != "T0":
            out.append(f"{tag}: ok=true on a rented chip with order_witness=self")
    return out


def abstention_problems(root: Path, manifests) -> list[str]:
    out: list[str] = []
    settled = {r["freeze_id"] for r in _rows(root / "ledger" / "settled.jsonl")}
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
    for fid in set(by_freeze) - set(manifests):
        out.append(
            f"abstentions.jsonl: rows name freeze {fid!r}, which has no manifest"
        )
    return out


def check_ledger(
    root: Path, *, prev: str | None = None, trust: TsaTrust = SIGSTORE_TRUST
) -> list[str]:
    """All problems found in the ledger checkout at `root` (empty list: pass).

    `trust` exists for tests (a throwaway TSA root). The command line never passes it.
    """
    if not (root / "ledger").is_dir():
        return [
            f"{root} has no ledger/ folder (is this a checkout of the ledger branch?)"
        ]
    L = Ledger_(root, trust)
    out = chain_problems(root)
    if prev:
        out += prefix_problems(root, prev)
    mp, manifests = manifest_problems(L)
    ep, mtimes = measurement_problems(L)
    out += mp + ep
    out += settlement_problems(L, manifests, mtimes)
    out += abstention_problems(root, manifests)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument(
        "--prev", default=None, help="previous remote head (git ref in the checkout)"
    )
    a = ap.parse_args(argv)
    problems = check_ledger(a.root.resolve(), prev=a.prev)
    if problems:
        print("FAIL check_ledger")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("OK   check_ledger")
    return 0


if __name__ == "__main__":
    sys.exit(main())
