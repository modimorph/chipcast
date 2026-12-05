"""Command line: `chipcast card lint`, `predict`, `freeze`, `store-run`, `settle`, `report`,
`score`, `spend`, `verify`, `readme-table`, `ots-stamp`, `ots-upgrade`, `sync-workflow`, `card update`.
`chipcast --help` lists them. An expected failure (a missing file, an unknown chip, a ledger
refusal) prints one line `error: <reason>` on stderr and exits 1; only a bug shows a traceback."""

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
    "pcie_gb_s",
}
PCIE_REQUIRED = frozenset({"rtx4090"})


def _arch_problems(card: Card, today: dt.date) -> list[str]:
    """`arch` must carry a source: `arch_source` has the same value, an http(s) URL and a date."""
    src = card.arch_source
    if src is None or src.value is None:
        return [f"arch: {card.arch!r} has no source (add an `arch_source` field)"]
    out: list[str] = []
    if src.value != card.arch:
        out.append(f"arch_source: value {src.value!r} is not the arch {card.arch!r}")
    if src.provenance == "spec" and not URL_RE.match(src.source or ""):
        out.append("arch_source: a spec source must be an http(s) URL")
    try:
        when = dt.date.fromisoformat(src.date or "")
    except ValueError:
        out.append("arch_source: date is not a calendar date")
    else:
        if when > today:
            out.append(f"arch_source: date {src.date} is in the future")
    return out


def lint_card(
    path: Path,
    today: dt.date | None = None,
    *,
    require_arch_source: bool = False,
    require_pcie: bool = False,
) -> tuple[list[str], int, int]:
    """Return (problems, fields_with_value, null_fields) for one card file.

    `require_arch_source` makes a missing or wrong `arch_source` a problem. `chipcast card lint`
    sets it. The library default is off because older tests lint cards built from dicts without
    the field; a card with an `arch_source` is checked in either mode.
    """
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
    if require_arch_source or card.arch_source is not None:
        problems += _arch_problems(card, today)
    pcie = card.pcie_gb_s
    if (
        require_pcie
        and card.chip in PCIE_REQUIRED
        and (pcie is None or pcie.value is None)
    ):
        problems.append("pcie_gb_s: required for a chip with copy_h2d rows (issue #83)")
    fields = card.iter_fields() + ([("pcie_gb_s", pcie)] if pcie is not None else [])
    for name, field in fields:
        if field.value is None:
            if field.source is not None or field.date is not None:
                problems.append(f"{name}: null value must not carry source or date")
            continue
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
    filled = sum(f.value is not None for _, f in card.iter_fields())
    return problems, filled, len(card.iter_fields()) - filled


def card_lint(paths: list[Path]) -> int:
    if not paths:
        print("card lint: no card files found", file=sys.stderr)
        return 1
    bad = 0
    for p in paths:
        problems, filled, nulls = lint_card(
            p, require_arch_source=True, require_pcie=True
        )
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
            source_run=args.source_run,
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
    from chipcast.prereg import BarError, load_bar, loads
    from chipcast.settle import CHIP_TIER
    from chipcast.witness import RealNet

    bar = None  # read and checked before the ledger is touched (issue #63)
    if args.bar is not None:
        try:
            bar = loads(args.bar.read_text(encoding="utf-8"))
            b, tier = load_bar(bar), CHIP_TIER.get(args.chip)
            if (b.suite, b.tier) != (args.suite, tier):
                raise BarError(f"bar is {b.suite} {b.tier}, not {args.suite} {tier}")
        except (OSError, ValueError) as e:
            why = e if isinstance(e, BarError) else f"cannot read the bar file: {e}"
            print(f"freeze: {why}", file=sys.stderr)
            return 1
    led = Ledger.open(_repo())
    try:
        res, n, na = freeze_chip(
            led,
            RealNet(),
            _repo(),
            args.chip,
            args.suite,
            tuple(args.predictors.split(",")),
            source_run=args.source_run,
            bar=bar,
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

    if not args.file.is_file():  # before the ledger worktree is touched
        print(f"error: measurement file {args.file} does not exist", file=sys.stderr)
        return 1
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
    from chipcast.settle import unproven_rented

    n_self = sum(1 for s in out if unproven_rented(s.tier, s.order_witness))
    if n_self:
        print(
            f"go-bar item 1 FAIL: {n_self} record(s) on a rented chip have order_witness=self "
            "(no provider start time); they are not scored"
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


def cmd_schema_export(args: argparse.Namespace) -> int:
    from chipcast.contract import schema_export

    text = schema_export(args.out)
    if text is not None:
        sys.stdout.write(text)
    return 0


def cmd_check_run(args: argparse.Namespace) -> int:
    from chipcast.contract import check_run

    count, failures = check_run(_repo(), args.file, args.freeze_id)
    for line in failures:
        print(line)
    if failures:
        print(f"check-run: FAIL, {len(failures)} problem(s) in {count} line(s)")
        return 1
    print(f"check-run: ok, {count} line(s) match freeze {args.freeze_id}")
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


def cmd_ots_stamp(args: argparse.Namespace) -> int:
    from chipcast.ledger import Ledger
    from chipcast.loop import ots_stamp_manifest
    from chipcast.witness import RealNet

    sha = ots_stamp_manifest(Ledger.open(_repo()), RealNet(), args.freeze_id)
    print(
        f"ots-stamp: {args.freeze_id} already has a proof"
        if sha is None
        else f"ots-stamp: proof added; ledger_commit={sha}"
    )
    return 0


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


def cmd_verify(args: argparse.Namespace) -> int:
    """Run `gates/check_ledger.py` on a checkout of the ledger branch (what ledger.yml runs)."""
    root = args.root or _repo() / ".ledger"
    script = _repo() / "gates" / "check_ledger.py"
    if not script.is_file():
        print(
            f"error: {script} not found; run from the repository root", file=sys.stderr
        )
        return 1
    if not (root / "ledger").is_dir():
        print(
            f"error: no ledger checkout at {root}; pass --root DIR, or run a ledger command "
            "once (it creates .ledger)",
            file=sys.stderr,
        )
        return 1
    import importlib.util

    argv = ["--root", str(root)]
    if args.prev:
        argv += ["--prev", args.prev]
    if args.ots_verify:
        argv.append("--ots-verify")
    spec = importlib.util.spec_from_file_location("chipcast_check_ledger", script)
    assert spec is not None and spec.loader is not None
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    return int(gate.main(argv))


def cmd_readme_table(args: argparse.Namespace) -> int:
    """Check, or rewrite, the README results table against the ledger report it names."""
    from chipcast.readme_table import ReadmeTableError, check_readme, rewrite_readme

    readme = args.readme or _repo() / "README.md"
    try:
        if args.write:
            changed = rewrite_readme(_repo(), readme, ref=args.ledger_ref)
            print(
                "README results table rewritten"
                if changed
                else "README table is current"
            )
            return 0
        problems = check_readme(_repo(), readme, ref=args.ledger_ref)
    except ReadmeTableError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for p in problems:
        print(f"error: {p}", file=sys.stderr)
    if not problems:
        print("OK   README results table equals the ledger report")
    return 1 if problems else 0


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
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["try"]:  # `chipcast try ...` = `python -m chipcast.try_loop ...`
        from chipcast.try_loop import main as try_main

        return try_main(args[1:])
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
        sp.add_argument(
            "--source-run",
            default=None,
            help="settled 4090 run that wave_scaling and eff_transfer start from "
            "(default: the newest settled one)",
        )
        if name == "predict":
            sp.add_argument("--version", default="dryrun")
        else:
            sp.add_argument("--bar", type=Path, help="pre-registered bar, JSON (#63)")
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
    se = sub.add_parser(
        "schema-export",
        help="print or write the JSON Schema of a measurement line and a workload",
    )
    se.add_argument("--out", type=Path, default=None, metavar="DIR")
    se.set_defaults(fn=cmd_schema_export)
    cr = sub.add_parser(
        "check-run",
        help="check a measurement JSONL against a freeze (read only, writes nothing)",
    )
    cr.add_argument("--file", type=Path, required=True)
    cr.add_argument("--freeze-id", required=True)
    cr.set_defaults(fn=cmd_check_run)
    os_ = sub.add_parser(
        "ots-stamp",
        help="add the OpenTimestamps proof to a stored manifest that has none (freeze logged a failure)",
    )
    os_.add_argument("--freeze-id", required=True)
    os_.set_defaults(fn=cmd_ots_stamp)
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

    vf = sub.add_parser(
        "verify",
        help="run gates/check_ledger.py on a ledger checkout (default .ledger)",
    )
    vf.add_argument("--root", type=Path, default=None)
    vf.add_argument(
        "--prev", default=None, help="previous head, a git ref in the checkout"
    )
    vf.add_argument(
        "--ots-verify", action="store_true", help="needs `ots` and the network"
    )
    vf.set_defaults(fn=cmd_verify)
    rt = sub.add_parser(
        "readme-table",
        help="check (or --write) the README results table against the ledger report it names",
    )
    rt.add_argument(
        "--write", action="store_true", help="rewrite the table from the report"
    )
    rt.add_argument("--readme", type=Path, default=None)
    rt.add_argument(
        "--ledger-ref",
        default=None,
        help="git ref to read reports from (default: the commit the README names)",
    )
    rt.set_defaults(fn=cmd_readme_table)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "card" and args.card_cmd == "lint":
            files = args.files or sorted(args.cards_dir.glob("*.yaml"))
            return card_lint(files)
        if args.cmd == "card" and args.card_cmd == "update":
            return cmd_card_update(args)
        if getattr(args, "fn", None):
            return args.fn(args)
        return 2
    except Exception as e:
        if not isinstance(e, _expected_errors()):
            raise  # a bug keeps its traceback
        print(f"error: {_reason(e)}", file=sys.stderr)
        return 1


def _expected_errors() -> tuple[type[BaseException], ...]:
    from chipcast.freeze import FreezeError
    from chipcast.ledger import LedgerError
    from chipcast.loop import LoopError
    from chipcast.readme_table import ReadmeTableError
    from chipcast.settle import SettleError
    from chipcast.witness import WitnessError

    return (
        OSError,  # a missing or unreadable file
        ValidationError,
        yaml.YAMLError,
        LoopError,
        LedgerError,
        FreezeError,
        SettleError,
        WitnessError,
        ReadmeTableError,
    )


def _reason(e: BaseException) -> str:
    """One line, no traceback. A missing card file names the likely cause."""
    if isinstance(e, FileNotFoundError):
        name = Path(str(e.filename or "?"))
        hint = (
            " (unknown chip? the cards are in cards/)"
            if name.parent.name == "cards"
            else ""
        )
        return f"cannot read {name}: no such file{hint}"
    if isinstance(e, OSError):
        return f"cannot use {e.filename or '?'}: {e.strerror or e}"
    return " ".join(str(e).split()) or type(e).__name__


if __name__ == "__main__":
    raise SystemExit(main())
