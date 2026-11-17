"""Calibration bookkeeping shared by freeze and settle (review P1-2).

Rule (v2 section 4.3): a measurement may calibrate only predictions frozen after it,
and a workload that calibrated a freeze is never a held-out test point for it.
`held_out` is computed here from the ledger, never taken from the predictor.
"""

from __future__ import annotations

from pathlib import Path

from chipcast.ledger import Ledger
from chipcast.schema import Manifest


def run_files(led: Ledger, run_id: str) -> list[tuple[Path, Path]]:
    """(measurement file, token file) for `run_id` under any chip folder."""
    root = led.path("ledger", "measurements")
    if not root.is_dir():
        return []
    return [(m, m.with_suffix(".tsr")) for m in sorted(root.glob(f"*/{run_id}.jsonl"))]


def earlier_calibration_points(led: Ledger, chip: str, freeze_id: str) -> set[str]:
    """Workloads that earlier manifests of `chip` named as calibration points.

    "Earlier" is the timestamp in the freeze_id (the stamped time is only known after
    verification; a manifest dropped in later with an older name is review item P2-8).
    """
    stamp = freeze_id.rsplit(".", 1)[-1]
    out: set[str] = set()
    mdir = led.path("ledger", "manifests")
    for f in sorted(mdir.glob("*.json")) if mdir.is_dir() else []:
        if f.stem == freeze_id or f.stem.split(".")[1] != chip:
            continue
        if f.stem.rsplit(".", 1)[-1] >= stamp:
            continue
        out |= set(
            Manifest.model_validate_json(f.read_text("utf-8")).calibration_points
        )
    return out


def computed_held_out(
    workload_id: str,
    manifest: Manifest,
    earlier_points: set[str],
) -> bool:
    """True only if the workload calibrated nothing that feeds this prediction."""
    return (
        workload_id not in {c.workload_id for c in manifest.calibrated_from}
        and workload_id not in manifest.calibration_points
        and workload_id not in earlier_points
    )
