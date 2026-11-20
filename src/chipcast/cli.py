"""Command line: `chipcast card lint`, `predict`, `freeze`, `store-run`, `settle`, `report`,
`score`, `spend`, `ots-upgrade`, `sync-workflow`, `card update`. `chipcast --help` lists them."""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError

from chipcast.schema import Card

URL_RE = re.compile(r"^https?://\S+$")
NUMERIC_FIELDS = {
    "mem_bandwidth_gb_s",
    "sm_count",
    "l2_mib",
    "boost_clock_mhz",
    "peak_tflops.bf16",
    "peak_tflops.fp8",
    "peak_tflops.fp4",
    "peak_tflops.int8",
}


def lint_card(path: Path, today: dt.date | None = None) -> tuple[list[str], int, int]:
    """Return (problems, fields_with_value, null_fields) for one card file."""
    today = today or dt.datetime.now(dt.UTC).date()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        return [f"cannot read YAML: {e}"], 0, 0
    if not isinstance(raw, dict):
        return ["top level must be a mapping"], 0, 0
    try:
        card = Card.model_validate(raw)
    except ValidationError as e:
        return [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()], 0, 0

    problems: list[str] = []
    if card.chip != path.stem:
        problems.append(
            f"chip {card.chip!r} does not match the file name {path.stem!r}"
        )
    filled = nulls = 0
    for name, field in card.iter_fields():
        if field.value is None:
            nulls += 1
            if field.source is not None or field.date is not None:
                problems.append(f"{name}: null value must not carry source or date")
            continue
        filled += 1
        if not field.source:
            problems.append(f"{name}: non-null field has no source")
        elif field.provenance == "spec" and not URL_RE.match(field.source):
            problems.append(f"{name}: a spec source must be an http(s) URL")
        try:
            when = dt.date.fromisoformat(field.date or "")
        except ValueError:
            problems.append(f"{name}: date is not a calendar date")
        else:
            if when > today:
                problems.append(f"{name}: date {field.date} is in the future")
        if name in NUMERIC_FIELDS:
            v = field.value
            if isinstance(v, bool) or not isinstance(v, int | float) or v <= 0:
                problems.append(f"{name}: needs a positive number, got {v!r}")
        elif not isinstance(field.value, bool):
            problems.append(f"{name}: a feature flag must be true or false")
    return problems, filled, nulls


def card_lint(paths: list[Path]) -> int:
    if not paths:
        print("card lint: no card files found", file=sys.stderr)
        return 1
    bad = 0
    for p in paths:
        problems, filled, nulls = lint_card(p)
        if problems:
            bad += 1
            print(f"FAIL {p}")
            for line in problems:
                print(f"  - {line}")
        else:
            print(f"OK   {p} ({filled} sourced fields, {nulls} null)")
    print(f"{len(paths) - bad} of {len(paths)} cards pass")
    return 1 if bad else 0


def _repo() -> Path:
    return Path.cwd()


def cmd_predict(args: argparse.Namespace) -> int:
    from chipcast.loop import LoopError, predict

    try:
        preds, abst = predict(
            _repo(),
            args.chip,
            args.suite,
            tuple(args.predictors.split(",")),
            version=args.version,
        )
    except LoopError as e:
        print(f"predict: {e}", file=sys.stderr)
        return 1
    print(f"{len(preds)} predictions, {len(abst)} abstentions (nothing written)")
    for a in abst:
        print(f"  abstain {a.predictor} {a.workload_id}: {a.reasons[0]}")
    return 0


def cmd_freeze(args: argparse.Namespace) -> int:
    from chipcast.freeze import FreezeError
    from chipcast.ledger import Ledger
    from chipcast.loop import LoopError, freeze_chip
    from chipcast.witness import RealNet

    led = Ledger.open(_repo())
    try:
        res, n, na = freeze_chip(
            led,
            RealNet(),
            _repo(),
            args.chip,
            args.suite,
            tuple(args.predictors.split(",")),
        )
    except (LoopError, FreezeError) as e:
        print(f"freeze: {e}", file=sys.stderr)
        return 1
    print(
        f"freeze_id={res.freeze_id} predictions={n} abstentions={na} "
        f"tsa_gen_time={res.t_freeze_tsa:%Y-%m-%dT%H:%M:%SZ} ots_ok={res.ots_ok} "
        f"ledger_commit={res.commit}"
    )
    return 0


def cmd_store_run(args: argparse.Namespace) -> int:
    from chipcast.ledger import Ledger
    from chipcast.loop import LoopError, store_run
    from chipcast.witness import RealNet

    led = Ledger.open(_repo())
    try:
        t_end, ots_ok = store_run(led, RealNet(), args.chip, args.run_id, args.file)
    except LoopError as e:
        print(f"store-run: {e}", file=sys.stderr)
        return 1
    print(
        f"stored run {args.run_id}: tsa_gen_time={t_end:%Y-%m-%dT%H:%M:%SZ} ots_ok={ots_ok}"
    )
    return 0


def cmd_settle(args: argparse.Namespace) -> int:
    from chipcast.ledger import Ledger, LedgerError
    from chipcast.settle import SettleError, settle_run, unsettled
    from chipcast.witness import RealNet

    led = Ledger.open(_repo())
    try:
        out = settle_run(led, args.freeze_id, args.run_id, net=RealNet())
    except (SettleError, LedgerError) as e:
        print(f"settle: {e}", file=sys.stderr)
        return 1
    ok = [s for s in out if s.ok]
    print(f"settled {len(out)} records, ok={len(ok)}, not ok={len(out) - len(ok)}")
    print(
        f"order_witness: {sorted({s.order_witness for s in out})} tier: {sorted({s.tier for s in out})}"
    )
    bad: dict[str, int] = {}
    for s in out:
        for c in s.checks:
            if not c.ok:
                bad[c.name] = bad.get(c.name, 0) + 1
    if bad:
        print(f"failed checks: {bad}")
    print(f"unsettled predictions: {len(unsettled(led, args.freeze_id))}")
    return 0


def cmd_ots_upgrade(args: argparse.Namespace) -> int:
    from chipcast.ledger import Ledger, LedgerError
    from chipcast.ots import upgrade_pending
    from chipcast.witness import RealNet

    led = Ledger.open(_repo())
    try:
        rep = upgrade_pending(
            led, RealNet(), args.freeze_id, publish=not args.no_publish
        )
    except LedgerError as e:
        print(f"ots-upgrade: {e}", file=sys.stderr)
        return 1
    print(
        f"ots-upgrade: already confirmed {len(rep.confirmed_before)}, upgraded "
        f"{len(rep.upgraded)}, still pending {len(rep.still_pending)}, failed {len(rep.failed)}"
    )
    for rel in rep.still_pending:
        print(f"  pending: {rel}")
    for line in rep.failed:
        print(f"  failed: {line}", file=sys.stderr)
    if rep.commit:
        print(f"ledger_commit={rep.commit}")
    elif rep.upgraded:
        print("upgraded locally; not committed (--no-publish)")
    return 1 if rep.failed else 0


def cmd_sync_workflow(args: argparse.Namespace) -> int:
    from chipcast.ledger import Ledger, LedgerError

    led = Ledger.open(_repo())
    try:
        sha = led.sync_workflow()
    except LedgerError as e:
        print(f"sync-workflow: {e}", file=sys.stderr)
        return 1
    print(
        f"ledger_commit={sha}" if sha else "ledger.yml on ledger already matches main"
    )
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from chipcast.ledger import Ledger
    from chipcast.report import write_report

    led = Ledger.open(_repo())
    mp, _jp = write_report(
        led,
        args.name,
        args.title,
        supply_limited=tuple(args.supply_limited),
    )
    sha = led.commit_and_push(f"report: {args.name}")
    print(f"wrote {mp.relative_to(led.root)} ledger_commit={sha}")
    return 0


def _now(args: argparse.Namespace) -> dt.datetime:
    if getattr(args, "as_of", None):
        return dt.datetime.fromisoformat(args.as_of).astimezone(dt.UTC)
    return dt.datetime.now(dt.UTC)


def cmd_score(args: argparse.Namespace) -> int:
    """Score the ledger and print the report. Writes nothing, commits nothing, pushes nothing."""
    from chipcast.ledger import Ledger
    from chipcast.report import build_report

    led = Ledger.open(_repo())
    md, _js = build_report(
        led,
        args.title,
        supply_limited=tuple(args.supply_limited),
        now=_now(args),
    )
    print(md, end="")
    return 0


def cmd_spend(args: argparse.Namespace) -> int:
    """Month totals, open runs and the room under the caps, from the ledger. Read only."""
    from chipcast.ledger import Ledger
    from chipcast.spend import load_budget, render_spend, summarize

    budget_path = args.budget or _repo() / "config" / "budget.yaml"
    if not budget_path.exists():
        print(f"spend: no budget file at {budget_path}", file=sys.stderr)
        return 1
    led = Ledger.open(_repo())
    s = summarize(led, load_budget(budget_path), _now(args), args.month)
    print("\n".join(render_spend(s)))
    return 0


def cmd_card_update(args: argparse.Namespace) -> int:
    from chipcast.loop import card_update

    notes = dict(n.split("=", 1) for n in args.note)
    changed = card_update(
        args.cards_dir / f"{args.chip}.yaml",
        args.source_file,
        run_id=args.run_id,
        source=args.source,
        notes=notes,
    )
    for line in changed:
        print(f"updated {line}")
    print(f"{len(changed)} fields updated")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="chipcast")
    sub = ap.add_subparsers(dest="cmd", required=True)
    card = sub.add_parser("card", help="hardware card tools").add_subparsers(
        dest="card_cmd", required=True
    )
    lint = card.add_parser(
        "lint", help="check cards/*.yaml against the schema and source rules"
    )
    lint.add_argument("files", nargs="*", type=Path)
    lint.add_argument("--cards-dir", type=Path, default=Path("cards"))
    upd = card.add_parser(
        "update",
        help="store measured bandwidth and dense peaks beside the spec values (caller commits)",
    )
    upd.add_argument("chip")
    upd.add_argument("--from", dest="source_file", type=Path, required=True)
    upd.add_argument("--run-id", required=True)
    upd.add_argument("--source", required=True, help="ledger path@commit of the run")
    upd.add_argument(
        "--note",
        action="append",
        default=[],
        metavar="FIELD=TEXT",
        help="extra sentence for one field's measured note",
    )
    upd.add_argument("--cards-dir", type=Path, default=Path("cards"))

    for name, fn, help_ in (
        ("predict", cmd_predict, "dry run: count predictions, write nothing"),
        ("freeze", cmd_freeze, "predict, stamp (TSA + OTS) and push to ledger"),
    ):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--chip", required=True)
        sp.add_argument("--suite", default="v0")
        sp.add_argument("--predictors", default="spec_roofline")
        if name == "predict":
            sp.add_argument("--version", default="dryrun")
        sp.set_defaults(fn=fn)
    sr = sub.add_parser(
        "store-run", help="stamp and store a measurement file on ledger"
    )
    sr.add_argument("--chip", required=True)
    sr.add_argument("--run-id", required=True)
    sr.add_argument("--file", type=Path, required=True)
    sr.set_defaults(fn=cmd_store_run)
    st = sub.add_parser("settle", help="settle a stored run against its freeze")
    st.add_argument("--freeze-id", required=True)
    st.add_argument("--run-id", required=True)
    st.set_defaults(fn=cmd_settle)
    ou = sub.add_parser(
        "ots-upgrade",
        help="upgrade pending OpenTimestamps proofs and store them on ledger",
    )
    ou.add_argument("--freeze-id", default=None, help="only this manifest's proof")
    ou.add_argument(
        "--no-publish", action="store_true", help="upgrade files, do not commit or push"
    )
    ou.set_defaults(fn=cmd_ots_upgrade)
    sw = sub.add_parser(
        "sync-workflow",
        help="copy main's ledger.yml to the ledger branch (a push trigger reads the branch's copy)",
    )
    sw.set_defaults(fn=cmd_sync_workflow)
    rp = sub.add_parser("report", help="score the ledger, write reports/<name>.md")
    rp.add_argument("--name", required=True)
    rp.add_argument("--title", required=True)
    rp.add_argument(
        "--supply-limited",
        action="append",
        default=[],
        metavar="CHIP",
        help="chip with too little supply for n >= 30 (only b300 is honoured); its cells "
        "may use n >= 20 and are labelled (insufficient supply)",
    )
    rp.set_defaults(fn=cmd_report)

    sc = sub.add_parser(
        "score",
        help="score the ledger and print the report (writes nothing, unlike report)",
    )
    sc.add_argument("--title", default="chipcast score (not published)")
    sc.add_argument("--supply-limited", action="append", default=[], metavar="CHIP")
    sc.add_argument("--as-of", default=None, help=argparse.SUPPRESS)
    sc.set_defaults(fn=cmd_score)
    sp = sub.add_parser(
        "spend",
        help="month spend, open runs and the room under the caps (read only)",
    )
    sp.add_argument("--month", default=None, metavar="YYYY-MM")
    sp.add_argument(
        "--budget", type=Path, default=None, help="default config/budget.yaml"
    )
    sp.add_argument("--as-of", default=None, help=argparse.SUPPRESS)
    sp.set_defaults(fn=cmd_spend)

    args = ap.parse_args(argv)
    if args.cmd == "card" and args.card_cmd == "lint":
        files = args.files or sorted(args.cards_dir.glob("*.yaml"))
        return card_lint(files)
    if args.cmd == "card" and args.card_cmd == "update":
        return cmd_card_update(args)
    if getattr(args, "fn", None):
        return args.fn(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
