"""Abstentions are part of the stamped manifest (review follow-up to S6).

A predictor that declines a workload must say so at freeze time. The manifest lists
(predictor, workload_id, failed_checks) for every abstention. `ledger/abstentions.jsonl`
may hold only rows that the stamped manifest of the same freeze lists, so nobody can
abstain after seeing a result.
"""

from __future__ import annotations

import json
from typing import Any

from chipcast.ledger import Ledger
from chipcast.schema import Manifest, ManifestAbstention


class AbstentionError(Exception):
    pass


def _key(predictor: str, workload_id: str, failed_checks: list[str]):
    return (predictor, workload_id, tuple(sorted(failed_checks)))


def to_manifest_entries(abstentions: list[Any]) -> list[ManifestAbstention]:
    """Sorted manifest entries from objects with workload_id, predictor and failed_checks."""
    entries = [
        ManifestAbstention(
            workload_id=a.workload_id,
            predictor=a.predictor,
            failed_checks=sorted(a.failed_checks),
        )
        for a in abstentions
    ]
    return sorted(entries, key=lambda e: (e.predictor, e.workload_id))


def unlisted_rows(led: Ledger, freeze_id: str, manifest: Manifest) -> list[str]:
    """Rows of `abstentions.jsonl` for `freeze_id` that the manifest does not list."""
    path = led.path("ledger", "abstentions.jsonl")
    if not path.exists():
        return []
    listed = {
        _key(a.predictor, a.workload_id, a.failed_checks) for a in manifest.abstentions
    }
    out: list[str] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").split("\n"), start=1):
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            out.append(f"abstentions.jsonl line {n} is not JSON")
            continue
        if not isinstance(row, dict) or row.get("freeze_id") != freeze_id:
            continue
        k = _key(
            str(row.get("predictor")),
            str(row.get("workload_id")),
            [str(c) for c in row.get("failed_checks") or []],
        )
        if k not in listed:
            out.append(
                f"abstentions.jsonl line {n} ({k[0]} on {k[1]}) is not listed in the manifest"
            )
    return out
