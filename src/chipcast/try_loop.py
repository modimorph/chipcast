"""`chipcast try` (issue #65): `compare` scores a candidate against a baseline with an exact sign-flip
test (part A); `run` and `main` are the read-only command (part B1). Nothing here opens a file for writing."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from chipcast.schema import sha256_hex
from chipcast.score import median

ALPHA, MAX_G, MIN_G = 0.05, 22, 6  # MIN_G: the smallest G whose floor 2/2^G is <= ALPHA
REPO = Path(__file__).resolve().parents[2]
HELP = """Score a candidate predictor against a baseline on settled v0 data. Advice only: this command is read-only (nothing is frozen, merged, logged or written). v1x workloads cannot be compared yet.
There is no attempts log and no attempt cap yet: they arrive in a later release, so this is a calculator, not a brake.
Every result names its ledger: path, commit, `dirty` (uncommitted or untracked change under ledger/), branch, and freshness against the local origin/ledger ref (never fetched; unknown = "freshness not checked"). A verdict word is printed only for a clean checkout of the ledger branch that origin/ledger also has; any other source prints the numbers with the verdict UNVERIFIED SOURCE (exit 5). That agreement is with the LOCAL origin/ledger ref, which can be moved by hand: a verdict is not proof against the server. Replace refs or grafts in the checkout also give UNVERIFIED SOURCE. Git state is read with git --no-optional-locks, in a fixed environment (no GIT_* variable, no global config, fsmonitor off). Python may write .pyc files in the package folder, like any Python tool.
Exit codes: exit 0 a verdict on committed ledger data (IMPROVED, NOT SHOWN, REGRESSED); exit 2 usage or data error; exit 3 INCOMPARABLE; exit 4 INSUFFICIENT; exit 5 UNVERIFIED SOURCE."""
NOTE = "\nagreement is with the LOCAL origin/ledger ref, which can be moved by hand: a verdict is not proof against the server"
NOT_RESULT = "not a result: the data read is not shown to be the committed ledger"
CODES = {"INCOMPARABLE": 3, "INSUFFICIENT": 4, "UNVERIFIED SOURCE": 5}


BOUND = 1e6  # a score further than this factor from the measurement is a unit error, not a prediction


class TryError(Exception): ...  # one clear line for the caller; the command exits 2


@dataclass(frozen=True)
class Row:
    chip: str
    wid: str
    family: str
    kind: str
    measured: float
    kernels: tuple = ()
    run: str = ""


def exact_p(ms: list[float]) -> float:
    """Two-sided exact sign-flip p of sum(ms), ties counted; the first sign is fixed (mirror)."""
    sums = array("d", [abs(ms[0])])
    for m in map(abs, ms[1:]):
        sums = array("d", (s + x for s in sums for x in (m, -m)))
    lim = abs(sum(ms)) - 1e-12 * (1 + sum(map(abs, ms)))
    return sum(abs(s) >= lim for s in sums) / len(sums)


def evaluate(rows: list[Row], base, cand) -> dict:
    """`base`, `cand`: Row -> ms or None (abstains). A candidate abstaining on a baseline-scored row: INCOMPARABLE."""
    fam, n, used, gone = defaultdict(list), Counter(), [], Counter()
    for r in rows:
        pair = (base(r), cand(r))
        n["base"] += pair[0] is None
        n["cand"] += pair[1] is None
        n["both"] += pair == (None, None)
        gone[r.chip] += pair[1] is None and pair[0] is not None
        if None in pair:
            continue
        for who, v in zip(("baseline", "candidate"), pair, strict=True):
            if (
                isinstance(v, bool)
                or not isinstance(v, int | float)
                or not (0 < v < math.inf and 1 / BOUND <= v / r.measured <= BOUND)
            ):
                raise TryError(
                    f"{who} prediction on {r.wid}: not a finite positive time within 1e6x of the "
                    "measured value; a bigger miss is a unit error and would swamp every median"
                )
        eb, ec = (abs(v - r.measured) / r.measured * 100 for v in pair)
        fam[r.family].append(eb - ec)
        used.append(r)
    if not fam:
        raise TryError(f"no pairs: 0 of {len(rows)} rows answered by both")
    ms = [median(v) for _, v in sorted(fam.items())]
    g, effect, nz = len(ms), sum(ms) / len(ms), sum(m != 0 for m in ms)
    res = {"G": g, "pairs": len(used), "dropped": n["base"] + n["cand"] - n["both"]}
    res |= {f"{k}_abstained": n[k] for k in ("base", "cand", "both")}
    res |= {"chips": sorted({r.chip for r in used}), "effect": effect, "p": None}
    res |= {"runs": sorted({f"{r.chip}:{r.run}" for r in used})}
    res["base_only"] = n["base"] - n["both"]
    res["p_min"] = min(1, 2 / 2**nz)
    if g > MAX_G:
        raise TryError(f"G={g}: exact enumeration is built for at most {MAX_G}")
    no = res | {"effect": None}  # no effect and no p for a verdict that is not a result
    only = n["cand"] - n["both"]
    if only:
        ok = sorted({r.chip for r in rows} - set(+gone))
        why = f"the candidate abstained on {only} rows the baseline scored, on chips {', '.join(sorted(+gone))}; no IMPROVED verdict; try chip scope {ok[0] if ok else '(none has every answer)'}"
        return no | {"verdict": "INCOMPARABLE", "reason": why}
    if g < MIN_G:
        why = f"G={g}: too few families to reach p <= {ALPHA}; need G >= {MIN_G}"
        return no | {"verdict": "INSUFFICIENT", "reason": why}
    res["p"] = exact_p(ms)
    v = "NOT SHOWN" if res["p"] > ALPHA else "IMPROVED" if effect > 0 else "REGRESSED"
    return res | {"verdict": v, "reason": f"p={res['p']:.3g} against {ALPHA}"}


def refuse_held_out(ids: list[str]) -> None:
    from chipcast.freeze_order import held, truth

    rows, held_ids, _ = truth()
    for i in ids:
        if i in held_ids or (i in rows and held(rows[i])):
            raise TryError(f"{i!r} is held out; never scored")


def load_rows(led, ids: list[str]) -> list[Row]:
    from chipcast.schema import Kernel
    from chipcast.score import load_records_counted, split_eligible

    rows: dict[tuple, Row] = {}
    for r in split_eligible(load_records_counted(led)[0])[0]:
        if r.workload_id in ids and (r.chip, r.workload_id) not in rows:
            p = led.path("ledger", "measurements", r.chip, f"{r.run_id}.jsonl")
            lines = map(json.loads, p.read_text("utf-8").splitlines())
            d = next(d for d in lines if d["workload_id"] == r.workload_id)
            ks = tuple(Kernel.model_validate(k) for k in d.get("kernels", []))
            rows[r.chip, r.workload_id] = Row(
                r.chip, r.workload_id, r.family, r.kind, r.measured, ks, r.run_id
            )
    return list(rows.values())


def predict_fn(name: str, repo: Path, rows: list[Row]):
    # Row -> ms or None; contexts as in `loop.predict`; a 4090 row never gets its own measurement as source
    from chipcast.cards import load_card
    from chipcast.loop import CARD_ONLY, PREDICTORS, SOURCE_CHIP
    from chipcast.predictors.base import Context, Observation
    from chipcast.workloads import v0_workloads

    if name not in PREDICTORS:
        raise TryError(f"unknown predictor {name!r}; known: {sorted(PREDICTORS)}")
    pred, ws = PREDICTORS[name](), {w.workload_id: w for w in v0_workloads()}
    obs = {
        r.wid: Observation(r.wid, r.chip, r.measured, r.kernels)
        for r in rows
        if r.chip == SOURCE_CHIP
    }

    def card(chip):
        return load_card(repo / "cards" / f"{chip}.yaml")

    def f(r: Row):
        only = name in CARD_ONLY
        src = None if only or r.chip == SOURCE_CHIP else obs.get(r.wid)
        try:
            ctx = Context(
                ws[r.wid], card(r.chip if only else SOURCE_CHIP), card(r.chip), src
            )
            est, _ = pred.predict(ctx)
        except Exception as e:
            raise TryError(f"{name} raised {type(e).__name__} on {r.wid}: {e}") from e
        return est and est.point

    return f


def scope_of(res: dict) -> str:
    src = ", ".join(res.get("src", [])) or "none"
    c, r = ", ".join(res["chips"]), ", ".join(res["runs"])
    return f"chips {c}; runs {r}; source runs {src}; {res['pairs']} pairs; G={res['G']}"


def git_read(led, root, *a) -> str:
    """stdout of one read-only git call, "" when it fails (a status call always prints a header, so "" is never clean).
    It runs through `Ledger._git`, which hard-codes the process environment and sits in a protected file; so the
    environment is fixed for the call with `patch.dict` on `os.environ`: no GIT_* variable, no global config, no
    fsmonitor hook. That is process-wide for the call's length: fine for this single-threaded command."""
    from chipcast.ledger import LedgerError

    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    try:
        with patch.dict(os.environ, env, clear=True):
            return led._git(
                ["--no-optional-locks", "-c", "core.fsmonitor=false", *a], root
            )
    except LedgerError:
        return ""
    except OSError as e:
        raise TryError(
            f"git cannot run ({type(e).__name__}): the source cannot be shown"
        ) from None


def provenance(led) -> tuple[str, str, str]:
    """(long line, short form, why this is not a result on the ledger or ""). Read-only git, no fetch."""
    from chipcast.ledger import BRANCH

    def g(*a):
        return git_read(led, led.root, *a)

    out = g("rev-parse", "--show-toplevel", "HEAD", "--abbrev-ref", "HEAD").split("\n")
    if len(out) != 3 or Path(out[0]).resolve() != led.root.resolve():
        no = "not a git checkout"
        return f"ledger: {led.root} ({no}, commit not determined)", f"ledger {no}", no
    _, sha, br = out
    why, name = [], f"{led.remote}/{BRANCH}"
    if (
        br != BRANCH
    ):  # `Ledger.assert_on_ledger` would run git with the caller's environment
        why += [f"{led.root} is on {br!r} at {out[0]}, expected branch {BRANCH!r}"]
    # a failed status prints nothing, not even its `# branch` header line
    st = g("status", "--porcelain=v2", "--branch", "-uall", "--", "ledger")
    bad = [x for x in st.splitlines() if x[0] != "#"]
    d = " dirty" if bad else "" if st else " status unreadable"
    why += ["uncommitted or untracked changes under ledger/"] * bool(bad)
    why += ["git status failed: cleanliness not shown"] * (not st)
    ref = g(
        "show-ref", "--verify", f"refs/remotes/{name}"
    ).split()  # exact ref: a tag named like it is not it
    a, b = (
        g("rev-list", "--left-right", "--count", f"HEAD...{ref[0]}").split()
        if ref
        else []
    ) or "??"
    fresh = f"{name} (local ref, not fetched): ahead {a}, behind {b}"
    if a == "?":
        fresh = f"no {name} ref"
        why += [f"{fresh}: source not shown to be the ledger"]
    elif a != "0":
        why += [f"{a} local commits not on {name}"]
    elif b != "0":
        fresh += ": not the newest ledger"
    graft = g("rev-parse", "--git-path", "info/grafts")
    if g("for-each-ref", "--count=1", "refs/replace/"):
        why += ["git replace refs exist: the history shown may not be the real history"]
    if graft and (led.root / graft).exists():
        why += ["a grafts file exists: the history shown may not be the real history"]
    c = git_read(
        led, led.repo, "rev-parse", "HEAD"
    )  # the cards come from the code checkout, not the ledger
    cs = git_read(
        led, led.repo, "status", "--porcelain=v2", "--branch", "-uall", "--", "cards"
    )
    cards = (
        c[:12] + " dirty" * any(x[0] != "#" for x in cs.splitlines())
        if c and cs
        else "commit not determined"
    )
    return (
        f"ledger: {led.root} @ {sha}{d} (branch {br}; {fresh}); cards: {cards}",
        f"ledger {sha[:12]}{d}, branch {br}",
        "; ".join(why),
    )


def render(res: dict, names: tuple, ids: list[str], chip: str | None, prov=None) -> str:
    g, h = res["G"], sha256_hex("\n".join(ids).encode())[:12]
    src = f"; {prov[1]}" if prov else ""
    mde = "not computed (no honest closed form at small G); simulate this test on the family medians"
    if g < MIN_G:
        mde = f"not computable at G = {g} (the test cannot reach {ALPHA} below G = {MIN_G})"
    stat = "effect: withheld (not a result for this verdict); p-value: withheld"
    if res["effect"] is not None:
        stat = f"""effect {res["effect"]:+.2f} pp (mean of family medians of APE_base - APE_cand; positive = candidate better)
exact two-sided sign-flip p = {res["p"]:.4g}; smallest p possible: {res["p_min"]:.3g}"""
    return f"""chipcast try: baseline {names[0]}, candidate {names[1]}, id list {h} ({len(ids)} ids), chip scope {chip or "all chips in the id list"}
{prov[0] + NOTE if prov else "ledger: not stated"}
scope: {scope_of(res)}; the baseline abstained on {res["base_only"]} rows the candidate answered (the rule does not guard that); exchangeability under sign flip of family medians is assumed; one settled data set; not a held-out result
G={g} families; abstained: baseline {res["base_abstained"]}, candidate {res["cand_abstained"]}, both {res["both_abstained"]} ({res["dropped"]} rows dropped)
{stat}
minimum detectable effect: {mde}
{res["reason"]}. Advice only: nothing kept, merged, frozen, logged or written.
VERDICT: {res["verdict"]} ({scope_of(res)}{src})"""


def compare(repo, baseline, candidate, led, ids, chip=None, prov=None) -> dict:
    """Result dict (`evaluate`'s fields plus `src`, `scope`, `text`); `ids` are checked before any record is read."""
    from chipcast.loop import SOURCE_CHIP

    refuse_held_out(ids)
    rows = load_rows(led, ids)
    base, cand = (predict_fn(n, repo, rows) for n in (baseline, candidate))
    scope = [r for r in rows if chip in (None, r.chip)]  # sources stay in `rows`
    if not scope:
        raise TryError(f"no settled rows on chip {chip!r} for this id list")
    res = evaluate(scope, base, cand)
    if prov and prov[2]:  # not a clean ledger checkout: no verdict word
        res["verdict"] = "UNVERIFIED SOURCE"
        res["reason"] = f"not a result on the ledger: {prov[2]}.\n{NOT_RESULT}"
    res["src"] = sorted({f"{r.chip}:{r.run}" for r in rows if r.chip == SOURCE_CHIP})
    res["scope"] = scope_of(res)
    res["text"] = render(res, (baseline, candidate), ids, chip, prov)
    return res


def read_ids(path: Path | None) -> list[str]:
    if path is None:
        from chipcast.workloads import v0_workloads

        return sorted(w.workload_id for w in v0_workloads())
    try:
        lines = path.read_text("utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as e:
        raise TryError(f"cannot read the id list {path}: {type(e).__name__}") from e
    ids = sorted({x.strip() for x in lines} - {""})
    if not ids:
        raise TryError(f"the id list {path} is empty; nothing to score")
    return ids


def run(repo, baseline, candidate, ids_file, open_ledger, chip=None) -> dict:
    ids = read_ids(ids_file)
    refuse_held_out(ids)  # before the ledger is touched
    led = open_ledger()
    return compare(repo, baseline, candidate, led, ids, chip, provenance(led))


class OneLine(argparse.ArgumentParser):
    def error(self, message):
        raise TryError(message)


def main(argv: list[str] | None = None) -> int:
    from chipcast.ledger import Ledger

    ap = OneLine(prog="chipcast_try", description=HELP)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--baseline", default="spec_roofline")
    ap.add_argument("--chip", help="score only this chip's rows (default: all chips)")
    ap.add_argument(
        "--ids", type=Path, help="id list file, one id per line (default: suite v0)"
    )
    ap.add_argument(
        "--ledger-root",
        type=Path,
        help="a checkout of the ledger branch (default: <repo>/.ledger)",
    )

    def open_ledger():  # never `Ledger.open`: that can create a worktree, and this command writes nothing
        led = Ledger(REPO)
        led.root = a.ledger_root or led.root
        if not (led.root / "ledger").is_dir():
            raise TryError(f"no ledger checkout at {led.root}; pass --ledger-root DIR")
        return led

    try:
        a = ap.parse_args(argv)
        res = run(REPO, a.baseline, a.candidate, a.ids, open_ledger, a.chip)
        try:
            print(res["text"])
            sys.stdout.flush()
        except (
            BrokenPipeError
        ):  # `| head -n 0`: leave quietly, and let Python's exit flush go to /dev/null
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except Exception as e:  # noqa: BLE001 - one line for any failure, never a traceback
        text = (str(e).splitlines() or [""])[0]
        print(
            f"chipcast try: {text if isinstance(e, TryError) else f'{type(e).__name__}: {text}'}",
            file=sys.stderr,
        )
        return 2
    return CODES.get(res["verdict"], 0)


if __name__ == "__main__":
    raise SystemExit(main())
