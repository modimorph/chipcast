"""Wrapped tool `llmfit_estimate` (issue #16): llmfit's own tok/s for one row, read from frozen llmfit JSON (a `plan` file for the number, an `info` file for the confidence label); llmfit itself never runs here.

Each file must hash to the sha256 in the workload params, which the suite copies from the referee's stamped manifest.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

from chipcast.predictors.base import Abstention, Context, Estimate
from chipcast.predictors.intervals import band
from chipcast.predictors.spec_roofline import abstain
from chipcast.schema import Workload

ROOT = Path(__file__).resolve().parents[3]
LLMFIT_PIN = "1.1.20"
MEASURED = ("measured_local", "measured_community")
NO_CLAIM = {"pp_tok_s": "llmfit makes no prompt-speed claim (info prefill_tps is null)"}


def positive(v: object) -> float | None:
    ok = isinstance(v, int | float) and not isinstance(v, bool)
    return float(v) if ok and math.isfinite(v) and v > 0 else None


def load(root: Path, w: Workload, key: str) -> dict:
    rel = str(w.params.get(f"llmfit_{key}", ""))
    path = (root / rel).resolve()
    if not rel or not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"llmfit {key} file {rel!r} is missing")
    data = path.read_bytes()
    got, want = hashlib.sha256(data).hexdigest(), w.params.get(f"llmfit_{key}_sha256")
    if got != want:
        raise ValueError(f"llmfit {key} {rel}: sha256 {got[:12]} != {str(want)[:12]}")
    return json.loads(data.decode("utf-8-sig"))


@dataclass(frozen=True)
class Reading:
    label: str
    plan_tps: float | None
    factor: float | None
    prefill_tps: float | None

    def point(self, metric: object) -> float | None:
        if metric == "pp_tok_s":
            return self.prefill_tps
        if metric != "tok_s" or self.plan_tps is None:
            return None
        return self.plan_tps * (self.factor if self.label == "calibrated" else 1.0)


def read(root: Path, w: Workload) -> Reading:
    name, path = w.params.get("llmfit_name"), w.params.get("llmfit_path")
    plan, info = load(root, w, "plan"), load(root, w, "info")
    m = (info.get("models") or [{}])[0]
    if plan.get("model_name") != name or m.get("name") != name:
        raise ValueError(f"llmfit files name {m.get('name')!r}, the row names {name!r}")
    runs = [r for r in plan.get("run_paths", []) if r.get("path") == path]
    tps = runs[0].get("estimated_tps") if runs and runs[0].get("feasible") else None
    factor = (m.get("estimate_basis") or {}).get("local_calibration")
    vals = (tps, factor, m.get("prefill_tps"))
    return Reading(str(m.get("estimate_confidence")), *map(positive, vals))


class LlmfitEstimate:
    name = "llmfit_estimate"
    tier = "baseline"

    def __init__(self, root: Path = ROOT) -> None:
        self.root = root

    def predict(self, ctx: Context) -> tuple[Estimate | None, Abstention | None]:
        w = ctx.workload
        if w.kind != "llm_decode" or w.params.get("llmfit_version") != LLMFIT_PIN:
            why = f"no frozen llmfit {LLMFIT_PIN} output for {w.workload_id}"
            return None, abstain(self.name, ctx, why)
        try:
            r = read(self.root, w)
        except (OSError, ValueError) as e:
            return None, abstain(self.name, ctx, str(e))
        metric = w.params.get("metric")
        if r.label in MEASURED:
            why = f"measured, not a prediction (llmfit label {r.label})"
            return None, abstain(self.name, ctx, why, "label")
        if r.label == "calibrated":
            why = f"llmfit calibrated from target-chip runs (factor {r.factor}, {r.point(metric)} tok/s): not zero_shot"
            return None, abstain(self.name, ctx, why, "mode")
        if r.label != "estimated":
            return None, abstain(self.name, ctx, f"llmfit label {r.label!r}", "label")
        point = r.point(metric)
        if point is None:
            why = NO_CLAIM.get(str(metric), f"no llmfit estimate for {metric}")
            return None, abstain(self.name, ctx, why)
        low, high, basis = band(point, ctx.log_errors, ctx.dst_card.arch)
        note = f"llmfit {LLMFIT_PIN} label {r.label}, plan run_paths[{w.params.get('llmfit_path')}]"
        return Estimate(point, low, high, basis, notes=(note,)), None
