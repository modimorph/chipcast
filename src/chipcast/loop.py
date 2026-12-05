"""The loop commands: predict, freeze, store a measurement, settle, report, card update (v2 S13).

Glue only. Every rule (order of stamps, held-out, settlement checks) lives in `freeze.py`,
`settle.py` and `witness.py`; this module calls them in the v3 section 5.1 order and writes
nothing to `main` except through `card_update`, which edits one card file and leaves the
commit to the caller.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from chipcast.cards import card_ref, load_card
from chipcast.freeze import FreezeResult, _previous_manifest_sha, freeze
from chipcast.freeze_order import FreezeOrderError, check_measurement_file
from chipcast.hosts import host_for_chip
from chipcast.ledger import BRANCH, Ledger, LedgerError, head_bytes
from chipcast.predictors.base import Abstention, Observation, Predictor
from chipcast.predictors.decode_budget import DecodeBudget
from chipcast.predictors.eff_transfer import EffTransfer
from chipcast.predictors.host_link import HostLink
from chipcast.predictors.llmfit_estimate import LlmfitEstimate
from chipcast.predictors.oref_frozen import OrefLlmfit, OrefOffload
from chipcast.predictors.records import build_records, write_abstentions
from chipcast.predictors.roofline_floor import RooflineFloor
from chipcast.predictors.spec_roofline import SpecRoofline
from chipcast.predictors.wave_scaling import WaveScaling
from chipcast.prereg import BarError, bar_file, bar_path, suite_families
from chipcast.schema import Card, Kernel, Prediction, sha256_hex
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
from chipcast.workloads import analytic, load_suite

PREDICTORS: dict[str, type] = {
    "spec_roofline": SpecRoofline,
    "eff_transfer": EffTransfer,
    "wave_scaling": WaveScaling,
    "roofline_floor": RooflineFloor,
}
LLM_PREDICTORS: dict[str, type] = {"decode_budget": DecodeBudget}
WRAPPED_PREDICTORS: dict[str, type] = {"llmfit_estimate": LlmfitEstimate}
HOST_PREDICTORS: dict[str, type] = {"host_link": HostLink}
OREF_PREDICTORS: dict[str, type] = {
    "oref_offload": OrefOffload,
    "oref_llmfit": OrefLlmfit,
}
CARD_ONLY = frozenset(
    {
        "spec_roofline",
        "roofline_floor",
        "decode_budget",
        "llmfit_estimate",
        "host_link",
        *OREF_PREDICTORS,
    }
)  # read the target card, no source run


class LoopError(Exception):
    pass


def _git(repo: Path, *args: str) -> str:
    # `ledger.py` is the only module that may run git (a gate test checks this).
    try:
        return Ledger(repo)._git(list(args), repo)
    except LedgerError as e:
        raise LoopError(str(e)) from e


def code_version(repo: Path) -> str:
    """The code version a prediction is made with: 12 hex of `main`'s HEAD, which must be
    clean and on origin (a prediction must be reproducible from a pushed commit)."""
    if _git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise LoopError("the working tree is not clean; commit before you freeze")
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "fetch", "-q", "origin", "main")
    if "origin/main" not in _git(repo, "branch", "-r", "--contains", head).split():
        raise LoopError(
            f"HEAD {head[:12]} is not on origin/main; push before you freeze"
        )
    return head[:12]


SOURCE_CHIP = "rtx4090"  # the chip whose measurements `wave_scaling` and `eff_transfer` start from


@dataclass(frozen=True)
class SourceRun:
    """A settled measurement run on the source chip, read from the ledger and re-verified."""

    run_id: str
    sha256: (
        str  # of the stored `.jsonl` bytes (the TSA token covers exactly these bytes)
    )
    chip: str
    obs: dict[str, Observation]

    def tag(self) -> str:
        return f"run={self.run_id} sha256={self.sha256}"


def newest_settled_run(led: Ledger, chip: str) -> str:
    """The run id of the newest settled run on `chip`: the largest verified end stamp
    (`t_end_tsa`) among the `ok` settlements; ties go to ledger order."""
    path = led.path("ledger", "settled.jsonl")
    best: tuple[str, str] | None = None
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        row = json.loads(line)
        m = row.get("measurement") or {}
        if not row.get("ok") or m.get("chip") != chip:
            continue
        key = (str(row.get("t_end_tsa")), str(m["run_id"]))
        if best is None or key[0] >= best[0]:
            best = key
    if best is None:
        raise LoopError(
            f"no settled run on {chip} in the ledger; the 4090 loop must settle first "
            "(or name one with --source-run)"
        )
    return best[1]


def load_source_run(led: Ledger, chip: str, run_id: str | None = None) -> SourceRun:
    """Read the measurement lines of a stored run on `chip` as predictor history.

    `run_id` None: the newest settled run. The stored file must verify against its own TSA token
    (the pinned root), so the history is the stamped bytes and nothing else. Lines with an
    anomaly, a non-finite or non-positive time are left out.
    """
    run_id = run_id or newest_settled_run(led, chip)
    path = led.path("ledger", "measurements", chip, f"{run_id}.jsonl")
    if not path.exists():
        raise LoopError(f"no stored run {run_id} on {chip} in the ledger")
    try:
        verify_with_archive(
            path,
            path.with_suffix(".tsr"),
            led.path(*TSA_CHAIN_DIR.split("/")),
            trust=led.tsa_trust,
        )
    except (WitnessError, OSError) as e:
        raise LoopError(
            f"source run {run_id}: its TSA token does not verify: {e}"
        ) from e
    data = path.read_bytes()
    obs: dict[str, Observation] = {}
    for line in data.decode("utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        v = d.get("value")
        if d.get("anomaly") or not isinstance(v, int | float) or isinstance(v, bool):
            continue
        if not math.isfinite(v) or v <= 0 or d.get("chip") != chip:
            continue
        obs[d["workload_id"]] = Observation(
            workload_id=d["workload_id"],
            chip=chip,
            value_ms=float(v),
            kernels=tuple(Kernel.model_validate(k) for k in d.get("kernels", [])),
        )
    if not obs:
        raise LoopError(f"source run {run_id} has no usable measurement line")
    return SourceRun(run_id, sha256_hex(data), chip, obs)


def predict(
    repo: Path,
    chip: str,
    suite: str = "v0",
    predictors: tuple[str, ...] = ("spec_roofline",),
    *,
    version: str,
    now: dt.datetime | None = None,
    source_run: str | None = None,
    led: Ledger | None = None,
) -> tuple[list[Prediction], list[Abstention]]:
    """zero_shot predictions for `chip` on every workload of `suite`.

    `spec_roofline` reads the target card only (source and target card are the same file).
    `wave_scaling` and `eff_transfer` start from the measurements of a settled run on the 4090
    (`source_run`, default the newest settled one, read from the ledger and re-verified). Their
    records name that run and the sha256 of its stored file in `inputs.src_card`. They are
    refused for the 4090 itself: there is no other chip to start from.
    """
    card_path = repo / "cards" / f"{chip}.yaml"
    card = load_card(card_path)
    workloads = load_suite(repo / "suites" / f"{suite}.yaml")
    stamp = (now or dt.datetime.now(dt.UTC)).astimezone(dt.UTC)
    stamp_s = stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
    ref = card_ref(card_path)
    known = {
        **PREDICTORS,
        **LLM_PREDICTORS,
        **WRAPPED_PREDICTORS,
        **HOST_PREDICTORS,
        **OREF_PREDICTORS,
    }
    unknown = [n for n in predictors if n not in known]
    if unknown:
        raise LoopError(f"unknown predictor {unknown[0]!r}; known: {sorted(known)}")
    needs_source = [n for n in predictors if n not in CARD_ONLY]
    src: SourceRun | None = None
    src_card_path = repo / "cards" / f"{SOURCE_CHIP}.yaml"
    if needs_source:
        if chip == SOURCE_CHIP:
            raise LoopError(
                f"{needs_source[0]} needs a source measurement on another chip; the card-only "
                "predictors (spec_roofline, roofline_floor) need none"
            )
        src = load_source_run(led or Ledger.open(repo), SOURCE_CHIP, source_run)
    preds: list[Prediction] = []
    abst: list[Abstention] = []
    for name in predictors:
        hosted = name in HOST_PREDICTORS
        try:
            found = host_for_chip(repo, chip) if hosted else None
        except (OSError, ValueError, yaml.YAMLError) as e:
            raise LoopError(f"host profile: {e}") from None
        dst_ref = f"{ref} {found[1]}" if found else ref
        args = (found[0] if found else None,) if hosted else ()
        predictor: Predictor = known[name](*args)  # type: ignore[assignment]
        if name in CARD_ONLY or src is None:
            src_card, src_ref, history = card, ref, {}
        else:
            src_card = load_card(src_card_path)
            src_ref = f"{card_ref(src_card_path)} {src.tag()}"
            history = src.obs
        p, a = build_records(
            predictor,
            workloads,
            src_card,
            card,
            history,
            version=version,
            created_utc=stamp_s,
            history_cutoff_utc=stamp_s,
            src_ref=src_ref,
            dst_ref=dst_ref,
        )
        preds += p
        abst += a
    return preds, abst


def freeze_chip(
    led: Ledger,
    net: NetIO,
    repo: Path,
    chip: str,
    suite: str = "v0",
    predictors: tuple[str, ...] = ("spec_roofline",),
    source_run: str | None = None,
    bar: Any = None,
) -> tuple[FreezeResult, int, int]:
    """Predict, freeze (TSA + OTS, push to `ledger`), then push the stamped abstentions.

    `bar` (#63) is committed before the stamp and taken back if the freeze makes none.
    Returns (freeze result, predictions, abstentions).
    """
    version = code_version(repo)
    preds, abst = predict(
        repo, chip, suite, predictors, version=version, source_run=source_run, led=led
    )
    try:  # the bar is committed before the stamp, in this freeze's slot (issue #63)
        fams = None if bar is None else suite_families(repo, suite)
        data = None if bar is None else bar_file(preds, bar, suite, fams)
    except BarError as e:
        raise LoopError(str(e)) from None
    slot = led.root / (rel := bar_path(_previous_manifest_sha(led), chip))
    held = slot.read_bytes() if slot.exists() else None
    tip = led.git("log", "-1", "--format=%h %s")
    if (  # a freeze killed between its bar commit and its stamp (SIGKILL skips the undo)
        tip.split(" ", 1)[1].startswith("bar: ")
        and not led.is_ancestor("HEAD", f"{led.remote}/{BRANCH}")
        and not (f"bar: {slot.name} " in tip and held == data)
    ):
        undo = f"git -C {shlex.quote(str(led.root))} reset --keep HEAD~1"
        raise LoopError(
            f"ledger tip {tip.split()[0]} (not pushed): a freeze stopped before its stamp; undo: {undo}"
        )
    if held is not None and held != data:
        raise LoopError(f"{slot.name}: another bar holds this freeze's slot")
    sha = None
    try:
        if data is not None:
            slot.parent.mkdir(parents=True, exist_ok=True)
            slot.write_bytes(data)
            sha = led.commit(f"bar: {slot.name} for {suite} {chip}")
            if head_bytes(led.root, rel) != data:
                raise LoopError(f"{rel} was not committed (ignored by git?)")
        res = freeze(led, net, preds, suite, chip, [], abstentions=abst)
    except BaseException:
        if data is not None:
            _take_back(led, sha, slot, held is not None)
        raise
    n_abst = write_abstentions(led, abst, res.freeze_id)
    if n_abst:
        led.commit_and_push(
            f"abstentions: {res.freeze_id} {n_abst} listed in the manifest"
        )
    return res, len(preds), n_abst


def _take_back(led: Ledger, sha: str | None, slot: Path, existed: bool) -> None:
    """Undo the bar step of a freeze that made no commit, locally: never a pushed commit."""
    published = sha is not None and led.is_ancestor(sha, f"{led.remote}/{BRANCH}")
    if published or (sha is not None and led.head() != sha):
        return  # the freeze committed (its push failed), or the bar is published: keep it
    led.assert_on_ledger()
    if sha is not None:
        led.git("reset", "-q", f"{sha}~1")
    led.reset_worktree([] if existed else [slot])  # unstage, drop a file it wrote


def store_run(
    led: Ledger,
    net: NetIO,
    chip: str,
    run_id: str,
    measurements: Path,
    *,
    container_tsr: bytes | None = None,
    provider_raw: bytes | None = None,
) -> tuple[dt.datetime, bool]:
    """Stamp the exact bytes of `measurements` (RFC 3161, then OTS), store both on `ledger`.

    Returns (TSA genTime, ots_ok). The TSA failure is fatal (no stamp, no stored run);
    the OTS failure is logged by the caller, not fatal.

    The Modal path (issue #2) uses the same code with two extra inputs:
    - `container_tsr`: the token the function stamped inside the provider's machine. It must
      verify against the pinned root for the same bytes and must not be later than the host
      stamp, or nothing is stored. It is kept as `<run_id>.container.tsr` next to the host
      token, which stays the run's `.tsr`.
    - `provider_raw`: the raw `modal app list --json` answer read while the app was listed. It is
      stamped on the host and stored with its token under `ledger/witness/provider/`.
    Every check runs before the first byte is written to the ledger worktree.
    """
    led.assert_on_ledger()
    if not measurements.read_bytes().strip():
        raise LoopError(f"{measurements} is empty; nothing to store")
    try:  # a held-out id with no earlier frozen prediction is never stored (issue #48)
        check_measurement_file(led, chip, measurements)
    except FreezeOrderError as e:
        raise LoopError(str(e)) from e
    # copy into a neutral name so `ots` and the TSA write next to a file we own
    work = measurements.with_name(f"{run_id}.jsonl")
    if work != measurements:
        work.write_bytes(measurements.read_bytes())
    raw_tsr_bytes: bytes | None = None
    try:
        tsr = tsa_stamp(net, work)
        chain_dir = led.path(*TSA_CHAIN_DIR.split("/"))
        _chain_file, _new, chain = archive_chain(net, chain_dir, trust=led.tsa_trust)
        t_end = tsa_verify(work, tsr, chain, trust=led.tsa_trust)
        if container_tsr is not None:
            ctsr = work.with_name(f"{run_id}.container.tsr")
            ctsr.write_bytes(container_tsr)
            try:
                t_container = tsa_verify(work, ctsr, chain, trust=led.tsa_trust)
            except WitnessError as e:
                raise LoopError(
                    f"the in-container token does not verify for the returned bytes "
                    f"(nothing stored): {e}"
                ) from e
            if t_container > t_end:
                raise LoopError(
                    "the in-container token is later than the host token for the same bytes "
                    f"({t_container:%Y-%m-%dT%H:%M:%SZ} > {t_end:%Y-%m-%dT%H:%M:%SZ}); "
                    "nothing stored"
                )
        if provider_raw is not None:
            raw_file = work.with_name(f"{run_id}.provider.json")
            raw_file.write_bytes(provider_raw)
            raw_tsr = tsa_stamp(net, raw_file)
            tsa_verify(raw_file, raw_tsr, chain, trust=led.tsa_trust)
            raw_tsr_bytes = raw_tsr.read_bytes()
    except WitnessError as e:
        raise LoopError(f"no stamp, no stored run: {e}") from e
    rels = led.store_measurement(
        chip,
        run_id,
        work.read_bytes(),
        tsr.read_bytes(),
        provider_raw,
        raw_tsr_bytes,
    )
    if container_tsr is not None:
        extra = led.path("ledger", "measurements", chip, f"{run_id}.container.tsr")
        if extra.exists():
            raise LoopError(f"{extra.name} already exists; the ledger is append-only")
        extra.write_bytes(container_tsr)
        rels.append(f"ledger/measurements/{chip}/{run_id}.container.tsr")
    ots_ok = True
    try:
        ots = ots_stamp(net, work, work.with_suffix(".ots"))
        target = led.path("ledger", "measurements", chip, f"{run_id}.ots")
        target.write_bytes(ots.read_bytes())
        rels.append(f"ledger/measurements/{chip}/{run_id}.ots")
    except WitnessError:
        ots_ok = False
    led.commit_and_push(f"measurement: {chip} run {run_id} ({len(rels)} files)")
    return t_end, ots_ok


def ots_stamp_manifest(
    led: Ledger, net: NetIO, freeze_id: str, attempts: int = 3
) -> str | None:
    """Add the OpenTimestamps proof of a stored manifest that has none (issue #2).

    `freeze` logs an OTS failure and goes on (v3 section 4.5, step 3): the public calendars
    sometimes answer too few. This adds the missing `ledger/manifests/<freeze_id>.ots` as a new
    file (append-only: an existing proof is never touched, `ots-upgrade` is the only command that
    replaces one) and pushes. Returns the ledger commit, or None when the proof already exists.
    """
    led.assert_on_ledger()
    manifest = led.path("ledger", "manifests", f"{freeze_id}.json")
    if not manifest.exists():
        raise LoopError(f"manifest {freeze_id} not found")
    target = manifest.with_suffix(".ots")
    if target.exists():
        return None
    last: WitnessError | None = None
    for _ in range(max(1, attempts)):
        try:
            ots_stamp(net, manifest, target)
            break
        except WitnessError as e:
            last = e
    else:
        raise LoopError(f"ots stamp failed {attempts} times: {last}")
    return led.commit_and_push(f"ots-stamp: {freeze_id} proof added")


# ---------------------------------------------------------------- card update


def _achieved(rows: list[dict[str, Any]]) -> dict[str, tuple[float, str]]:
    """Best achieved number per card field from measurement rows: (value, workload id)."""
    suite = {w.workload_id: w for w in load_suite_cache()}
    best: dict[str, tuple[float, str]] = {}
    for r in rows:
        if r.get("anomaly"):
            continue
        w = suite.get(r["workload_id"])
        if w is None:
            continue
        a = analytic(w)
        t = float(r["value"]) * 1e-3
        field, v = None, 0.0
        if w.kind == "copy":
            field, v = "mem_bandwidth_gb_s", a.bytes / t / 1e9
        elif w.kind == "gemm" and w.params.get("family", "").endswith(".square"):
            field, v = f"peak_tflops.{w.dtype}", a.flops / t / 1e12
        if field and v > best.get(field, (0.0, ""))[0]:
            best[field] = (v, w.workload_id)
    return best


def load_suite_cache():
    from chipcast.workloads import v0_workloads

    return v0_workloads()


def card_update(
    card_path: Path,
    measurements: Path,
    *,
    run_id: str,
    source: str,
    notes: dict[str, str] | None = None,
    today: dt.date | None = None,
) -> list[str]:
    """Store the best achieved bandwidth and dense bf16/fp8 peaks in each field's `measured`
    sub-key. The spec value, its provenance, source and date are never touched (S13 decision),
    and predictors keep reading `value`. A field with no measurement (a skipped fp8, say) gets
    no sub-key. A second run replaces an older `measured` entry; the same run changes nothing.

    `source` names the stored run (`ledger/measurements/<chip>/<run>.jsonl@<sha12>`); `notes`
    maps a field name to an extra sentence. Returns one line per changed field. The caller
    commits.
    """
    today = today or dt.datetime.now(dt.UTC).date()
    rows = [
        json.loads(x)
        for x in measurements.read_text(encoding="utf-8").splitlines()
        if x
    ]
    best = _achieved(rows)
    text = card_path.read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    changed: list[str] = []
    new_blocks: dict[str, dict[str, Any]] = {}
    for fld, (value, wid) in sorted(best.items()):
        node = raw
        parts = fld.split(".")
        for p in parts[:-1]:
            node = node[p]
        field = node[parts[-1]]
        if (field.get("measured") or {}).get("run_id") == run_id:
            continue
        spec = field["value"]
        note = (
            f"Best achieved over the square GEMMs ({wid})"
            if fld != "mem_bandwidth_gb_s"
            else f"Best achieved over the copy workloads ({wid}), bytes moved = read + write"
        )
        if isinstance(spec, int | float) and spec > 0:
            note += f"; {value / spec * 100:.1f}% of the spec value"
        note += "."
        if notes and fld in notes:
            note += " " + notes[fld]
        new_blocks[fld] = {
            "value": round(value, 1),
            "provenance": "measured",
            "run_id": run_id,
            "workload_id": wid,
            "source": source,
            "date": today.isoformat(),
            "note": note,
        }
        changed.append(f"{fld}: spec {spec}, measured {round(value, 1)} ({wid})")
    if not changed:
        return []
    new = _edit_card_text(text, new_blocks)
    Card.model_validate(yaml.safe_load(new))  # never write a card the schema refuses
    card_path.write_text(new, encoding="utf-8")
    return changed


MEASURED_HEADER = (
    "# Spec numbers stay in `value`. Numbers measured on the chip sit in each field's `measured` "
    "sub-key (`chipcast card update`)."
)


def _measured_lines(path_parts: list[str], block: dict[str, Any]) -> list[str]:
    """The `measured:` sub-block, wrapped exactly as a whole-file dump at width 120 wraps it.

    The block is dumped under its real parents so the indentation (and so the wrap column) is the
    one it has in the card file.
    """
    nested: Any = {"measured": block}
    for p in reversed(path_parts):
        nested = {p: nested}
    dumped = yaml.safe_dump(nested, sort_keys=False, width=120).splitlines()
    return dumped[len(path_parts) :]


def _edit_card_text(text: str, blocks: dict[str, dict[str, Any]]) -> str:
    """Insert or replace only the `measured` sub-block of each field in `blocks`, in the text.

    Every other line of the card (spec notes, comments, wrapping) stays byte for byte, so a card
    update never makes a noisy diff (issue #33). The header comment line is added once.
    """
    lines = text.split("\n")
    root = yaml.compose(text)
    edits: list[
        tuple[int, int, list[str]]
    ] = []  # (first line, end line exclusive, new lines)
    for fld, block in blocks.items():
        parts = fld.split(".")
        node = root
        for p in parts:
            node = next(v for k, v in node.value if k.value == p)
        new = _measured_lines(parts, block)
        old = next(((k, v) for k, v in node.value if k.value == "measured"), None)
        if old is not None:
            first, end = old[0].start_mark.line, old[1].end_mark.line
            if isinstance(old[1], yaml.ScalarNode):  # `measured: null` is one line
                end = first + 1
        else:
            first = end = node.end_mark.line
        # a block collection's end mark is the start of the next token: step back over the
        # blank and comment-only lines that belong to whatever follows
        while end > first and (
            not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")
        ):
            end -= 1
        edits.append((first, end, new))
    for first, end, new in sorted(edits, reverse=True):
        lines[first:end] = new
    if MEASURED_HEADER not in lines:
        at = 0
        while at < len(lines) and lines[at].startswith("#"):
            at += 1
        lines.insert(at, MEASURED_HEADER)
    return "\n".join(lines)
