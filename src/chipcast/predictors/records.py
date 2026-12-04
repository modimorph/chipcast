"""Turn predictor output into frozen-ready `Prediction` records and abstentions."""

from __future__ import annotations

from collections.abc import Callable

from chipcast.abstentions import AbstentionError
from chipcast.llm_suite import metric_of
from chipcast.predictors.base import Abstention, Context, Observation, Predictor
from chipcast.predictors.preconditions import evaluate
from chipcast.schema import Card, Manifest, Prediction, Workload, make_prediction

INTERVAL = 0.8


def build_records(
    predictor: Predictor,
    workloads: list[Workload],
    src_card: Card,
    dst_card: Card,
    history: dict[str, Observation],
    *,
    version: str,
    created_utc: str,
    history_cutoff_utc: str,
    src_ref: str,
    dst_ref: str,
    errors_for: Callable[[Workload], tuple[float, ...]] | None = None,
    author: str = "tool",
) -> tuple[list[Prediction], list[Abstention]]:
    """zero_shot records for every workload the predictor will answer for.

    `held_out` is written True for a zero_shot record; settle recomputes it anyway.
    A predictor with `zero_shot_ok = False` (it reads target measurements) abstains, check `mode`.
    """
    preds: list[Prediction] = []
    abstentions: list[Abstention] = []
    for w in workloads:
        ctx = Context(
            workload=w,
            src_card=src_card,
            dst_card=dst_card,
            src_obs=history.get(w.workload_id),
            log_errors=errors_for(w) if errors_for else (),
        )
        if not getattr(predictor, "zero_shot_ok", True):
            why = (
                f"{predictor.name} uses target-card measurements: not zero_shot, "
                "and no calibrated freeze path exists yet (card update PR)"
            )
            abstentions.append(
                Abstention(
                    workload_id=w.workload_id,
                    predictor=predictor.name,
                    chip=dst_card.chip,
                    failed_checks=["mode"],
                    reasons=[why],
                )
            )
            continue
        est, abst = predictor.predict(ctx)
        if abst is not None:
            abstentions.append(abst)
            continue
        assert est is not None
        pre = evaluate(w, src_card, dst_card, ctx.src_obs)
        preds.append(
            make_prediction(
                {
                    "suite": w.suite,
                    "workload_id": w.workload_id,
                    "class": w.klass,
                    "kind": w.kind,
                    "metric": metric_of(w),
                    "chip": dst_card.chip,
                    "predictor": {
                        "name": predictor.name,
                        "version": version,
                        "tier": predictor.tier,
                    },
                    "transfer_mode": "zero_shot",
                    "held_out": True,
                    "inputs": {
                        "src_card": src_ref,
                        "dst_card": dst_ref,
                        "history_cutoff_utc": history_cutoff_utc,
                        "expected_instr_class": pre.expected_instr_class,
                    },
                    "point": est.point,
                    "low": est.low,
                    "high": est.high,
                    "interval": INTERVAL,
                    "author": author,
                    "created_utc": created_utc,
                    "instr_match": pre.instr_match,
                    "slice": "in" if pre.in_slice else "out",
                    "precondition_reasons": pre.reasons,
                }
            )
        )
    return preds, abstentions


def write_abstentions(led, abstentions: list[Abstention], freeze_id: str) -> int:
    """Append each abstention to `ledger/abstentions.jsonl` (hash-chained). Returns the count.

    Every abstention must already be listed in the stamped manifest of `freeze_id`
    (`freeze(..., abstentions=...)`), with the same predictor, workload and failed checks.
    Otherwise this raises `AbstentionError` and writes nothing.
    """
    mpath = led.path("ledger", "manifests", f"{freeze_id}.json")
    if not mpath.exists():
        raise AbstentionError(f"manifest {freeze_id} not found; freeze first")
    listed = {
        (a.predictor, a.workload_id, tuple(a.failed_checks))
        for a in Manifest.model_validate_json(mpath.read_text("utf-8")).abstentions
    }
    unlisted = [
        a
        for a in abstentions
        if (a.predictor, a.workload_id, tuple(sorted(a.failed_checks))) not in listed
    ]
    if unlisted:
        raise AbstentionError(
            f"{len(unlisted)} abstention(s) are not listed in the stamped manifest "
            f"{freeze_id}, first: {unlisted[0].predictor} on {unlisted[0].workload_id}"
        )
    for a in abstentions:
        led.append("abstentions.jsonl", {**a.dump(), "freeze_id": freeze_id})
    return len(abstentions)
