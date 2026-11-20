"""The loop commands: predict, freeze, store a measurement, settle, report, card update (v2 S13).

Glue only. Every rule (order of stamps, held-out, settlement checks) lives in `freeze.py`,
`settle.py` and `witness.py`; this module calls them in the v3 section 5.1 order and writes
nothing to `main` except through `card_update`, which edits one card file and leaves the
commit to the caller.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import yaml

from chipcast.cards import card_ref, load_card
from chipcast.freeze import FreezeResult, freeze
from chipcast.ledger import Ledger, LedgerError
from chipcast.predictors.base import Abstention, Predictor
from chipcast.predictors.eff_transfer import EffTransfer
from chipcast.predictors.records import build_records, write_abstentions
from chipcast.predictors.spec_roofline import SpecRoofline
from chipcast.predictors.wave_scaling import WaveScaling
from chipcast.schema import Card, Prediction
from chipcast.witness import (
    TSA_CHAIN_DIR,
    NetIO,
    WitnessError,
    archive_chain,
    ots_stamp,
    tsa_stamp,
    tsa_verify,
)
from chipcast.workloads import analytic, load_suite

PREDICTORS: dict[str, type] = {
    "spec_roofline": SpecRoofline,
    "eff_transfer": EffTransfer,
    "wave_scaling": WaveScaling,
}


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


def predict(
    repo: Path,
    chip: str,
    suite: str = "v0",
    predictors: tuple[str, ...] = ("spec_roofline",),
    *,
    version: str,
    now: dt.datetime | None = None,
) -> tuple[list[Prediction], list[Abstention]]:
    """zero_shot predictions for `chip` on every workload of `suite`, from the card only.

    Source and target card are the same file here (spec_roofline reads the target card only).
    `eff_transfer` and `wave_scaling` need a source measurement on another chip, so they are
    refused here: a first-loop freeze with an empty history would only abstain.
    """
    card_path = repo / "cards" / f"{chip}.yaml"
    card = load_card(card_path)
    workloads = load_suite(repo / "suites" / f"{suite}.yaml")
    stamp = (now or dt.datetime.now(dt.UTC)).astimezone(dt.UTC)
    stamp_s = stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
    ref = card_ref(card_path)
    preds: list[Prediction] = []
    abst: list[Abstention] = []
    for name in predictors:
        if name != "spec_roofline":
            raise LoopError(
                f"{name} needs a source measurement on another chip; only spec_roofline "
                "can predict the first 4090 loop"
            )
        predictor: Predictor = PREDICTORS[name]()  # type: ignore[assignment]
        p, a = build_records(
            predictor,
            workloads,
            card,
            card,
            {},
            version=version,
            created_utc=stamp_s,
            history_cutoff_utc=stamp_s,
            src_ref=ref,
            dst_ref=ref,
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
) -> tuple[FreezeResult, int, int]:
    """Predict, freeze (TSA + OTS, push to `ledger`), then push the stamped abstentions.

    Returns (freeze result, predictions, abstentions).
    """
    version = code_version(repo)
    preds, abst = predict(repo, chip, suite, predictors, version=version)
    res = freeze(led, net, preds, suite, chip, [], abstentions=abst)
    n_abst = write_abstentions(led, abst, res.freeze_id)
    if n_abst:
        led.commit_and_push(
            f"abstentions: {res.freeze_id} {n_abst} listed in the manifest"
        )
    return res, len(preds), n_abst


def store_run(
    led: Ledger,
    net: NetIO,
    chip: str,
    run_id: str,
    measurements: Path,
) -> tuple[dt.datetime, bool]:
    """Stamp the exact bytes of `measurements` (RFC 3161, then OTS), store both on `ledger`.

    Returns (TSA genTime, ots_ok). The TSA failure is fatal (no stamp, no stored run);
    the OTS failure is logged by the caller, not fatal.
    """
    led.assert_on_ledger()
    if not measurements.read_bytes().strip():
        raise LoopError(f"{measurements} is empty; nothing to store")
    # copy into a neutral name so `ots` and the TSA write next to a file we own
    work = measurements.with_name(f"{run_id}.jsonl")
    if work != measurements:
        work.write_bytes(measurements.read_bytes())
    try:
        tsr = tsa_stamp(net, work)
        chain_dir = led.path(*TSA_CHAIN_DIR.split("/"))
        _chain_file, _new, chain = archive_chain(net, chain_dir, trust=led.tsa_trust)
        t_end = tsa_verify(work, tsr, chain, trust=led.tsa_trust)
    except WitnessError as e:
        raise LoopError(f"no stamp, no stored run: {e}") from e
    rels = led.store_measurement(chip, run_id, work.read_bytes(), tsr.read_bytes())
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
