"""Calibration bookkeeping shared by freeze and settle (review P1-2).

Rule (v2 section 4.3): a measurement may calibrate only predictions frozen after it,
and a workload that calibrated a freeze is never a held-out test point for it.
`held_out` is computed here from the ledger, never taken from the predictor.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from chipcast.ledger import Ledger
from chipcast.schema import CalibratedFrom, Manifest
from chipcast.witness import WitnessError, verify_with_archive


def run_files(led: Ledger, run_id: str) -> list[tuple[Path, Path]]:
    """(measurement file, token file) for `run_id` under any chip folder."""
    root = led.path("ledger", "measurements")
    if not root.is_dir():
        return []
    return [(m, m.with_suffix(".tsr")) for m in sorted(root.glob(f"*/{run_id}.jsonl"))]


FREEZE_ID_SKEW_S = (
    300  # the freeze_id time may differ from the TSA time by at most this
)


def freeze_id_time(freeze_id: str) -> dt.datetime:
    """The time written in a freeze_id (`<suite>.<chip>.<yyyymmddThhmmss>`, UTC)."""
    return dt.datetime.strptime(freeze_id.rsplit(".", 1)[-1], "%Y%m%dT%H%M%S").replace(
        tzinfo=dt.UTC
    )


def freeze_id_time_problem(freeze_id: str, t_tsa: dt.datetime) -> str | None:
    """None if the freeze_id time is within FREEZE_ID_SKEW_S of the TSA time (review N1).

    The freeze_id is chosen by the author. Without this check a manifest could carry
    any date in its name. Ordering never uses the name; this keeps the name honest.
    """
    gap = abs((freeze_id_time(freeze_id) - t_tsa).total_seconds())
    if gap <= FREEZE_ID_SKEW_S:
        return None
    return (
        f"freeze_id time {freeze_id_time(freeze_id):%Y-%m-%dT%H:%M:%SZ} is {gap:.0f} s "
        f"from the TSA time {t_tsa:%Y-%m-%dT%H:%M:%SZ}, limit {FREEZE_ID_SKEW_S} s"
    )


def earlier_manifests(
    led: Ledger,
    chip: str,
    freeze_id: str,
    t_freeze: dt.datetime,
    chain_dir: Path,
) -> list[Manifest]:
    """Manifests of `chip` stamped before `t_freeze`, ordered by their verified TSA time.

    The order comes from the RFC 3161 token, never from a file name (review N1).
    A manifest whose token does not verify cannot be placed in time, so it counts as
    earlier: the safe side, because it only ever removes held-out status.
    """
    found: list[tuple[dt.datetime, Manifest]] = []
    mdir = led.path("ledger", "manifests")
    for f in sorted(mdir.glob("*.json")) if mdir.is_dir() else []:
        if f.stem == freeze_id or f.stem.split(".")[1] != chip:
            continue
        try:
            t = verify_with_archive(
                f, f.with_suffix(".tsr"), chain_dir, trust=led.tsa_trust
            )
        except (WitnessError, OSError):
            t = dt.datetime.min.replace(tzinfo=dt.UTC)
        if t < t_freeze:
            found.append((t, Manifest.model_validate_json(f.read_text("utf-8"))))
    return [m for _, m in sorted(found, key=lambda x: x[0])]


def earlier_calibration_points(
    led: Ledger,
    chip: str,
    freeze_id: str,
    t_freeze: dt.datetime,
    chain_dir: Path,
) -> set[str]:
    """Workloads that manifests of `chip` stamped before `t_freeze` named as calibration points."""
    out: set[str] = set()
    for m in earlier_manifests(led, chip, freeze_id, t_freeze, chain_dir):
        out |= set(m.calibration_points)
    return out


def measured_before(
    led: Ledger, chip: str, t_freeze: dt.datetime, chain_dir: Path
) -> set[str]:
    """Workloads with a measurement on `chip` stamped at or before `t_freeze` (review N2).

    Any such workload was seen before the freeze, whatever its transfer_mode says.
    A measurement file whose token does not verify cannot be placed in time, so it
    counts as seen (safe side: it only removes held-out status).
    """
    out: set[str] = set()
    root = led.path("ledger", "measurements", chip)
    for f in sorted(root.glob("*.jsonl")) if root.is_dir() else []:
        try:
            t = verify_with_archive(
                f, f.with_suffix(".tsr"), chain_dir, trust=led.tsa_trust
            )
        except (WitnessError, OSError):
            t = None
        if t is not None and t > t_freeze:
            continue
        for line in f.read_text("utf-8").split("\n"):
            try:
                wid = json.loads(line).get("workload_id") if line else None
            except (ValueError, AttributeError):
                wid = None
            if isinstance(wid, str):
                out.add(wid)
    return out


def calibrated_from_problems(
    calibrated_from: list[CalibratedFrom], earlier_points: set[str]
) -> list[str]:
    """`calibrated_from` may name only workloads that earlier manifests of the chip
    listed as calibration points (review N2; v3 4.3: only listed points calibrate)."""
    return [
        f"calibrated_from names {c.workload_id} (run {c.run_id}), which no earlier "
        "manifest of this chip listed as a calibration point"
        for c in calibrated_from
        if c.workload_id not in earlier_points
    ]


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
