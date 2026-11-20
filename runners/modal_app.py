#!/usr/bin/env python3
"""Modal runner for chipcast (v2 S8 + v3 S8). One function per target GPU.

    uv run python runners/modal_app.py --dry-run --chip h100_sxm [--freeze-id F --repo .]
        Prints the plan and the provider-time field that settle will read. It contacts
        nothing: no Modal call, no image build, no spend.

    uv run python runners/modal_app.py --launch --freeze-id F --question "..." [--yes-spend]
        Needs the freeze gate, then the spend gate (`spend.check`: question, caps, v0.1 cap).
        Without `--yes-spend` it stops after the checks and prints the estimate. With it, it
        appends the run to `ledger/runs.jsonl`, launches and stores the measurement. The run
        stays open and counts at its estimate (an upper bound: the Modal function timeout is
        the timeout the estimate used). `--close-run RUN_ID --billed-usd X` books the real bill. UNTESTED against Modal (no spend in build steps S6-S9). `modal`
        is not a project dependency: S15 decides how to run it (for example
        `uv run --with modal==<version>`).

Design:
- The Modal app is named `chipcast-<first 16 hex of the manifest sha256>` (review P1-1 b).
  `settle` reads the app's `created_at` from `modal app list --json` and refuses the order
  check unless the app's `description` (its name) carries that hash.
- The image pins the torch of the 4090 (same torch and cuBLAS on every chip).
- Each function checks first, inside the container: freeze_sha given, the card's arch is in
  `torch.cuda.get_arch_list()`, the device name is the one asked for (`H100!` stops an
  H100 -> H200 upgrade, and the name check catches it anyway).
- The function stamps its own measurement file (`tsa_stamp`) before it returns, so
  `t_end_tsa` comes from inside the provider's machine. It proves the file existed by then,
  not that the numbers came from this job (R13 stays).
- The module is importable without `modal` (the dry run needs none): Modal objects are
  built only in `build_app`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chipcast.runner_gate import (
    CONTAINER_TIMEOUT_S,
    OWN_PROVIDERS,
    PYYAML_PIN,
    RFC3161_PIN,
    TORCH_INDEX_URL,
    TORCH_PIN,
    ChipRoute,
    GateError,
    check_launch,
    container_preflight,
    load_routes,
    modal_plan,
    validate_timeout,
)


def run_bench_in_container(payload: dict, route: ChipRoute) -> dict:
    """Body of every Modal function. Runs INSIDE the container (torch and the bench exist there)."""
    import base64
    import contextlib
    import io

    import torch

    container_preflight(
        list(torch.cuda.get_arch_list()),
        torch.cuda.get_device_name(0),
        route,
        payload["freeze_sha"],
    )
    sys.path.insert(0, "/work/bench")
    import run_suite  # type: ignore[import-not-found]

    out, err = io.StringIO(), io.StringIO()
    argv = [
        "--suite",
        "/work/suites/v0.yaml",
        "--chip",
        route.chip,
        "--card",
        f"/work/cards/{route.chip}.yaml",
        "--provider",
        "modal",
        "--run-id",
        payload["run_id"],
        "--freeze-id",
        payload["freeze_id"],
        "--freeze-sha",
        payload["freeze_sha"],
        "--job-id",
        payload["app_id"],  # the app id, as `modal app list --json` shows it
        "--api",
        "modal app list --json",
    ]
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = run_suite.main(argv)
    jsonl = out.getvalue().encode("utf-8")

    from chipcast.witness import RealNet, tsa_stamp

    path = Path("/tmp") / f"{payload['run_id']}.jsonl"
    path.write_bytes(jsonl)
    tsr = tsa_stamp(RealNet(), path)  # stamped here, inside the provider's machine
    return {
        "rc": rc,
        "jsonl_b64": base64.b64encode(jsonl).decode(),
        "tsr_b64": base64.b64encode(tsr.read_bytes()).decode(),
        "stderr": err.getvalue(),
    }


def build_app(
    routes: dict[str, ChipRoute],
    app_name: str,
    timeout_s: float = CONTAINER_TIMEOUT_S,
):
    """Build the Modal app and one function per Modal chip. Imports `modal` (launch only).

    `timeout_s` is the same number the spend gate used for its estimate (review S9 P1-6).
    """
    import modal

    timeout_s = validate_timeout(timeout_s)

    image = (
        modal.Image.debian_slim(python_version="3.12")
        .pip_install(f"torch=={TORCH_PIN}+cu130", index_url=TORCH_INDEX_URL)
        .pip_install(f"pyyaml=={PYYAML_PIN}", f"rfc3161-client=={RFC3161_PIN}")
        .add_local_dir(str(ROOT / "bench"), "/work/bench")
        .add_local_dir(str(ROOT / "suites"), "/work/suites")
        .add_local_dir(str(ROOT / "cards"), "/work/cards")
        .add_local_python_source("chipcast")
    )
    app = modal.App(app_name)  # `description` in `modal app list` = this name
    fns = {}
    for chip, route in routes.items():
        if route.provider != "modal":
            continue

        def make(route: ChipRoute):
            def bench(payload: dict) -> dict:
                return run_bench_in_container(payload, route)

            bench.__name__ = f"bench_{route.chip}"
            bench.__qualname__ = bench.__name__
            return bench

        fns[chip] = app.function(
            image=image,
            gpu=route.modal_gpu,
            timeout=int(timeout_s),
            serialized=True,
            name=f"bench_{chip}",
        )(make(route))
    return app, fns


def launch(args, route, routes, gate) -> int:
    """Spend gate, then (only with --yes-spend) the real launch. Not exercised in tests."""
    import base64
    import datetime as dt

    from chipcast.ledger import Ledger
    from chipcast.spend import (
        RunRequest,
        SpendRefused,
        authorize,
        check,
        load_budget,
        owner_approved,
        require_chip_in_question,
        uncommitted_config,
    )

    try:
        timeout_s = validate_timeout(args.timeout_s)
    except GateError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    led = Ledger.open(Path(args.repo))
    budget = load_budget(ROOT / "config" / "budget.yaml")
    now = dt.datetime.now(dt.UTC)
    run_id = args.run_id or f"run-{now:%Y%m%dT%H%M%S}"
    req = RunRequest(run_id, gate.freeze_id, route.chip, args.question, timeout_s)
    # The 80% alert is lifted only by the owner's file `config/spend_ok.txt` (a line with this run
    # id), never by a flag the caller passes (issue #7, review S9 P2-11).
    owner_ok = owner_approved(ROOT, run_id)
    if (ROOT / "config" / "spend_ok.txt").exists() and not owner_ok:
        print(
            "note: config/spend_ok.txt does not approve this run: it must be committed at HEAD "
            "unchanged and list the run id",
            file=sys.stderr,
        )
    if getattr(args, "owner_ok", False) and not owner_ok:
        print(
            "note: --owner-ok does not lift the 80% stop; the owner lists the run id in "
            "config/spend_ok.txt",
            file=sys.stderr,
        )
    try:
        if route.provider not in OWN_PROVIDERS:
            require_chip_in_question(req, route)
        est = check(led, req, route, budget, now, owner_ok=owner_ok)
    except SpendRefused as e:
        print(f"REFUSED by the spend gate: {e}", file=sys.stderr)
        return 3
    print(
        f"checks passed: estimate ${est:.2f} for {run_id} on {route.chip}; app {gate.app_name}"
    )
    if not args.yes_spend:
        print("not launched: add --yes-spend to start (this spends money)")
        return 0
    # `modal` must import BEFORE the run is booked: a run booked and then abandoned would stay
    # open at its estimate and count against the $5 cap until closed by hand (issue #33).
    try:
        import modal
    except ImportError:
        print(
            "REFUSED: `modal` is not importable here (not a project dependency); nothing was "
            "booked. Run with `uv run --with modal==<version> ...`",
            file=sys.stderr,
        )
        return 4
    # The caps, prices and approvals must be the committed ones, read from this repo, with the
    # default chips file (review P1-2): an uncommitted edit of a config file widens nothing.
    off = uncommitted_config(ROOT)
    if off:
        print(
            "REFUSED: not committed at HEAD unchanged: "
            + ", ".join(off)
            + ". A launch reads the committed caps, prices and approvals only.",
            file=sys.stderr,
        )
        return 3
    cfg = getattr(args, "config", None)
    if Path(args.repo).resolve() != ROOT.resolve() or (
        cfg and Path(cfg).resolve() != (ROOT / "config" / "chips.yaml").resolve()
    ):
        print(
            "REFUSED: a launch uses this repo's ledger and config/chips.yaml; "
            "--repo and --config must be the defaults",
            file=sys.stderr,
        )
        return 3
    authorize(led, req, route, budget, now, owner_ok=owner_ok)
    led.commit_and_push(f"runs: {run_id} ({route.chip})")
    app, fns = build_app(routes, gate.app_name, timeout_s)
    with modal.enable_output(), app.run():
        res = fns[route.chip].remote(
            {
                "run_id": run_id,
                "freeze_id": gate.freeze_id,
                "freeze_sha": gate.freeze_sha,
                "app_id": app.app_id,
            }
        )
    led.store_measurement(
        route.chip,
        run_id,
        base64.b64decode(res["jsonl_b64"]),
        base64.b64decode(res["tsr_b64"]),
    )
    # The estimate is a reservation, not spend: the run stays open in runs.jsonl and counts at
    # its estimate (an upper bound, because the function timeout equals the estimated timeout)
    # until the real bill closes it with --close-run (review S9 P1-6).
    led.commit_and_push(f"measurement: {run_id} ({route.chip})")
    print(
        f"done: rc={res['rc']}; run {run_id} stays open at its estimate ${est:.2f}. "
        "Run settle immediately (the provider record must be fetched while the app is listed). "
        f"Close the run from the Modal bill: --close-run {run_id} --billed-usd <amount>"
    )
    return int(res["rc"])


def close_run(args) -> int:
    """Book the real provider bill for an open run (replaces the estimate)."""
    import datetime as dt

    from chipcast.ledger import Ledger
    from chipcast.spend import SpendRefused, record_spend

    if args.billed_usd is None:
        print(
            "REFUSED: --close-run needs --billed-usd (read the Modal bill)",
            file=sys.stderr,
        )
        return 2
    led = Ledger.open(Path(args.repo))
    try:
        record_spend(
            led,
            args.close_run,
            args.billed_usd,
            dt.datetime.now(dt.UTC),
            "provider bill (read by hand from the Modal dashboard)",
        )
    except SpendRefused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 3
    led.commit_and_push(f"spend: {args.close_run} billed")
    print(f"closed {args.close_run} at ${args.billed_usd:.2f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--chip", default="")
    ap.add_argument(
        "--close-run", default="", help="run id to close with the real bill"
    )
    ap.add_argument("--billed-usd", type=float, default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--launch", action="store_true")
    ap.add_argument("--freeze-id", default="")
    ap.add_argument("--run-id", default="")
    ap.add_argument(
        "--question", default="", help="why THIS chip is needed (4090 first)"
    )
    ap.add_argument("--timeout-s", type=float, default=CONTAINER_TIMEOUT_S)
    ap.add_argument(
        "--yes-spend", action="store_true", help="actually launch (spends money)"
    )
    ap.add_argument(
        "--owner-ok",
        action="store_true",
        help="no effect (kept so old calls get a clear note): the 80% stop is lifted only by "
        "a line with the run id in config/spend_ok.txt, written by the owner",
    )
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--config", default=str(ROOT / "config" / "chips.yaml"))
    args = ap.parse_args(argv)
    if args.close_run:
        return close_run(args)
    if not args.chip:
        ap.error("--chip is required")
    if args.dry_run == args.launch:
        ap.error("give exactly one of --dry-run and --launch")

    routes = load_routes(Path(args.config))
    route = routes.get(args.chip)
    if route is None or route.provider != "modal":
        print(f"{args.chip} has no Modal route in {args.config}", file=sys.stderr)
        return 2

    if args.freeze_id:
        from chipcast.ledger import Ledger

        try:
            gate = check_launch(Ledger.open(Path(args.repo)), args.freeze_id, args.chip)
        except GateError as e:
            print(f"REFUSED: {e}", file=sys.stderr)
            return 2
        app_name = gate.app_name
    else:
        if args.launch:
            print("REFUSED: a launch needs --freeze-id", file=sys.stderr)
            return 2
        app_name = "chipcast-<16 hex of the manifest sha256>"

    if args.dry_run:
        print(
            json.dumps(
                modal_plan(
                    route, app_name, args.freeze_id or "<freeze-id>", args.run_id
                ),
                indent=2,
                sort_keys=True,
            )
        )
        pf = modal_plan(route, app_name, "", "")["provider_time_field"]
        print(f"\nprovider-time field it will read: {pf['start_key']} ({pf['reads']})")
        return 0

    return launch(args, route, routes, gate)


if __name__ == "__main__":
    sys.exit(main())
