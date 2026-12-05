"""Pre-registered bar (issue #63, freeze side): one file per freeze, committed before the stamp.

`freeze --bar FILE` commits it to `ledger/bars/<prev_manifest_sha256>.<chip>.json` just before
the stamp, so the manifest's `git_parent` covers it. No verdict yet: a later release adds them.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, ValidationError

import chipcast.schema as S
from chipcast.settle import CHIP_TIER

BAR_DIR = "ledger/bars"
NO_BAR = "no bar file"
HEADER = "Bar files found in each freeze's slot. When a file was committed is not checked here."
LATER = "Verdict and verification arrive in a later release."
PREDICTOR_NAMES = tuple(sorted({n for n, _ in S.ALLOWED_PREDICTORS}))


class BarError(ValueError):
    pass


class PreregisteredBar(S._Strict):
    """One freeze's bar (#46 owns the numbers). The floors are `score.MIN_N` and `MIN_FAMILIES`:
    a bar may raise them, never lower them. Error metrics only, so the comparison is `at_most`."""

    metric: Literal["mdape_pct", "p90_abs_pct"]
    comparison: Literal["at_most"]
    threshold: float = Field(strict=True, gt=0, le=1000)
    predictor: Literal[PREDICTOR_NAMES]  # type: ignore[valid-type]
    suite: str
    tier: S.ChipTier
    klass: S.Klass = Field(alias="class")
    instr_match: S.InstrMatch
    slice: S.Slice
    kind: S.Kind | Literal["all"]
    transfer_mode: S.TransferMode
    min_n: int = Field(strict=True, ge=30, le=100_000)
    min_families: int = Field(strict=True, ge=5, le=10_000)


def bar_bytes(bar: PreregisteredBar) -> bytes:
    return S.canonical_bytes(bar.dump()) + b"\n"


def loads(text: str | bytes) -> Any:
    """JSON, with a duplicate key or deep nesting refused as one BarError line."""

    def pairs(kv: list[tuple[str, Any]]) -> dict[str, Any]:
        if len({k for k, _ in kv}) < len(kv):
            raise BarError("pre-registered bar refused: duplicate key")
        return dict(kv)

    try:
        return json.loads(text, object_pairs_hook=pairs)
    except RecursionError:
        raise BarError("pre-registered bar refused: nested too deep") from None


def load_bar(data: Any) -> PreregisteredBar:
    """Validate a bar; any bad field is one readable line, never a traceback."""
    try:
        return PreregisteredBar.model_validate(data)
    except ValidationError as e:
        errs = (
            "; ".join(
                f"{'.'.join(map(str, x['loc'])) or 'bar'}: {x['msg']}"
                for x in e.errors()
            )
            .encode("unicode_escape")
            .decode("ascii")
        )  # one line, whatever the keys hold
        raise BarError(f"pre-registered bar refused: {errs}") from None


def bar_file(
    preds: list[S.Prediction],
    data: Any,
    suite: str,
    families: Iterable[tuple[str, str]] | None = None,
) -> bytes:
    """The bytes of a bar that fits this freeze's predictions, or BarError."""
    bar = load_bar(data)
    if bar.suite != suite:
        raise BarError(f"the bar is for suite {bar.suite!r}, this freeze is {suite!r}")
    same = ("klass", "instr_match", "slice", "transfer_mode")
    cell = [
        p
        for p in preds
        if p.predictor.name == bar.predictor
        and CHIP_TIER.get(p.chip) == bar.tier
        and all(getattr(p, k) == getattr(bar, k) for k in same)
        and bar.kind in ("all", p.kind)
    ]
    if not cell:
        raise BarError(f"no prediction of {bar.predictor} falls in the bar's cell")
    if families is not None:
        fams = {f for kind, f in families if bar.kind in ("all", kind)}
        if len(fams) < bar.min_families:
            raise BarError(
                f"suite {suite} has {len(fams)} workload families of kind {bar.kind}, "
                f"min_families is {bar.min_families}: the bar can never be met"
            )
    return bar_bytes(bar)


def suite_families(repo: Path, suite: str) -> set[tuple[str, str]]:
    from chipcast.workloads import family, load_suite, v0_workloads

    if suite == "v0":
        ws = v0_workloads()
    else:
        try:
            ws = load_suite(repo / "suites" / f"{suite}.yaml")
        except (OSError, ValueError, KeyError):
            ws = []
    return {(w.kind, family(w)) for w in ws}


def bar_path(prev_manifest_sha256: str, chip: str) -> str:
    """The bar slot of the chip's next freeze: named by the manifest it will link to."""
    return f"{BAR_DIR}/{prev_manifest_sha256}.{chip}.json"


def report_section(root: Path, recs: Any = None) -> tuple[list[str], list[dict]]:
    """Whether each freeze has a bar file. No verdict and no check of the file (later release)."""
    lines, rows = ["## Pre-registered bars", "", HEADER, LATER, ""], []
    mdir = root / "ledger" / "manifests"
    for mf in sorted(mdir.glob("*.json")) if mdir.is_dir() else []:
        m = S.Manifest.model_validate_json(mf.read_text(encoding="utf-8"))
        rel = bar_path(m.prev_manifest_sha256, m.freeze_id.split(".")[1])
        status = f"bar file {rel} (not verified)" if (root / rel).is_file() else NO_BAR
        lines.append(f"- {m.freeze_id}: {status}")
        rows.append({"freeze_id": m.freeze_id, "status": status})
    return [*lines, ""], rows
