"""Wrapped tool (issue #83): one arm's tok/s for one row, read from the offload referee's stamped `oref.manifest/v1`; the referee itself never runs here. `oref_offload` reads the referee's own offload arm, `oref_llmfit` its llmfit arm, so chipcast scores the exact frozen numbers the referee scores."""

from __future__ import annotations

import functools
import hashlib
import json
from pathlib import Path

from chipcast.predictors.base import Abstention, Context, Estimate
from chipcast.predictors.intervals import band
from chipcast.predictors.llmfit_estimate import ROOT, positive
from chipcast.predictors.spec_roofline import abstain

KINDS = ("moe_offload_decode", "llm_decode")


@functools.cache
def manifest(path: Path, sha256: str) -> dict:
    data = path.read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != sha256:
        raise ValueError(f"{path.name}: sha256 {got[:12]} != {sha256[:12]}")
    return json.loads(data)


def arm_key(p: dict) -> str:
    return f"{p['name']}@{p['version']}:{p['mode']}"


def frozen(m: dict, row: object, metric: object, arm: str) -> dict:
    hits = [
        p
        for p in m["predictions"]
        if (p["row_id"], p["metric"], arm_key(p["predictor"])) == (row, metric, arm)
    ]
    if len(hits) != 1:
        raise ValueError(f"{len(hits)} frozen predictions for {row} {metric} {arm}")
    return hits[0]


class OrefFrozen:
    name: str
    tier: str
    arm_param: str

    def __init__(self, root: Path = ROOT) -> None:
        self.root = root

    def read(self, params: dict, arm: str) -> dict:
        rel = str(params.get("oref_manifest", ""))
        path = (self.root / rel).resolve()
        if (
            not rel
            or not path.is_relative_to(self.root.resolve())
            or not path.is_file()
        ):
            raise ValueError(f"referee manifest {rel!r} is missing")
        m = manifest(path, str(params.get("oref_manifest_sha256")))
        return frozen(m, params.get("oref_row"), params.get("oref_metric"), arm)

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        w = ctx.workload
        arm = w.params.get(self.arm_param)
        if w.kind not in KINDS or not isinstance(arm, str):
            why = f"no frozen referee arm {self.arm_param} for {w.workload_id}"
            return None, abstain(self.name, ctx, why)
        try:
            p = self.read(w.params, arm)
        except (OSError, ValueError, KeyError, TypeError) as e:
            return None, abstain(self.name, ctx, str(e))
        if p.get("label") != "estimated":
            why = f"referee label {p.get('label')!r}, not estimated"
            return None, abstain(self.name, ctx, why, "label")
        point = positive(p.get("value_tok_s"))
        if point is None:
            return None, abstain(self.name, ctx, f"no positive frozen value for {arm}")
        low, high, basis = band(point, ctx.log_errors, ctx.dst_card.arch)
        note = f"{arm} frozen in {w.params.get('oref_freeze_id')}"
        return Estimate(point, low, high, basis, notes=(note,)), None


class OrefOffload(OrefFrozen):
    name = "oref_offload"
    tier = "candidate"
    arm_param = "oref_arm"


class OrefLlmfit(OrefFrozen):
    name = "oref_llmfit"
    tier = "baseline"
    arm_param = "oref_llmfit_arm"
