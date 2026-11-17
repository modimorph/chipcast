#!/usr/bin/env python3
"""Modal runner for chipcast (v2 S8 + v3 S8). One function per target GPU.

    uv run python runners/modal_app.py --dry-run --chip h100_sxm [--freeze-id F --repo .]
        Prints the plan and the provider-time field that settle will read. It contacts
        nothing: no Modal call, no image build, no spend.

    uv run python runners/modal_app.py --launch ...
        Needs the freeze gate AND the spend gate (S9). Until S9 wires the spend gate this
        refuses to start. v0.1 build steps S6-S9 never launch anything.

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


def build_app(routes: dict[str, ChipRoute], app_name: str):
    """Build the Modal app and one function per Modal chip. Imports `modal` (launch only)."""
    import modal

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
            timeout=CONTAINER_TIMEOUT_S,
            serialized=True,
            name=f"bench_{chip}",
        )(make(route))
    return app, fns


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--chip", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--launch", action="store_true")
    ap.add_argument("--freeze-id", default="")
    ap.add_argument("--run-id", default="<run-id>")
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--config", default=str(ROOT / "config" / "chips.yaml"))
    args = ap.parse_args(argv)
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

    # --launch: the spend gate (S9) is not wired yet, so a launch is refused.
    print(
        "REFUSED: the spend gate (S9) is not wired; v0.1 build steps never launch Modal",
        file=sys.stderr,
    )
    return 3


if __name__ == "__main__":
    sys.exit(main())
