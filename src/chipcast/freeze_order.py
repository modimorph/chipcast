"""Freeze-order guard (issue #48): no held-out workload runs before its prediction is frozen.

Held out: a `v1y` id, or a row with a `v1y` shape or its exact m<->n transpose (`keys`). The
truth is the generators in `chipcast.workloads`, never a file. A held-out row runs only if it is
the generator's row for its id, and runs or is stored only if the named freeze (verified, on
origin/ledger) predicts that id, stamped strictly before the start. Fails closed. A new kind
(`copy_h2d`, suite `h2d1`, issue #83) follows the same order rule, though it is not held out.
"""

from __future__ import annotations

import datetime as dt
import functools
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

STAMP = "%Y-%m-%dT%H:%M:%SZ"
TOL = dt.timedelta(minutes=5)  # how far a stored run start may lie ahead of the clock
REPO = Path(__file__).resolve().parents[2]


class FreezeOrderError(RuntimeError):
    """A held-out id has no earlier frozen prediction, or the check could not be made."""


def keys(w: Mapping[str, Any], swap: bool = False) -> set[tuple]:
    """Bench shape keys under any id (`swap`: as the m<->n transpose). Copied in bench/."""
    p, kind = w.get("params") or {}, w.get("kind")
    if kind in ("gemm", "gemv"):
        m, n, k = (int(p[x]) for x in "mnk")
        return {("mm", n, k), ("t", *((n, m) if swap else (m, n)), k)}
    return {("copy", int(p["bytes"]))} if kind == "copy" else set()


@functools.cache
def truth() -> tuple[dict[str, dict], frozenset[str], frozenset]:
    """(id -> suite row for every suite, held-out ids, held-out keys), from the generators."""
    from chipcast.h2d_suite import h2d1_workloads
    from chipcast.oref_suite import all_oref_workloads
    from chipcast.workloads import v0_workloads, v1_suites

    v, _ = v1_suites()
    suites = (v0_workloads(), *v.values(), h2d1_workloads(), all_oref_workloads())
    rows = {w.workload_id: w.dump() for ws in suites for w in ws}
    held = [w.dump() for w in v["v1y"]]  # the held-out suite
    ids = frozenset(w["workload_id"] for w in held)
    return rows, ids, frozenset().union(*(keys(w, swap=True) for w in held))


def held(w: Mapping[str, Any]) -> bool:
    """A held-out row: a held-out id, or a held-out shape under any id. Unreadable: held."""
    _, ids, shapes = truth()
    try:
        return w["workload_id"] in ids or bool(keys(w) & shapes)
    except (KeyError, TypeError, ValueError, AttributeError):
        return True


FREEZE_FIRST_KINDS = frozenset({"copy_h2d", "nvme_read", "moe_offload_decode"})


def guarded(w: Mapping[str, Any]) -> bool:
    if held(w):
        return True
    row = truth()[0].get(w.get("workload_id"), {})
    if str(row.get("suite", "")).startswith("oref_"):
        return True
    return FREEZE_FIRST_KINDS & {w.get("kind"), row.get("kind")} != set()


def open_ledger(repo: Path) -> Any:
    """The ledger worktree: never created here (a fetch only moves `origin/ledger`)."""
    from chipcast.ledger import Ledger

    led = Ledger(repo)
    if not (led.root / ".git").exists():
        raise ValueError(f"no ledger worktree at {led.root}")
    led.assert_on_ledger()
    return led


def frozen_cover(led: Any, chip: str, freeze_id: str) -> tuple[dt.datetime, set[str]]:
    """(t_freeze_tsa, ids) of a freeze `assert_frozen` accepts, every file sha256-checked."""
    from chipcast.freeze import assert_frozen
    from chipcast.schema import Manifest, sha256_hex

    if not re.fullmatch(r"[\w.-]+", freeze_id) or freeze_id.split(".")[1:2] != [chip]:
        raise ValueError("not a freeze id of this chip")
    led.fetch()  # origin may have moved since the last fetch
    t = assert_frozen(led, freeze_id)
    man = led.path("ledger", "manifests", f"{freeze_id}.json").read_text("utf-8")
    ids: set[str] = set()
    for mf in Manifest.model_validate_json(man).files:
        data = led.path(*mf.path.split("/")).read_bytes()
        if sha256_hex(data) != mf.sha256:
            raise ValueError(f"{mf.path} does not match its sha256")
        ids |= {p["workload_id"] for p in json.loads(data)}
    return t, ids


def check(chip: str, freeze_id: str, at: Mapping, led: Any = None) -> list[str]:
    """Refuse unless freeze `freeze_id` holds every id in `at` (held-out id -> earliest run
    start) and was stamped before that start. Nothing held out: the ledger is not opened."""
    if not at:
        return []
    if max(at.values()) > dt.datetime.now(dt.UTC) + TOL:
        raise FreezeOrderError("a run start lies in the future")
    try:
        t_frozen, have = frozen_cover(led or open_ledger(REPO), chip, freeze_id)
    except Exception as e:
        raise FreezeOrderError(f"freeze {freeze_id!r} unusable on {chip}: {e}") from e
    bad = [i for i in sorted(at) if i not in have or not t_frozen < at[i]]
    if bad:
        raise FreezeOrderError(
            f"{len(bad)} held-out id(s), e.g. {bad[0]}: not in {freeze_id} or not before start"
        )
    return sorted(at)


def check_rows(chip: str, freeze_id: str, rows: list, now: dt.datetime) -> list[str]:
    """Run side: a held-out row must be its id's suite row (no relabel), then `check`."""
    for w in filter(guarded, rows):
        if w != truth()[0].get(w.get("workload_id")):
            raise FreezeOrderError(f"{w.get('workload_id')!r} is not its suite's row")
    return check(
        chip, freeze_id, {w["workload_id"]: now for w in filter(guarded, rows)}
    )


def check_measurement_file(led: Any, chip: str, path: Path) -> list[str]:
    """Store side, by id only (a line has no shape): one named freeze, no broken line, no id
    in no suite when a line names a freeze or another id is known (a look-alike)."""
    at: dict[str, dt.datetime] = {}
    fids, wids = set(), []
    for line in filter(str.strip, Path(path).read_text("utf-8").splitlines()):
        try:
            d = json.loads(line)
            wids.append(wid := str(d["workload_id"]))
            fids.add(d.get("freeze_id"))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise FreezeOrderError(f"a measurement line is unreadable: {e!r}") from e
        try:
            t = dt.datetime.strptime(f"{d.get('start_utc_self')}+0000", STAMP + "%z")
        except ValueError:  # no usable start: a held-out id refuses
            t = dt.datetime.max.replace(tzinfo=dt.UTC)
        if guarded(d):
            at[wid] = min(t, at.get(wid, t))
    unknown = [i for i in wids if i not in truth()[0]]
    if unknown and (fids != {None} or len(unknown) < len(wids)):
        raise FreezeOrderError(f"id {unknown[0]!r} is in no suite")
    return check(chip, str(fids.pop() or "") if len(fids) == 1 else "", at, led)
