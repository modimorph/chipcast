"""Scoring (v3 S9). Pure functions over joined settled records; no ledger access except `load_records`.

A cell is one (tier, class, instr_match, slice, kind, predictor, transfer_mode). The same
cells are also built with kind="all" (every kind of that group together), which is the headline
view; rank pairs are always formed inside one (chip, kind).

Each sufficient cell carries:
- n and n_families (workload families: kind x shape family);
- MdAPE with a 95% interval: cluster bootstrap over family clusters (a family on several chips is
  one cluster), 2000 resamples,
  seed fixed (BOOTSTRAP_SEED is printed in every report);
- P90 absolute error and signed bias (median signed error), as in v2;
- interval coverage and rank accuracy, each with a 95% Wilson interval;
- for calibrated cells: k and the line "calibration points chosen in the manifest, excluded
  from the test set".

A cell with n < 30 or n_families < 5 is INSUFFICIENT: it carries `status`, n and families only,
never a metric, and `headline_cells` never returns it (B300 may use n >= 20 only when the chip
is passed in `supply_limited`, and the cell is then labelled).

Rank accuracy comes from the absolute predictions only (there is no ranking predictor).
Pairs whose measured gap is under 10% are "close calls": counted, excluded from the bar.
"""

from __future__ import annotations

import json
import math
import random
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

from chipcast.ledger import Ledger, LedgerError
from chipcast.schema import (
    ROUGH_PRIOR_NAMES,
    Manifest,
    Prediction,
    Settlement,
    sha256_hex,
)
from chipcast.workloads import family as workload_family
from chipcast.workloads import load_suite, v0_workloads

BOOTSTRAP_SEED = 20261117
BOOTSTRAP_RESAMPLES = 2000
MIN_N = 30
MIN_FAMILIES = 5
MIN_N_SUPPLY_LIMITED = 20
# Only these chips may use the relaxed n >= 20 (v3 section 5.5: "B300 may use n >= 20 only if
# marked insufficient supply"). Any other chip passed in `supply_limited` is ignored
# (issue #7, review S9 P2-4).
SUPPLY_LIMITED_CHIPS: frozenset[str] = frozenset({"b300"})
CLOSE_CALL_GAP = 0.10
Z95 = 1.96
ONE_CHIP_SENTENCE = (
    "These intervals are over workloads on one chip. They are not intervals over chips."
)
CALIBRATION_LINE = (
    "calibration points chosen in the manifest, excluded from the test set"
)


@dataclass(frozen=True)
class Rec:
    """One settled, joined record."""

    pred_id: str
    chip: str
    chip_tier: str
    klass: str
    instr_match: str
    slice: str
    kind: str
    predictor: str
    predictor_tier: str
    transfer_mode: str
    held_out: bool
    family: str
    workload_id: str
    point: float
    measured: float
    signed_pct_error: float
    abs_pct_error: float
    in_interval: bool
    ok: bool = True
    order_witness: str = "provider"
    precondition_violated: bool = False
    calib_k: int = 0
    # None: an older row without the field (derived from order_witness, see `order_is_proven`)
    order_proven: bool | None = None
    # which run this settlement belongs to and when its measurement file was stamped (the
    # verified TSA time); both decide which run of a prediction is scored (review P1-5, P1-6)
    freeze_id: str = ""
    run_id: str = ""
    t_end_tsa: str = ""


def order_is_proven(r: Rec) -> bool:
    """The provider proved the order (start more than 60 s after the freeze)."""
    if r.order_proven is not None:
        return r.order_proven
    return r.order_witness == "provider"


def order_unproven_count(recs: Iterable[Rec]) -> int:
    """Settled records on a rented (non-T0) chip whose order the provider did not prove.

    Go-bar item 1 fails when this is above 0. Counted over every such record, valid or not
    (issue #17, review S3-S5 P2-7 and S9 P2-9).
    """
    return sum(1 for r in recs if r.chip_tier != "T0" and not order_is_proven(r))


CellKey = tuple[str, str, str, str, str, str, str]


@dataclass
class Cell:
    key: CellKey
    n: int
    n_families: int
    n_chips: int
    status: str  # "ok" or "INSUFFICIENT"
    label: str  # human line for an insufficient cell, empty otherwise
    supply_limited: bool = False
    metrics: dict[str, Any] = field(default_factory=dict)
    # the frozen predictor tier of the records in this cell (not part of the cell key);
    # "rough_prior" if any record carries it
    predictor_tier: str = ""
    # the distinct chips of the records in this cell (the report counts chips per tier from these)
    chips: tuple[str, ...] = ()

    @property
    def sufficient(self) -> bool:
        return self.status == "ok"

    def as_dict(self) -> dict[str, Any]:
        tier, klass, im, sl, kind, pred, mode = self.key
        d: dict[str, Any] = {
            "tier": tier,
            "class": klass,
            "instr_match": im,
            "slice": sl,
            "kind": kind,
            "predictor": pred,
            "transfer_mode": mode,
            "n": self.n,
            "n_families": self.n_families,
            "n_chips": self.n_chips,
            "chips": list(self.chips),
            "status": self.status,
            "predictor_tier": self.predictor_tier,
        }
        if self.supply_limited:
            d["supply_limited"] = True
        if self.sufficient:
            d["metrics"] = self.metrics
        else:
            d["label"] = self.label  # no percentage anywhere in an insufficient cell
        return d


# ------------------------------------------------------------------ statistics


def quantile(sorted_vals: list[float], q: float) -> float:
    pos = q * (len(sorted_vals) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def median(vals: list[float]) -> float:
    return quantile(sorted(vals), 0.5)


def wilson(successes: int, n: int, z: float = Z95) -> tuple[float, float, float] | None:
    """(point, low, high) of a Wilson score interval, or None when n is 0."""
    if n <= 0:
        return None
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return p, max(0.0, centre - half), min(1.0, centre + half)


def cluster_bootstrap_ci(
    clusters: dict[Any, list[float]],
    stat,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> tuple[float, float]:
    """95% percentile interval of `stat(values)` resampling whole clusters with replacement."""
    keys = sorted(clusters, key=repr)
    rng = random.Random(seed)
    out: list[float] = []
    for _ in range(resamples):
        vals: list[float] = []
        for _ in keys:
            vals.extend(clusters[keys[rng.randrange(len(keys))]])
        out.append(stat(vals))
    out.sort()
    return quantile(out, 0.025), quantile(out, 0.975)


def rank_pairs_by_chip(recs: list[Rec]) -> dict[str, tuple[int, int, int]]:
    """`rank_pairs` for each chip alone: {chip: (correct, counted, close_calls)}.

    Go-bar item 7 needs at least 30 counted pairs on EACH chip; pooling 20 pairs on one chip with
    15 on another would pass a 30-pair gate that neither chip meets (issue #7, review S9 P2-2).
    """
    by_chip: dict[str, list[Rec]] = defaultdict(list)
    for r in recs:
        by_chip[r.chip].append(r)
    return {chip: rank_pairs(rs) for chip, rs in sorted(by_chip.items())}


def rank_pairs(recs: list[Rec]) -> tuple[int, int, int]:
    """(correct, counted, close_calls) over unordered pairs inside one (chip, kind).

    A pair with a measured gap under 10% is a close call and is not counted. A pair is
    correct when the predicted order equals the measured order; equal predictions are wrong.
    """
    correct = counted = close = 0
    groups: dict[tuple[str, str], list[Rec]] = defaultdict(list)
    for r in recs:
        groups[(r.chip, r.kind)].append(r)
    for rs in groups.values():
        for a, b in combinations(rs, 2):
            lo, hi = sorted((a.measured, b.measured))
            if lo <= 0 or (hi - lo) / lo < CLOSE_CALL_GAP:
                close += 1
                continue
            counted += 1
            if (a.point - b.point) * (a.measured - b.measured) > 0:
                correct += 1
    return correct, counted, close


# ------------------------------------------------------------------ eligibility and cells


NONFINITE_REASON = "non-finite number (NaN or inf) in the record"


def _finite(r: Rec) -> bool:
    return all(
        math.isfinite(x)
        for x in (r.point, r.measured, r.signed_pct_error, r.abs_pct_error)
    )


def exclusion_reason(r: Rec) -> str | None:
    """Why a settled record is not scored (None: scored). Counted in the report, never hidden."""
    if not _finite(r):
        # one NaN would make every median and bootstrap draw wrong (issue #7, review S9 P2-5)
        return NONFINITE_REASON
    if not r.ok:
        return "settlement not valid"
    if r.precondition_violated:
        return "precondition violated (excluded from eff_transfer scoring)"
    if r.chip_tier != "T0" and not order_is_proven(r):
        return "order not proven by the provider (order_witness=self on a rented chip)"
    if r.transfer_mode == "calibrated" and not r.held_out:
        return "calibrated but not held out (in-sample)"
    if not r.held_out and r.chip_tier != "T0":
        # lead decision N2 (17 Nov 2026): an earlier measurement of this chip+workload means the
        # record is not held out, whatever its label (zero_shot included). Review S9 P1-4.
        return "not held out (chip+workload measured before the freeze)"
    return None


REPEAT_REASON = "repeat measurement of an already-scored prediction"
DUPLICATE_REASON = (
    "second prediction for the same (freeze, predictor, workload, chip): counted once"
)


CROSS_FREEZE_REASON = (
    "repeat run, not held out: the same (predictor, mode, workload, chip) is already scored "
    "from another freeze"
)


def split_eligible(recs: Iterable[Rec]) -> tuple[list[Rec], dict[str, int]]:
    """`split_with_repeats` without the list of repeat records."""
    keep, dropped, _rep = split_with_repeats(recs)
    return keep, dropped


def split_with_repeats(
    recs: Iterable[Rec],
) -> tuple[list[Rec], dict[str, int], list[Rec]]:
    """`_split_one_freeze`, then a record that is not held out never adds a second copy.

    Lead decision (20 Nov 2026, DECISIONS.md "Score fix: repeat runs that are not held out"):
    a record with `held_out=false` (N2: its chip+workload was measured before its freeze) is
    scored only when no other eligible record of the same (predictor, transfer_mode, workload,
    chip) ranks before it. Rank: held out first, then the earliest stamp (`t_end_tsa`), then
    ledger order; it never looks at a value. So a second T0 loop of an already-scored workload
    stays out of n, while the S9 P1-4 T0 exemption still scores a lone not-held-out record.
    Held-out records are never dropped here: two blind freezes of one workload are two
    predictions (review P1-6, `test_another_freeze_chip_or_predictor_is_not_a_duplicate`).
    Dropped records are counted under CROSS_FREEZE_REASON and returned as the third item (the
    report prints them in "Repeat runs, not held out"). Records come back in ledger order.
    """
    recs = list(recs)
    keep, dropped = _split_one_freeze(recs)
    pos = {id(r): i for i, r in enumerate(recs)}
    first: dict[tuple[str, str, str, str], tuple[tuple[bool, str, int], int]] = {}
    for r in keep:
        key = (r.predictor, r.transfer_mode, r.workload_id, r.chip)
        rank = (not r.held_out, r.t_end_tsa or "~", pos[id(r)])
        if key not in first or rank < first[key][0]:
            first[key] = (rank, id(r))
    out: list[Rec] = []
    repeats: list[Rec] = []
    for r in keep:
        key = (r.predictor, r.transfer_mode, r.workload_id, r.chip)
        if r.held_out or not r.workload_id or first[key][1] == id(r):
            out.append(r)
        else:
            repeats.append(r)
    if repeats:
        dropped[CROSS_FREEZE_REASON] = dropped.get(CROSS_FREEZE_REASON, 0) + len(
            repeats
        )
    return out, dropped, repeats


def _split_one_freeze(recs: Iterable[Rec]) -> tuple[list[Rec], dict[str, int]]:
    """One record per prediction, and one prediction per (freeze, predictor, workload, chip).

    A freeze can be settled against several runs (a re-run after a crash, a second provider, a
    variance run). The rule is fixed before any measurement and does not look at a value or at the
    order in which `settle` was called (review P1-5): among the ELIGIBLE settlements of a
    prediction, the one whose measurement file was stamped earliest (`t_end_tsa`, the verified TSA
    time) is scored; ties go to ledger order. The later ones are counted under REPEAT_REASON and
    never reach n; they belong in the provider-variance table. A run that is not eligible is
    counted under its own reason. Two different predictions of one (freeze, predictor, workload,
    chip), or one body under two ids, count once (the earliest wins; review P1-6): n counts
    predictions, never copies. The records come back in ledger order.
    """
    recs = list(recs)
    why = [exclusion_reason(r) for r in recs]
    order = sorted(range(len(recs)), key=lambda i: (recs[i].t_end_tsa or "~", i))
    chosen: set[int] = set()
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str, str, str]] = set()
    dropped: dict[str, int] = defaultdict(int)
    for i in order:
        r, reason = recs[i], why[i]
        if reason is None and r.pred_id in seen_ids:
            reason = REPEAT_REASON
        key = (r.freeze_id, r.predictor, r.workload_id, r.chip)
        if reason is None and r.freeze_id and key in seen_keys:
            reason = DUPLICATE_REASON
        if reason is None:
            seen_ids.add(r.pred_id)
            seen_keys.add(key)
            chosen.add(i)
        else:
            dropped[reason] += 1
    return [recs[i] for i in sorted(chosen)], dict(dropped)


def _key(r: Rec, kind: str) -> CellKey:
    return (
        r.chip_tier,
        r.klass,
        r.instr_match,
        r.slice,
        kind,
        r.predictor,
        r.transfer_mode,
    )


def _cell(key: CellKey, recs: list[Rec], supply_limited_chips: frozenset[str]) -> Cell:
    n_fam = len({r.family for r in recs})
    chips = {r.chip for r in recs}
    limited = bool(chips) and chips <= supply_limited_chips
    min_n = MIN_N_SUPPLY_LIMITED if limited else MIN_N
    tiers = {r.predictor_tier for r in recs}
    ptier = "rough_prior" if "rough_prior" in tiers else min(tiers, default="")
    if len(recs) < min_n or n_fam < MIN_FAMILIES:
        return Cell(
            key,
            len(recs),
            n_fam,
            len(chips),
            "INSUFFICIENT",
            f"INSUFFICIENT (n={len(recs)}, families={n_fam}), do not trust",
            supply_limited=limited,
            predictor_tier=ptier,
            chips=tuple(sorted(chips)),
        )
    abs_err = [r.abs_pct_error for r in recs]
    # A cluster is a workload FAMILY, across every chip of the cell: the same family on two chips
    # is one cluster, not two independent ones (issue #7, review S9 P2-1). With one chip this is
    # the same draw sequence as before.
    clusters: dict[Any, list[float]] = defaultdict(list)
    for r in recs:
        clusters[r.family].append(r.abs_pct_error)
    lo, hi = cluster_bootstrap_ci(clusters, median)
    sorted_abs = sorted(abs_err)
    cov = wilson(sum(r.in_interval for r in recs), len(recs))
    correct, counted, close = rank_pairs(recs)
    rank = wilson(correct, counted)
    rank_chips: dict[str, Any] = {}
    for chip, (c_ok, c_n, c_close) in rank_pairs_by_chip(recs).items():
        w = wilson(c_ok, c_n)
        rank_chips[chip] = {
            "point": w[0] if w else None,
            "ci95": [w[1], w[2]] if w else None,
            "pairs": c_n,
            "close_calls": c_close,
        }
    m: dict[str, Any] = {
        "mdape_pct": median(abs_err),
        "mdape_ci95_pct": [lo, hi],
        "mdape_ci_basis": f"cluster bootstrap over {len(clusters)} family clusters "
        f"(a family on several chips is one cluster), "
        f"{BOOTSTRAP_RESAMPLES} resamples, seed {BOOTSTRAP_SEED}",
        "p90_abs_pct": quantile(sorted_abs, 0.90),
        "signed_bias_pct": median([r.signed_pct_error for r in recs]),
        "coverage": {"point": cov[0], "ci95": [cov[1], cov[2]], "n": len(recs)}
        if cov
        else None,
        "rank_accuracy": (
            {"point": rank[0], "ci95": [rank[1], rank[2]], "pairs": counted}
            if rank
            else None
        ),
        "close_calls": close,
        # the rank bar is read per chip (go-bar item 7); `rank_accuracy` above is the pooled view
        "rank_by_chip": rank_chips,
    }
    if key[6] == "calibrated":
        ks = [r.calib_k for r in recs]
        m["k"] = max(ks)
        m["k_range"] = [min(ks), max(ks)]
        m["calibration_line"] = CALIBRATION_LINE
    return Cell(
        key,
        len(recs),
        n_fam,
        len(chips),
        "ok",
        "",
        supply_limited=limited,
        metrics=m,
        predictor_tier=ptier,
        chips=tuple(sorted(chips)),
    )


def score(
    recs: Iterable[Rec],
    supply_limited: Iterable[str] = (),
    prior_dropped: dict[str, int] | None = None,
) -> tuple[list[Cell], dict[str, int]]:
    """All cells (per kind and kind="all") for the eligible records, and the exclusion counts.

    `prior_dropped` carries the counts of rows the loader refused before they became records
    (a non-finite number, a settlement whose prediction is in no manifest); they are added to the
    exclusion counts so the report prints them.
    """
    keep, dropped, _rep = split_with_repeats(recs)
    for why, n in (prior_dropped or {}).items():
        dropped[why] = dropped.get(why, 0) + n
    limited = frozenset(supply_limited) & SUPPLY_LIMITED_CHIPS
    groups: dict[CellKey, list[Rec]] = defaultdict(list)
    for r in keep:
        groups[_key(r, r.kind)].append(r)
        groups[_key(r, "all")].append(r)
    cells = [_cell(k, rs, limited) for k, rs in sorted(groups.items())]
    return cells, dropped


def is_rough_prior(c: Cell) -> bool:
    """A rough-prior cell: the frozen tier says so, or the name is a registered rough prior.

    The tier is the rule (issue #17, review S3-S5 P2-5): any predictor frozen with tier
    `rough_prior` stays out of tier tables and headlines, whatever its name.
    """
    return c.predictor_tier == "rough_prior" or c.key[5] in ROUGH_PRIOR_NAMES


def headline_cells(cells: Iterable[Cell]) -> list[Cell]:
    """What the README and the go-bar checks may use: sufficient cells only, never a rough prior.

    Only class `transferable`: `feature_gap` is reported after one target sweep, never zero-shot,
    never in the headline (v2 section 5.5, review S9 P1-2).
    """
    return [
        c
        for c in cells
        if c.sufficient
        and c.key[1] == "transferable"
        and not is_rough_prior(c)
        and c.key[0] != "T0"
    ]


def bar_status(
    point: float, low: float, high: float, bar: float, *, at_most: bool
) -> str:
    """`pass` when the point meets the bar, `pass (fragile)` when the interval crosses it too."""
    meets = point <= bar if at_most else point >= bar
    if not meets:
        return "fail"
    crosses = high > bar if at_most else low < bar
    return "pass (fragile)" if crosses else "pass"


# ------------------------------------------------------------------ loading from the ledger


UNMATCHED_REASON = "settlement whose prediction is in no manifest"


class SuiteFileChanged(LedgerError):
    """The suite file no longer matches the hash the manifest froze (review P2-5)."""


_NOT_CHECKED: Any = object()


def _suite_families(
    led: Ledger,
    suite: str,
    cache: dict[str, dict[str, str]],
    frozen_sha: str | None = _NOT_CHECKED,
):
    """workload_id -> family for the suite a prediction names (review S9 P2-7, P2-5).

    Suite v0 is the code's own list. Any other suite is read from `suites/<suite>.yaml` of the
    repo, and only when that file is byte-identical to the one the manifest froze
    (`suite_sha256`): families decide the bootstrap clusters, so an edit made after the freeze
    would change old records. A mismatch, or a manifest that records no hash, is refused.
    A suite file that cannot be read gives an empty table, so every family falls back to the
    kind (fewer families, which is the conservative side). A caller that passes no `frozen_sha`
    (the older direct call) gets no hash check; `load_records_counted` always passes the
    manifest's value, and None there means the manifest records none.
    """
    if suite not in cache:
        if suite == "v0":
            ws = v0_workloads()
        else:
            path = led.repo / "suites" / f"{suite}.yaml"
            if frozen_sha is None:
                raise SuiteFileChanged(
                    f"the manifest of a suite {suite!r} record does not record the hash of "
                    f"suites/{suite}.yaml, so its workload families cannot be trusted"
                )
            try:
                live = sha256_hex(path.read_bytes())
            except OSError:
                live = None
            if (
                frozen_sha is not _NOT_CHECKED
                and live is not None
                and live != frozen_sha
            ):
                raise SuiteFileChanged(
                    f"suites/{suite}.yaml changed after the freeze (sha256 {live[:12]} now, "
                    f"{frozen_sha[:12]} in the manifest); restore the file the freeze used"
                )
            try:
                ws = load_suite(path)
            except (OSError, ValueError, KeyError):
                ws = []
        cache[suite] = {w.workload_id: workload_family(w) for w in ws}
    return cache[suite]


def _finite_json(*vals: Any) -> bool:
    for v in vals:
        try:
            if not math.isfinite(float(v)):
                return False
        except (TypeError, ValueError):
            return False
    return True


def load_records_counted(led: Ledger) -> tuple[list[Rec], dict[str, int]]:
    """Join every settlement with its prediction, measurement value and workload family.

    Returns the records and the counts of rows that were refused on the way, by reason:
    a non-finite number in the settlement or the measurement, and a settlement whose prediction
    is in no manifest. Nothing is dropped silently (issue #7, review S9 P2-5 and P2-7).
    """
    path = led.path("ledger", "settled.jsonl")
    refused: dict[str, int] = defaultdict(int)
    if not path.exists():
        return [], {}
    fam_cache: dict[str, dict[str, str]] = {}
    preds: dict[str, Prediction] = {}
    calib_k: dict[str, int] = {}
    suite_sha: dict[str, str | None] = {}
    mdir = led.path("ledger", "manifests")
    for mf in sorted(mdir.glob("*.json")):
        manifest = Manifest.model_validate_json(mf.read_text(encoding="utf-8"))
        for f in manifest.files:
            for d in json.loads(
                led.path(*f.path.split("/")).read_text(encoding="utf-8")
            ):
                p = Prediction.model_validate(d, context={"skip_id_check": True})
                preds[p.pred_id] = p
                calib_k[p.pred_id] = len(manifest.calibrated_from)
                suite_sha[p.pred_id] = manifest.suite_sha256
    out: list[Rec] = []
    values: dict[tuple[str, str, str], float] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        raw = json.loads(line)
        if not _finite_json(raw.get("signed_pct_error"), raw.get("abs_pct_error")):
            refused[NONFINITE_REASON] += 1
            continue
        s = Settlement.model_validate(raw)
        p = preds.get(s.pred_id)
        if p is None:
            refused[UNMATCHED_REASON] += 1
            continue
        key = (s.measurement.chip, s.measurement.run_id, s.measurement.workload_id)
        if key not in values:
            mp = led.path(
                "ledger",
                "measurements",
                s.measurement.chip,
                f"{s.measurement.run_id}.jsonl",
            )
            for ml in mp.read_text(encoding="utf-8").splitlines():
                if ml:
                    md = json.loads(ml)
                    values[
                        (s.measurement.chip, s.measurement.run_id, md["workload_id"])
                    ] = float(md["value"])
        if not _finite_json(values[key], p.point):
            refused[NONFINITE_REASON] += 1
            continue
        families = _suite_families(led, p.suite, fam_cache, suite_sha.get(s.pred_id))
        out.append(
            Rec(
                pred_id=s.pred_id,
                chip=s.measurement.chip,
                chip_tier=s.tier,
                klass=p.klass,
                instr_match=p.instr_match,
                slice=p.slice,
                kind=p.kind,
                predictor=p.predictor.name,
                predictor_tier=p.predictor.tier,
                transfer_mode=p.transfer_mode,
                held_out=s.held_out,
                family=families.get(p.workload_id, p.kind),
                workload_id=p.workload_id,
                point=p.point,
                measured=values[key],
                signed_pct_error=s.signed_pct_error,
                abs_pct_error=s.abs_pct_error,
                in_interval=s.in_interval,
                ok=s.ok,
                order_witness=s.order_witness,
                precondition_violated=s.precondition_violated,
                calib_k=calib_k.get(s.pred_id, 0),
                order_proven=s.order_proven,
                freeze_id=s.freeze_id,
                run_id=s.measurement.run_id,
                t_end_tsa=s.t_end_tsa or "",
            )
        )
    return out, dict(refused)


def load_records(led: Ledger) -> list[Rec]:
    """`load_records_counted` without the counts (the counts are printed by `write_report`)."""
    return load_records_counted(led)[0]
