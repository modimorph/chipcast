#!/usr/bin/env python3
"""Replay gate (v2 S10 unchanged in v3): re-predict every settled workload with the head code and
with the base code, and fail on a regression.

    uv run python gates/replay.py --base origin/main [--ledger-root DIR | --ledger-ref origin/ledger]

The ledger is read-only: by default `git archive origin/ledger` is unpacked into a temp folder
(nothing is checked out into the repo). For every `ok` settlement:
  - the prediction, the measured value and the 4090 source observation come from the ledger;
  - the workload comes from the tree's own `v0_workloads()`, the cards from the tree's `cards/`;
  - the predictor named in the prediction is run with the tree's own code, at the frozen band
    rule with no error history (`log_errors=()`).
Fail when (a) any predictor raises (an abstention is fine), or (b) the reference predictor's MdAPE
rises by more than 0.5 percentage points in any chip tier, head against base.
"Reference predictor" = predictors whose frozen tier is `default`; while none exists, the
`baseline` predictor (`spec_roofline`). No settled record: the gate passes and says so.

Limits (DECISIONS.md "S10"): the replay uses the tree's cards, workloads and predictor code, but
not the freeze-time history or `log_errors`, so it detects changes in point predictions only.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

MAX_RISE_PP = 0.5
SRC_CHIP = "rtx4090"


# ------------------------------------------------------------------ worker (runs in a subprocess)


def worker(tree: Path, ledger: Path) -> dict:
    sys.path.insert(0, str(tree / "src"))
    from chipcast.cards import load_card
    from chipcast.predictors.base import Context, Observation
    from chipcast.predictors.eff_transfer import EffTransfer
    from chipcast.predictors.spec_roofline import SpecRoofline
    from chipcast.predictors.wave_scaling import WaveScaling
    from chipcast.schema import Kernel, Manifest, Prediction
    from chipcast.workloads import v0_workloads

    registry = {c.name: c for c in (SpecRoofline, WaveScaling, EffTransfer)}
    workloads = {w.workload_id: w for w in v0_workloads()}
    out: dict = {
        "records": 0,
        "errors": [],
        "abstained": 0,
        "skipped": 0,
        "by_tier": {},
    }

    def rows(path: Path) -> list[dict]:
        return (
            [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x]
            if path.exists()
            else []
        )

    settled = [r for r in rows(ledger / "ledger" / "settled.jsonl") if r.get("ok")]
    if not settled:
        return out
    preds: dict[str, Prediction] = {}
    for mf in sorted((ledger / "ledger" / "manifests").glob("*.json")):
        m = Manifest.model_validate_json(mf.read_text(encoding="utf-8"))
        for f in m.files:
            for d in json.loads(
                (ledger / Path(*f.path.split("/"))).read_text(encoding="utf-8")
            ):
                p = Prediction.model_validate(d, context={"skip_id_check": True})
                preds[p.pred_id] = p
    src_obs: dict[str, Observation] = {}
    for mf in sorted((ledger / "ledger" / "measurements" / SRC_CHIP).glob("*.jsonl")):
        for d in rows(mf):
            src_obs[d["workload_id"]] = Observation(
                workload_id=d["workload_id"],
                chip=SRC_CHIP,
                value_ms=float(d["value"]),
                kernels=tuple(Kernel.model_validate(k) for k in d.get("kernels", [])),
            )
    cards: dict[str, object] = {}

    def card(chip: str):
        if chip not in cards:
            cards[chip] = load_card(tree / "cards" / f"{chip}.yaml")
        return cards[chip]

    reference_tier = (
        "default"
        if any(p.predictor.tier == "default" for p in preds.values())
        else "baseline"
    )
    errs_by_tier: dict[str, list[float]] = {}
    for s in settled:
        p = preds.get(s["pred_id"])
        meas_file = (
            ledger
            / "ledger"
            / "measurements"
            / s["measurement"]["chip"]
            / (s["measurement"]["run_id"] + ".jsonl")
        )
        meas = next(
            (
                d
                for d in rows(meas_file)
                if d["workload_id"] == s["measurement"]["workload_id"]
            ),
            None,
        )
        if p is None or meas is None:
            out["errors"].append(
                f"{s['pred_id'][:10]}: prediction or measurement missing in the ledger"
            )
            continue
        w = workloads.get(p.workload_id)
        cls = registry.get(p.predictor.name)
        if w is None or cls is None:
            out["skipped"] += 1
            continue
        out["records"] += 1
        try:
            ctx = Context(
                workload=w,
                src_card=card(SRC_CHIP),
                dst_card=card(p.chip),
                src_obs=src_obs.get(p.workload_id),
            )
            est, _abst = cls().predict(ctx)
        except Exception as e:  # noqa: BLE001  any predictor error fails the gate
            out["errors"].append(
                f"{p.predictor.name} on {p.workload_id}: {type(e).__name__}: {e}"
            )
            continue
        if est is None:
            out["abstained"] += 1
            continue
        if p.predictor.tier == reference_tier:
            value = float(meas["value"])
            errs_by_tier.setdefault(s["tier"], []).append(
                abs(est.point - value) / value * 100.0
            )
    for tier, errs in errs_by_tier.items():
        out["by_tier"][tier] = {"n": len(errs), "mdape": statistics.median(errs)}
    out["reference_tier"] = reference_tier
    return out


# ------------------------------------------------------------------ driver


def run_worker(tree: Path, ledger: Path) -> dict:
    p = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--worker",
            "--tree",
            str(tree),
            "--ledger",
            str(ledger),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if p.returncode != 0:
        return {"fatal": (p.stderr.strip().splitlines() or ["worker failed"])[-1]}
    return json.loads(p.stdout)


def compare(head: dict, base: dict | None) -> list[str]:
    problems: list[str] = []
    if "fatal" in head:
        return [f"head code cannot replay: {head['fatal']}"]
    problems += [f"predictor error: {e}" for e in head["errors"]]
    if base is None or "fatal" in base:
        return problems
    for tier, h in head["by_tier"].items():
        b = base["by_tier"].get(tier)
        if b and h["mdape"] - b["mdape"] > MAX_RISE_PP:
            problems.append(
                f"{tier}: reference predictor MdAPE rose {b['mdape']:.2f}% -> {h['mdape']:.2f}% "
                f"(limit +{MAX_RISE_PP} pp, n={h['n']})"
            )
    return problems


def unpack_ledger(root: Path, ref: str, into: Path) -> bool:
    ok = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", ref],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if ok.returncode != 0:
        return False
    tar = subprocess.run(
        ["git", "archive", ref, "ledger"], cwd=root, capture_output=True, check=False
    )
    if tar.returncode != 0:
        return False
    subprocess.run(["tar", "-x", "-C", str(into)], input=tar.stdout, check=True)
    return True


def check_replay(
    root: Path, base: str, ledger_root: Path | None, ledger_ref: str
) -> tuple[list[str], list[str]]:
    with tempfile.TemporaryDirectory(prefix="chipcast-replay-") as td:
        tmp = Path(td)
        if ledger_root is None:
            ledger_root = tmp / "ledger-tree"
            ledger_root.mkdir()
            if not unpack_ledger(root, ledger_ref, ledger_root):
                return [], [
                    f"{ledger_ref} not found: nothing settled, replay passes vacuously"
                ]
        head = run_worker(root, ledger_root)
        if (
            "fatal" not in head
            and head["records"] + head["skipped"] == 0
            and not head["errors"]
        ):
            return [], ["no settled record in the ledger: replay passes vacuously"]
        base_tree = tmp / "base-tree"
        base_tree.mkdir()
        base_res = None
        mb = (
            subprocess.run(
                ["git", "merge-base", base, "HEAD"],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
            or base
        )
        tar = subprocess.run(
            ["git", "archive", mb, "src", "cards", "suites"],
            cwd=root,
            capture_output=True,
            check=False,
        )
        notes = []
        if tar.returncode == 0:
            subprocess.run(
                ["tar", "-x", "-C", str(base_tree)], input=tar.stdout, check=True
            )
            base_res = run_worker(base_tree, ledger_root)
        else:
            notes.append("base tree unavailable: only predictor errors are checked")
        problems = compare(head, base_res)
        if "fatal" not in head:
            notes.append(
                f"replayed {head['records']} settled records ({head['abstained']} abstained, "
                f"{head['skipped']} outside suite v0); reference tier {head.get('reference_tier')}"
            )
        if base_res and "fatal" in base_res:
            notes.append(
                f"base code could not replay ({base_res['fatal']}): MdAPE comparison skipped"
            )
        return problems, notes


def check(ctx, ledger_root: Path | None = None, ledger_ref: str = "origin/ledger"):
    return check_replay(ctx.root, ctx.base, ledger_root, ledger_ref)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--tree", type=Path)
    ap.add_argument("--ledger", type=Path)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--ledger-root", type=Path, default=None)
    ap.add_argument("--ledger-ref", default="origin/ledger")
    a = ap.parse_args(argv)
    if a.worker:
        print(json.dumps(worker(a.tree, a.ledger)))
        return 0
    problems, notes = check_replay(a.root, a.base, a.ledger_root, a.ledger_ref)
    from _common import report

    return report("replay", problems, notes)


if __name__ == "__main__":
    raise SystemExit(main())
