"""Settle: join frozen predictions with a measurement run and run the validity checks.

`ok` means "valid record", never "accurate prediction". The checks (v3 S4), in order:

1. `prediction_hashes`: file hashes match the manifest; `pred_id` matches the body;
   `ledger/abstentions.jsonl` holds no row for this freeze that the manifest does not list.
2. `manifest_tsa`: the manifest token verifies against an archived chain -> t_freeze_tsa,
   and the time in the freeze_id is within 300 s of it (review N1). Manifests are ordered
   by this TSA time, never by their names.
3. `order` (the core check): for rented chips `t_freeze_tsa + 60 s < t_start_provider`,
   from the stored raw provider answer. The raw answer counts only when its own RFC 3161
   token verifies for the exact bytes (a missing record is fetched through `net` and
   stamped by settle), and the token time is not before the start time it reports.
   The Settlement carries `provider_raw_sha256`. For `pc4090` the witness is `self` (T0 only).
4. `measurement_tsa`: the measurement file's token verifies (t_end_tsa) and
   `t_start_provider <= t_end_tsa`; `t_freeze_tsa <= t_end_tsa` for every record.
5. `workload_env`: ids match, env fields present, run belongs to this freeze, each line's
   `run_id` equals the run file's name, the workload appears once in the file (issue #17: a
   rerun that keeps the best line is refused), no anomaly,
   the workload is not one of the manifest's `calibration_points`, and the calibration
   rules hold: `held_out` is computed here (a claim of true is checked, never trusted;
   false whenever the chip+workload has a measurement stamped before the freeze, any
   transfer_mode), `calibrated_from` names only earlier calibration points,
   `history_cutoff_utc <= t_freeze_tsa`, and every `calibrated_from` run was stamped
   before the freeze.
6. `bookkeeping_ancestry`: the manifest commit is an ancestor of origin/ledger.
   This is bookkeeping, never evidence of time.

Every check runs and is recorded. The record is written even when a check fails.

Before anything is written, `settle_run` asks the ledger to verify `settled.jsonl` (hash chain
and byte prefix of the remote copy). A file that fails is refused and nothing is written.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from chipcast.abstentions import unlisted_rows
from chipcast.calibration import (
    calibrated_from_problems,
    computed_held_out,
    earlier_calibration_points,
    freeze_id_time_problem,
    measured_before,
    run_files,
)
from chipcast.ledger import Ledger
from chipcast.runner_gate import RENTED_PROVIDERS
from chipcast.schema import (
    CheckResult,
    InstrMatch,
    Manifest,
    Measurement,
    MeasurementRef,
    Prediction,
    Settlement,
    sha256_hex,
)
from chipcast.witness import (
    TSA_CHAIN_DIR,
    NetIO,
    ProviderTimeUnavailable,
    WitnessError,
    app_name_for_manifest,
    parse_provider_app_name,
    parse_provider_start,
    provider_start,
    tsa_stamp,
    verify_with_archive,
)

ORDER_SKEW_S = 60  # absorbs clock skew between the TSA and the provider

CHIP_TIER = {
    "rtx4090": "T0",
    "h100_sxm": "T1",
    "h200": "T1",
    "b200": "T2",
    "b300": "T2",
}
# One list of rented providers for the runner gate, the spend gate and settle (issue #33): a
# provider that the gates call rented must also be settled as rented.
RENTED = RENTED_PROVIDERS


def unproven_rented(tier: str, witness: str) -> bool:
    """The one rule for a rented-chip record whose start has no provider witness (review P1-4).

    v3 section 5.2 (line 324): when no provider-side start time exists, the record settles with
    `order_witness: self`. It is a valid settlement (`ok` can be true), it is never order-proven,
    scoring excludes it, and it fails go-bar item 1, which the report says. `settle` writes such a
    row and `check_ledger` accepts it, both through this function; neither treats it as an
    error. A tier T0 record (the own machine) is not covered: it never claims a provider witness.
    """
    return tier != "T0" and witness != "provider"


class SettleError(Exception):
    pass


def _utc(t: dt.datetime | None) -> str | None:
    return t.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


@dataclass
class _Meas:
    """A measurement line, valid or not."""

    run_id: str
    chip: str
    workload_id: str
    value: float
    provider: str
    job_id: str
    claimed_witness: str
    freeze_id: str
    anomaly: Any
    kernel_classes: list[str]
    valid: bool
    problems: list[str] = field(default_factory=list)


def _read_measurements(path: Path) -> list[_Meas]:
    out: list[_Meas] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").split("\n"), start=1):
        if not line:
            continue
        try:
            raw = json.loads(line)
        except ValueError as e:
            raise SettleError(f"{path.name} line {n}: not JSON") from e
        if not isinstance(raw, dict) or not isinstance(raw.get("value"), int | float):
            raise SettleError(f"{path.name} line {n}: no numeric value")
        problems: list[str] = []
        try:
            Measurement.model_validate(raw)
        except ValidationError as e:
            problems = [
                f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()
            ]
        pj = (
            raw.get("provider_job") if isinstance(raw.get("provider_job"), dict) else {}
        )
        out.append(
            _Meas(
                run_id=str(raw.get("run_id")),
                chip=str(raw.get("chip")),
                workload_id=str(raw.get("workload_id")),
                value=float(raw["value"]),
                provider=str(raw.get("provider")),
                job_id=str(pj.get("job_id")),
                claimed_witness=str(raw.get("order_witness")),
                freeze_id=str(raw.get("freeze_id")),
                anomaly=raw.get("anomaly"),
                kernel_classes=[
                    str(k.get("instr_class"))
                    for k in raw.get("kernels", [])
                    if isinstance(k, dict)
                ],
                valid=not problems,
                problems=problems,
            )
        )
    return out


def observed_instr_match(kernel_classes: list[str], expected: str | None) -> InstrMatch:
    """Compare the measured kernel classes with the class the predictor expected.

    Helper kernels of class `none` (memset, elementwise) next to a real compute kernel
    are ignored (review P2-4). If every kernel is `none`, they are compared as they are
    (a CUDA-core gemv really is `none`).
    """
    if expected is None or not kernel_classes or "unknown" in kernel_classes:
        return "unknown"
    compute = [c for c in kernel_classes if c != "none"]
    classes = compute or kernel_classes
    return "same" if all(c == expected for c in classes) else "differs"


def _load_predictions(
    led: Ledger, manifest: Manifest
) -> tuple[list[Prediction], list[str]]:
    """Predictions from the files named in the manifest, plus file-level problems."""
    preds: list[Prediction] = []
    problems: list[str] = []
    for f in manifest.files:
        target = led.path(*f.path.split("/"))
        if not target.exists():
            problems.append(f"{f.path} is missing")
            continue
        data = target.read_bytes()
        if sha256_hex(data) != f.sha256:
            problems.append(f"{f.path} sha256 differs from the manifest")
        try:
            for d in json.loads(data):
                preds.append(
                    Prediction.model_validate(d, context={"skip_id_check": True})
                )
        except (ValueError, ValidationError) as e:
            raise SettleError(f"{f.path} cannot be parsed: {e}") from e
    return preds, problems


def _calibration_problems(
    led: Ledger,
    manifest: Manifest,
    t_freeze: dt.datetime | None,
    chain_dir: Path,
) -> list[str]:
    """Problems with the measurements a calibrated freeze says it was fitted on."""
    out: list[str] = []
    for c in manifest.calibrated_from:
        files = run_files(led, c.run_id)
        if not files:
            out.append(f"calibrated_from run {c.run_id} is not in the ledger")
            continue
        mfile, tsr = files[0]
        try:
            t_cal = verify_with_archive(mfile, tsr, chain_dir, trust=led.tsa_trust)
        except (WitnessError, OSError) as e:
            out.append(f"calibrated_from run {c.run_id} has no valid stamp: {e}")
            continue
        if t_freeze is not None and not t_cal < t_freeze:
            out.append(
                f"calibrated_from run {c.run_id} ended after the freeze ({_utc(t_cal)} >= {_utc(t_freeze)})"
            )
        wids = {
            json.loads(x).get("workload_id")
            for x in mfile.read_text(encoding="utf-8").split("\n")
            if x
        }
        if c.workload_id not in wids:
            out.append(
                f"calibrated_from run {c.run_id} has no line for {c.workload_id}"
            )
    return out


def _utc_parse(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).astimezone(dt.UTC)


@dataclass
class _ProviderRecord:
    """The stored raw provider answer of a run, and whether it is bound to a stamp."""

    text: str | None = None
    sha256: str | None = None
    t_stamp: dt.datetime | None = None  # TSA time of the raw file; None = unbound
    err: str = ""

    @property
    def bound(self) -> bool:
        return self.text is not None and self.t_stamp is not None


def _provider_record(
    led: Ledger,
    net: NetIO | None,
    run_id: str,
    measurements: list[_Meas],
    chain_dir: Path,
) -> _ProviderRecord:
    """Load the raw provider answer for `run_id`; fetch and stamp it when it is missing.

    A raw file with no token, or a token that does not verify for the exact bytes, is
    unbound: it proves nothing (v3 section 4.1: the record is fetched by settle and stored
    raw; the author must not be able to write or edit it).
    """
    raw_path = led.path("ledger", "witness", "provider", f"{run_id}.json")
    tsr_path = raw_path.with_suffix(".tsr")
    if not raw_path.exists():
        claims = [m for m in measurements if m.claimed_witness == "provider"]
        rented = [m for m in claims if m.provider in RENTED]
        if net is None or not rented:
            return _ProviderRecord()
        first = rented[0]
        try:
            fetched = provider_start(net, first.provider, first.job_id)
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            raw_path.write_text(fetched.raw, encoding="utf-8")
            tsa_stamp(net, raw_path, out=tsr_path)
        except WitnessError as e:  # includes ProviderTimeUnavailable
            raw_path.unlink(missing_ok=True)
            tsr_path.unlink(missing_ok=True)
            return _ProviderRecord(err=f"could not fetch the provider record: {e}")
    data = raw_path.read_bytes()
    rec = _ProviderRecord(
        text=data.decode("utf-8", errors="replace"), sha256=sha256_hex(data)
    )
    if not tsr_path.exists():
        rec.err = "stored provider record has no TSA token (unbound)"
        return rec
    try:
        rec.t_stamp = verify_with_archive(
            raw_path, tsr_path, chain_dir, trust=led.tsa_trust
        )
    except (WitnessError, OSError) as e:
        rec.err = f"stored provider record is not bound to its token: {e}"
    return rec


@dataclass
class RunFacts:
    """Everything about one (freeze, run) that is the same for every prediction.

    Built by `gather_facts` from stored files (plus, for `settle_run` only, a network fetch of a
    missing provider record). `check_ledger` builds the same facts from a ledger checkout and
    re-runs `evaluate` on every stored settlement (issue #17).
    """

    freeze_id: str
    run_id: str
    chip: str
    chip_tier: str
    manifest: Manifest
    manifest_sha: str
    measurements: list[_Meas]
    by_workload: dict[str, _Meas]
    line_count: dict[str, int]
    preds: list[Prediction]
    file_problems: list[str]
    t_freeze: dt.datetime | None
    freeze_err: str
    t_end: dt.datetime | None
    end_err: str
    prov: _ProviderRecord
    earlier_points: set[str]
    seen_before: set[str]
    name_problem: str | None
    calib_problems: list[str]
    abstention_problems: list[str]
    manifest_commit: str | None
    ancestry_ok: bool | None  # None: not evaluated (a read-only re-check skips it)
    remote_ref: str


def gather_facts(
    led: Ledger,
    freeze_id: str,
    run_id: str,
    *,
    net: NetIO | None = None,
    remote_ref: str = "origin/ledger",
    tier: str | None = None,
    check_ancestry: bool = True,
) -> RunFacts:
    """Read the stored files of a freeze and a run and verify what can be verified offline."""
    manifest_rel = f"ledger/manifests/{freeze_id}.json"
    manifest_path = led.path(*manifest_rel.split("/"))
    if not manifest_path.exists():
        raise SettleError(f"manifest {freeze_id} not found")
    manifest = Manifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    manifest_sha = sha256_hex(manifest_path.read_bytes())
    chip = freeze_id.split(".")[1]
    chip_tier = tier or CHIP_TIER.get(chip)
    if chip_tier is None:
        raise SettleError(f"no tier known for chip {chip!r}; pass tier=")

    meas_rel = f"ledger/measurements/{chip}/{run_id}"
    meas_path = led.path(*f"{meas_rel}.jsonl".split("/"))
    meas_tsr = led.path(*f"{meas_rel}.tsr".split("/"))
    if not meas_path.exists():
        raise SettleError(f"measurement file for run {run_id} not found")
    measurements = _read_measurements(meas_path)
    by_workload = {m.workload_id: m for m in measurements}
    # issue #17 / review S3-S5 P2-2 (E5): a workload may appear once per run file
    line_count: dict[str, int] = {}
    for m in measurements:
        line_count[m.workload_id] = line_count.get(m.workload_id, 0) + 1

    preds, file_problems = _load_predictions(led, manifest)
    chain_dir = led.path(*TSA_CHAIN_DIR.split("/"))

    t_freeze: dt.datetime | None = None
    freeze_err = ""
    try:
        t_freeze = verify_with_archive(
            manifest_path,
            manifest_path.with_suffix(".tsr"),
            chain_dir,
            trust=led.tsa_trust,
        )
    except (WitnessError, OSError) as e:
        freeze_err = str(e)

    t_end: dt.datetime | None = None
    end_err = ""
    try:
        t_end = verify_with_archive(meas_path, meas_tsr, chain_dir, trust=led.tsa_trust)
    except (WitnessError, OSError) as e:
        end_err = str(e)

    prov = _provider_record(led, net, run_id, measurements, chain_dir)
    earlier_points = (
        earlier_calibration_points(led, chip, freeze_id, t_freeze, chain_dir)
        if t_freeze is not None
        else set()
    )
    seen_before = (
        measured_before(led, chip, t_freeze, chain_dir)
        if t_freeze is not None
        else set()
    )
    name_problem = (
        freeze_id_time_problem(freeze_id, t_freeze) if t_freeze is not None else None
    )
    calib_problems = _calibration_problems(led, manifest, t_freeze, chain_dir)
    if t_freeze is not None:
        calib_problems += calibrated_from_problems(
            manifest.calibrated_from, earlier_points
        )

    abstention_problems = unlisted_rows(led, freeze_id, manifest)

    manifest_commit: str | None = None
    ancestry_ok: bool | None = None
    if check_ancestry:
        manifest_commit = led.commit_for_path(manifest_rel)
        ancestry_ok = bool(
            manifest_commit
            and led.git("rev-parse", "--verify", "--quiet", remote_ref, check=False)
            and led.is_ancestor(manifest_commit, remote_ref)
        )
    return RunFacts(
        freeze_id=freeze_id,
        run_id=run_id,
        chip=chip,
        chip_tier=chip_tier,
        manifest=manifest,
        manifest_sha=manifest_sha,
        measurements=measurements,
        by_workload=by_workload,
        line_count=line_count,
        preds=preds,
        file_problems=file_problems,
        t_freeze=t_freeze,
        freeze_err=freeze_err,
        t_end=t_end,
        end_err=end_err,
        prov=prov,
        earlier_points=earlier_points,
        seen_before=seen_before,
        name_problem=name_problem,
        calib_problems=calib_problems,
        abstention_problems=abstention_problems,
        manifest_commit=manifest_commit,
        ancestry_ok=ancestry_ok,
        remote_ref=remote_ref,
    )


@dataclass
class Evaluation:
    """The six checks for one prediction, and the facts the Settlement is built from."""

    checks: list[CheckResult]
    witness: str
    t_start: dt.datetime | None
    held_out: bool  # computed_held_out (before the transfer-mode rule below)
    target_seen: bool


def evaluate(p: Prediction, m: _Meas, f: RunFacts) -> Evaluation:
    """Run the six checks for prediction `p` against its measurement line `m`.

    Pure: no network, no write. `settle_run` calls it with facts that may include a freshly
    fetched provider record; `check_ledger` calls it with stored files only.
    """
    prov, t_freeze, t_end = f.prov, f.t_freeze, f.t_end
    manifest = f.manifest
    run_id, freeze_id = f.run_id, f.freeze_id

    # witness for the measurement start
    t_start: dt.datetime | None = None
    start_err = ""
    witness = "self"
    if m.provider in RENTED and prov.text is not None:
        if not prov.bound:
            start_err = prov.err
        else:
            try:
                t_start = parse_provider_start(m.provider, m.job_id, prov.text)
                witness = "provider"
            except ProviderTimeUnavailable as e:
                start_err = str(e)
    elif m.provider in RENTED:
        start_err = prov.err

    checks: list[CheckResult] = []

    # 1
    c1 = list(f.file_problems) + f.abstention_problems
    if p.pred_id != p.compute_id():
        c1.append("pred_id does not match the canonical body (edited prediction)")
    if p.pred_id not in manifest.pred_ids:
        c1.append("pred_id is not listed in the manifest")
    checks.append(
        CheckResult(name="prediction_hashes", ok=not c1, detail="; ".join(c1) or "ok")
    )

    # 2
    checks.append(
        CheckResult(
            name="manifest_tsa",
            ok=t_freeze is not None and f.name_problem is None,
            detail=(
                (f.name_problem or f"t_freeze_tsa={_utc(t_freeze)}")
                if t_freeze
                else f.freeze_err
            ),
        )
    )

    # 3 (the core check)
    if m.provider in RENTED and m.chip == "rtx4090":
        ok3, d3 = False, f"rented provider {m.provider} cannot measure the rtx4090"
    elif m.provider == "pc4090" and m.chip != "rtx4090":
        ok3, d3 = False, f"pc4090 measures only the rtx4090, not {m.chip}"
    elif m.provider in RENTED:
        if m.claimed_witness == "provider" and witness != "provider":
            ok3, d3 = (
                False,
                f"measurement claims a provider witness but none is usable: {start_err or 'no raw provider answer stored'}",
            )
        elif witness == "provider":
            if m.claimed_witness != "provider":
                ok3, d3 = (
                    False,
                    "provider answer exists but the measurement declares order_witness=self",
                )
            elif t_freeze is None or t_start is None:
                ok3, d3 = False, "t_freeze_tsa unknown"
            else:
                gap = (t_start - t_freeze).total_seconds()
                ok3 = gap > ORDER_SKEW_S
                d3 = f"t_start_provider - t_freeze_tsa = {gap:.0f} s, need > {ORDER_SKEW_S} s"
                # Review P1-1 (b): the cited app must carry this manifest's hash in its
                # name, so an unrelated or older job id cannot stand in for the run.
                want = app_name_for_manifest(f.manifest_sha)
                have = parse_provider_app_name(m.provider, m.job_id, prov.text or "")
                if have is None or want not in have:
                    ok3 = False
                    d3 += f"; provider app name {have!r} does not carry {want!r} (not bound to this manifest)"
                if prov.t_stamp is not None and prov.t_stamp < t_start:
                    ok3 = False
                    d3 += "; the provider record is stamped before its own start time (forged)"
        else:
            ok3 = m.claimed_witness == "self"
            d3 = "order_witness=self (no provider record); not eligible for go-bar item 1"
    else:
        ok3 = m.claimed_witness == "self" and m.provider == "pc4090"
        d3 = "order_witness=self (own machine); T0 calibration data only"
    checks.append(CheckResult(name="order", ok=ok3, detail=d3))

    # 4
    if t_end is None:
        ok4, d4 = False, f.end_err
    else:
        probs = []
        if t_start is not None and not t_start <= t_end:
            probs.append("t_start_provider is after t_end_tsa")
        if t_freeze is not None and not t_freeze <= t_end:
            probs.append("t_freeze_tsa is after t_end_tsa")
        ok4, d4 = not probs, "; ".join(probs) or f"t_end_tsa={_utc(t_end)}"
    checks.append(CheckResult(name="measurement_tsa", ok=ok4, detail=d4))

    # 5
    c5 = []
    if not m.valid:
        c5.append("measurement fails the schema: " + "; ".join(m.problems[:4]))
    if m.chip != p.chip:
        c5.append(f"chip differs ({m.chip} vs {p.chip})")
    if m.freeze_id != freeze_id:
        c5.append(f"measurement belongs to freeze {m.freeze_id}")
    if m.run_id != run_id:
        c5.append(
            f"measurement line has run_id {m.run_id!r} but the run file is {run_id!r}"
        )
    if f.line_count[p.workload_id] > 1:
        c5.append(
            f"workload appears {f.line_count[p.workload_id]} times in the run file "
            "(a repeated line is refused; no line is used)"
        )
    if m.anomaly:
        c5.append(f"measurement is flagged anomaly: {m.anomaly}")
    if p.workload_id in manifest.calibration_points:
        c5.append("workload is a calibration point of this manifest")
    held_out = computed_held_out(p.workload_id, manifest, f.earlier_points)
    if p.held_out and not held_out:
        c5.append(
            "predictor claims held_out=true but the workload calibrated this or an earlier freeze"
        )
    target_seen = p.workload_id in f.seen_before
    if target_seen and p.transfer_mode == "calibrated" and p.held_out:
        c5.append(
            "predictor claims held_out=true but the workload was measured before the freeze"
        )
    if p.transfer_mode == "calibrated":
        if not manifest.calibrated_from:
            c5.append("calibrated prediction but the manifest has no calibrated_from")
        c5.extend(f.calib_problems)
    if t_freeze is not None and _utc_parse(p.inputs.history_cutoff_utc) > t_freeze:
        c5.append(
            f"history_cutoff_utc {p.inputs.history_cutoff_utc} is after t_freeze_tsa"
        )
    checks.append(
        CheckResult(name="workload_env", ok=not c5, detail="; ".join(c5) or "ok")
    )

    # 6 (skipped by a read-only re-check, which has no `origin/ledger` to compare with)
    if f.ancestry_ok is not None:
        checks.append(
            CheckResult(
                name="bookkeeping_ancestry",
                ok=f.ancestry_ok,
                detail=f"manifest commit {(f.manifest_commit or 'none')[:8]} "
                + ("is" if f.ancestry_ok else "is NOT")
                + f" an ancestor of {f.remote_ref} (bookkeeping, not evidence of time)",
            )
        )
    return Evaluation(checks, witness, t_start, held_out, target_seen)


def settle_run(
    led: Ledger,
    freeze_id: str,
    run_id: str,
    *,
    remote_ref: str = "origin/ledger",
    tier: str | None = None,
    publish: bool = True,
    net: NetIO | None = None,
) -> list[Settlement]:
    """Settle every prediction of `freeze_id` that has a measurement in `run_id`."""
    led.assert_on_ledger()
    # Issue #17 / review S3-S5 P2-1: refuse before ANY local write (the provider record below is
    # written to the worktree too) when the settled file is not an intact copy of the remote.
    led.check_append("settled.jsonl")
    f = gather_facts(led, freeze_id, run_id, net=net, remote_ref=remote_ref, tier=tier)

    settled_path = led.path("ledger", "settled.jsonl")
    already = (
        {
            (r["pred_id"], r["measurement"]["run_id"])
            for r in (json.loads(x) for x in settled_path.read_text().splitlines() if x)
        }
        if settled_path.exists()
        else set()
    )

    out: list[Settlement] = []
    for p in sorted(f.preds, key=lambda x: x.workload_id):
        m = f.by_workload.get(p.workload_id)
        if m is None or (p.pred_id, run_id) in already:
            continue
        ev = evaluate(p, m, f)
        checks, witness = ev.checks, ev.witness
        ok3 = next(c.ok for c in checks if c.name == "order")

        signed = (p.point - m.value) / m.value * 100.0
        observed = observed_instr_match(m.kernel_classes, p.inputs.expected_instr_class)
        s = Settlement(
            pred_id=p.pred_id,
            freeze_id=freeze_id,
            measurement=MeasurementRef(
                run_id=run_id, chip=m.chip, workload_id=m.workload_id
            ),
            checks=checks,
            ok=all(c.ok for c in checks),
            signed_pct_error=signed,
            abs_pct_error=abs(signed),
            in_interval=p.low <= m.value <= p.high,
            # a workload measured on this chip before the freeze is never held out, for any
            # transfer_mode (review N2); a zero_shot record stays valid but is labeled
            held_out=p.held_out and ev.held_out and not ev.target_seen,
            # the own machine is never better than T0, whatever the freeze's chip says
            tier="T0" if m.provider == "pc4090" else f.chip_tier,  # type: ignore[arg-type]
            t_freeze_tsa=_utc(f.t_freeze),
            t_start_provider=_utc(ev.t_start),
            t_end_tsa=_utc(f.t_end),
            order_witness=witness,  # type: ignore[arg-type]
            instr_match_observed=observed,
            slice=p.slice,
            # fail closed: for a rough prior only an observed "same" keeps the precondition
            precondition_violated=p.predictor.tier == "rough_prior"
            and observed != "same",
            provider_raw_sha256=f.prov.sha256 if witness == "provider" else None,
            # true only when the order check passed on a provider witness (gap > 60 s)
            order_proven=bool(ok3 and witness == "provider"),
            prev_sha256="0" * 64,
            sha256="0" * 64,
        )
        body = {k: v for k, v in s.dump().items() if k not in ("prev_sha256", "sha256")}
        row = led.append("settled.jsonl", body)
        out.append(
            s.model_copy(
                update={"prev_sha256": row["prev_sha256"], "sha256": row["sha256"]}
            )
        )

    if publish and out:
        led.commit_and_push(f"settle: {freeze_id} run {run_id} {len(out)} records")
    return out


def unsettled(led: Ledger, freeze_id: str) -> list[str]:
    """pred_ids of a manifest with no settlement yet (R13: never drop a freeze silently)."""
    manifest = Manifest.model_validate_json(
        led.path("ledger", "manifests", f"{freeze_id}.json").read_text(encoding="utf-8")
    )
    path = led.path("ledger", "settled.jsonl")
    done = (
        {json.loads(x)["pred_id"] for x in path.read_text().splitlines() if x}
        if path.exists()
        else set()
    )
    return [i for i in manifest.pred_ids if i not in done]
