"""Freeze: predictions + manifest + external timestamp, then commit to `ledger` (v3 S4).

Order (v3 section 4.5):
1. write the prediction files and the manifest;
2. RFC 3161 stamp of the manifest. If it fails the freeze fails (no stamp, no freeze);
3. OpenTimestamps stamp. A failure is logged, not fatal in v0.1;
4. commit to `ledger`, push, and confirm with `git ls-remote`.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from chipcast.abstentions import to_manifest_entries
from chipcast.calibration import (
    calibrated_from_problems,
    earlier_calibration_points,
    freeze_id_time_problem,
    measured_before,
    run_files,
)
from chipcast.ledger import GENESIS_SHA256, Ledger, LedgerError
from chipcast.predictors.base import Abstention
from chipcast.schema import (
    ALLOWED_PREDICTORS,
    CalibratedFrom,
    Manifest,
    ManifestFile,
    Prediction,
    canonical_bytes,
    sha256_hex,
)
from chipcast.witness import (
    TSA_CHAIN_DIR,
    NetIO,
    WitnessError,
    archive_chain,
    ots_stamp,
    tsa_stamp,
    tsa_verify,
    verify_with_archive,
)

log = logging.getLogger("chipcast.freeze")


class FreezeError(Exception):
    pass


@dataclass(frozen=True)
class FreezeResult:
    freeze_id: str
    manifest: Path
    t_freeze_tsa: dt.datetime
    ots_ok: bool
    commit: str


def _prediction_file_bytes(preds: list[Prediction]) -> bytes:
    return canonical_bytes([p.dump() for p in preds]) + b"\n"


def _previous_manifest_sha(led: Ledger) -> str:
    mdir = led.path("ledger", "manifests")
    files = sorted(
        mdir.glob("*.json"), key=lambda p: (p.stem.rsplit(".", 1)[-1], p.stem)
    )
    return sha256_hex(files[-1].read_bytes()) if files else GENESIS_SHA256


def freeze(
    led: Ledger,
    net: NetIO,
    predictions: list[Prediction],
    suite: str,
    chip: str,
    calibration_points: list[str],
    now: dt.datetime | None = None,
    calibrated_from: list[CalibratedFrom] | None = None,
    abstentions: list[Abstention] | None = None,
) -> FreezeResult:
    led.assert_on_ledger()
    if not predictions:
        raise FreezeError("nothing to freeze")
    ids = [p.pred_id for p in predictions]
    if len(set(ids)) != len(ids):
        raise FreezeError("duplicate pred_id in one freeze")
    # Review P1-6: n counts predictions. The same body under two ids (one writes an optional
    # field, one omits it), or two predictions of one (predictor, workload, chip), would be
    # settled twice and counted twice; a low and a high point would also let the author hedge.
    by_meaning: dict[str, str] = {}
    by_slot: dict[tuple[str, str, str], str] = {}
    for p in predictions:
        sem = p.semantic_id()
        if sem in by_meaning:
            raise FreezeError(
                f"predictions {by_meaning[sem][:8]} and {p.pred_id[:8]} have the same body under "
                "two pred_ids; a freeze keeps one"
            )
        by_meaning[sem] = p.pred_id
        slot = (p.predictor.name, p.workload_id, p.chip)
        if slot in by_slot:
            raise FreezeError(
                f"two predictions for {p.predictor.name} on {p.workload_id} ({p.chip}) in one "
                f"freeze ({by_slot[slot][:8]} and {p.pred_id[:8]}); one prediction per "
                "(predictor, workload, chip)"
            )
        by_slot[slot] = p.pred_id
    for p in predictions:
        # issue #17 (review S3-S5 P2-5, E12): only listed (name, tier) pairs may be frozen,
        # even when the object was built around the schema check
        if (p.predictor.name, p.predictor.tier) not in ALLOWED_PREDICTORS:
            raise FreezeError(
                f"predictor {p.predictor.name!r} with tier {p.predictor.tier!r} is not an "
                "allowed (name, tier) pair"
            )
        if p.suite != suite or p.chip != chip:
            raise FreezeError(f"prediction {p.pred_id[:8]} is for {p.suite}/{p.chip}")
        if p.workload_id in calibration_points:
            raise FreezeError(
                f"{p.workload_id} is a calibration point; it must stay out of this freeze's test set"
            )

    # Abstentions made now are stamped with the manifest (review: no abstaining after results).
    abst = list(abstentions or [])
    predicted = {(p.predictor.name, p.workload_id) for p in predictions}
    seen_abst: set[tuple[str, str]] = set()
    for a in abst:
        if a.chip != chip:
            raise FreezeError(f"abstention for {a.workload_id} is for chip {a.chip}")
        k = (a.predictor, a.workload_id)
        if k in seen_abst:
            raise FreezeError(f"duplicate abstention {a.predictor} on {a.workload_id}")
        if k in predicted:
            raise FreezeError(
                f"{a.predictor} both predicts and abstains on {a.workload_id}"
            )
        seen_abst.add(k)

    stamp_time = (now or dt.datetime.now(dt.UTC)).astimezone(dt.UTC)
    freeze_id = f"{suite}.{chip}.{stamp_time:%Y%m%dT%H%M%S}"
    month = f"{stamp_time:%Y-%m}"

    # Calibration rules (review P1-2). A measurement may calibrate only later freezes, and
    # a workload that calibrates a freeze is never a test point of that freeze.
    cal_from = list(calibrated_from or [])
    calibrated = [p for p in predictions if p.transfer_mode == "calibrated"]
    if calibrated and not cal_from:
        raise FreezeError(
            "calibrated predictions need calibrated_from (the measurements they use)"
        )
    if cal_from and not calibrated:
        raise FreezeError("calibrated_from must be empty when nothing is calibrated")
    for c in cal_from:
        if not run_files(led, c.run_id):
            raise FreezeError(f"calibrated_from run {c.run_id} is not in the ledger")
    fed = {c.workload_id for c in cal_from}
    for p in calibrated:
        if p.workload_id in fed:
            raise FreezeError(
                f"{p.workload_id} calibrates this freeze; a calibrated prediction for it is not held out"
            )

    by_predictor: dict[str, list[Prediction]] = defaultdict(list)
    for p in predictions:
        by_predictor[p.predictor.name].append(p)

    written: list[Path] = []
    files: list[ManifestFile] = []
    manifest_path = led.path("ledger", "manifests", f"{freeze_id}.json")
    try:
        for name in sorted(by_predictor):
            rel = f"ledger/predictions/{month}/{freeze_id}.{name}.json"
            target = led.path(rel)
            if target.exists():
                raise FreezeError(f"{rel} already exists; the ledger is append-only")
            data = _prediction_file_bytes(by_predictor[name])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            written.append(target)
            files.append(ManifestFile(path=rel, sha256=sha256_hex(data)))

        if manifest_path.exists():
            raise FreezeError(f"{freeze_id} already exists")
        suite_sha = None
        if suite != "v0":
            suite_file = led.repo / "suites" / f"{suite}.yaml"
            if not suite_file.is_file():
                raise FreezeError(f"suite file {suite_file} not found")
            suite_sha = sha256_hex(suite_file.read_bytes())
        manifest = Manifest(
            freeze_id=freeze_id,
            suite_sha256=suite_sha,
            files=files,
            pred_ids=sorted(ids),
            calibration_points=sorted(calibration_points),
            calibrated_from=sorted(cal_from, key=lambda c: (c.run_id, c.workload_id)),
            abstentions=to_manifest_entries(abst),
            prev_manifest_sha256=_previous_manifest_sha(led),
            git_parent=led.head(),
        )
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_bytes(canonical_bytes(manifest.dump()) + b"\n")
        written.append(manifest_path)

        # Step 2: the external clock. No stamp, no freeze.
        try:
            tsr = tsa_stamp(net, manifest_path)
            written.append(tsr)
            chain_file, new, chain = archive_chain(
                net, led.path(*TSA_CHAIN_DIR.split("/")), trust=led.tsa_trust
            )
            if new:
                written.append(chain_file)
            t_freeze = tsa_verify(manifest_path, tsr, chain, trust=led.tsa_trust)
        except WitnessError as e:
            raise FreezeError(f"no stamp, no freeze: {e}") from e

        # Checks that need the verified TSA time (review N1): the name must not lie about
        # the time, and "earlier" is decided by the TSA clock only.
        problem = freeze_id_time_problem(freeze_id, t_freeze)
        if problem:
            raise FreezeError(problem)
        chain_dir = led.path(*TSA_CHAIN_DIR.split("/"))
        earlier = earlier_calibration_points(led, chip, freeze_id, t_freeze, chain_dir)
        for p in predictions:
            if p.held_out and p.workload_id in earlier:
                raise FreezeError(
                    f"{p.workload_id} was an earlier calibration point; held_out=true is false"
                )
        # Review N2: calibrated_from may name only earlier calibration points, and a
        # calibrated prediction claiming held_out must not target a workload already measured.
        problems = calibrated_from_problems(cal_from, earlier)
        if problems:
            raise FreezeError(problems[0])
        seen = measured_before(led, chip, t_freeze, chain_dir)
        for p in calibrated:
            if p.held_out and p.workload_id in seen:
                raise FreezeError(
                    f"{p.workload_id} was measured before this freeze; held_out=true is false"
                )

        # Step 3: second witness, not fatal.
        ots_ok = True
        try:
            ots = ots_stamp(net, manifest_path, manifest_path.with_suffix(".ots"))
            written.append(ots)
        except WitnessError as e:
            ots_ok = False
            log.warning(
                "OpenTimestamps stamp failed for %s (not fatal in v0.1): %s",
                freeze_id,
                e,
            )
    except BaseException:
        for f in written:
            f.unlink(missing_ok=True)
        raise

    # Step 4: commit and push to `ledger`; confirm with ls-remote.
    try:
        sha = led.commit(f"freeze: {suite} {chip} {len(predictions)} predictions")
    except LedgerError as e:
        # A hook or git refused the commit. Leave no stamped files behind, so a retry works.
        led.reset_worktree(written)
        raise FreezeError(f"freeze {freeze_id} could not be committed: {e}") from e
    if sha is None:
        raise FreezeError("freeze produced no change to commit")
    try:
        led.push()
    except LedgerError as e:
        raise FreezeError(
            f"freeze {freeze_id} is committed locally ({sha[:8]}) but not on origin: {e}"
        ) from e
    return FreezeResult(freeze_id, manifest_path, t_freeze, ots_ok, sha)


def assert_frozen(led: Ledger, freeze_id: str) -> dt.datetime:
    """The runner's gate: the token verifies and the manifest is on origin/ledger.

    Returns t_freeze_tsa. Raises FreezeError otherwise.
    """
    rel = f"ledger/manifests/{freeze_id}.json"
    manifest = led.path(rel)
    tsr = manifest.with_suffix(".tsr")
    if not manifest.exists() or not tsr.exists():
        raise FreezeError(f"{freeze_id}: manifest or token missing")
    try:
        t = verify_with_archive(
            manifest, tsr, led.path(*TSA_CHAIN_DIR.split("/")), trust=led.tsa_trust
        )
    except WitnessError as e:
        raise FreezeError(f"{freeze_id}: token does not verify: {e}") from e
    commit = led.commit_for_path(rel)
    remote = led.remote_head()
    if commit is None or remote is None or not led.is_ancestor(commit, remote):
        raise FreezeError(f"{freeze_id}: manifest commit is not on origin/ledger")
    return t
