#!/usr/bin/env python3
"""Pre-launch checklist for a Modal run (issue #2). Run it right before `--launch --yes-spend`.

    uv run --frozen --with modal==1.6.3 python runners/preflight.py --chip h100_sxm \\
        --freeze-id F --run-id R --question "..." [--network] [--run-gates]

Every line prints PASS or FAIL with the reason; any FAIL ends with exit 1. It spends nothing and
changes nothing. It never prints a token: only that `~/.modal.toml` exists and which workspace
`modal profile current` names.

What it checks, in order:
 1. `modal` imports and is the pinned client (`MODAL_CLIENT_PIN`).
 2. `~/.modal.toml` exists and `modal profile current` answers.
 3. The working tree is clean and HEAD is on origin/main.
 4. `config/budget.yaml`, `config/chips.yaml` and `config/spend_ok.txt` equal HEAD.
 5. The route is `H100!` (a plain `H100` may become an H200) and the image pins are complete: every
    third-party module the pickled function can import in the container is in the image.
 6. The function body serializes with this Python (the container runs the same minor version).
 7. The freeze is on origin/ledger and the launch gate passes (`runner_gate check`).
 8. The spend gate passes with the question and the estimate fits every cap (`spend.check`).
 9. `ots` is installed (the host stamp starts an OpenTimestamps proof).
10. `--network`: the sigstore smoke test (`pytest -m network tests/test_witness_network.py`).
11. `--run-gates`: `make gate-build` on this tree (slow, about 5 minutes).
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chipcast.runner_gate import (
    IMAGE_PIP_PINS,
    MODAL_CLIENT_PIN,
    GateError,
    check_launch,
    load_routes,
)

# top-level import name -> pip package that provides it. `cryptography` comes with
# rfc3161-client (a dependency of it), so it counts as installed through that pin.
PIP_NAME = {
    "yaml": "pyyaml",
    "pydantic": "pydantic",
    "rfc3161_client": "rfc3161-client",
    "cryptography": "rfc3161-client",
}
ENTRY_MODULES = ("chipcast.runner_gate", "chipcast.witness")
IMAGE_PYTHON = (3, 12)

Result = tuple[bool, str]


def container_third_party_imports(src: Path, entries: tuple[str, ...]) -> set[str]:
    """Top-level names of every non-stdlib module that `entries` reach through `chipcast.*`
    imports (static, by AST). Lazy imports inside a function count too."""
    std = set(sys.stdlib_module_names)
    seen: set[str] = set()
    third: set[str] = set()

    def visit(mod: str) -> None:
        if mod in seen:
            return
        seen.add(mod)
        parts = mod.split(".")
        f = src.joinpath(*parts).with_suffix(".py")
        if not f.exists():
            f = src.joinpath(*parts, "__init__.py")
            if not f.exists():
                return  # a name imported from a module, not a module
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                names = [n.module] + [f"{n.module}.{a.name}" for a in n.names]
            for nm in names:
                top = nm.split(".")[0]
                if top == "chipcast":
                    visit(nm)
                elif top not in std:
                    third.add(top)

    for e in entries:
        visit(e)
    return third


def missing_image_packages(
    src: Path, pins: tuple[str, ...] = IMAGE_PIP_PINS
) -> list[str]:
    """Third-party imports reachable in the container that no image pin provides."""
    have = {p.split("==")[0] for p in pins}
    out = []
    for top in sorted(container_third_party_imports(src, ENTRY_MODULES)):
        pip = PIP_NAME.get(top)
        if pip is None or pip not in have:
            out.append(top)
    return out


def check_modal_import() -> Result:
    try:
        import modal
    except ImportError as e:
        return (
            False,
            f"`modal` does not import ({e}); run with `uv run --with modal=={MODAL_CLIENT_PIN}`",
        )
    got = getattr(modal, "__version__", "?")
    if got != MODAL_CLIENT_PIN:
        return False, f"modal is {got}, the pin is {MODAL_CLIENT_PIN}"
    return True, f"modal {got}"


def check_modal_profile(home: Path | None = None) -> Result:
    toml = (home or Path.home()) / ".modal.toml"
    if not toml.is_file():
        return (
            False,
            "~/.modal.toml is missing (do not run `modal token new` from an agent)",
        )
    try:
        p = subprocess.run(
            ["modal", "profile", "current"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"`modal profile current` failed: {e}"
    if p.returncode != 0 or not p.stdout.strip():
        return False, f"`modal profile current` exited {p.returncode}"
    return True, f"~/.modal.toml exists; workspace {p.stdout.strip().splitlines()[0]}"


def check_tree_clean() -> Result:
    from chipcast.loop import LoopError, code_version

    try:
        return True, f"clean, HEAD {code_version(ROOT)} is on origin/main"
    except LoopError as e:
        return False, str(e)


def check_config_at_head() -> Result:
    from chipcast.spend import uncommitted_config

    off = uncommitted_config(ROOT)
    if off:
        return False, "not at HEAD unchanged: " + ", ".join(off)
    return True, "budget, chips and ok file equal HEAD"


def check_route_and_image(chip: str) -> Result:
    routes = load_routes(ROOT / "config" / "chips.yaml")
    route = routes.get(chip)
    if route is None or route.provider != "modal":
        return False, f"{chip} has no Modal route"
    if chip == "h100_sxm" and route.modal_gpu != "H100!":
        return False, f"modal_gpu is {route.modal_gpu!r}; only 'H100!' is allowed"
    missing = missing_image_packages(ROOT / "src")
    if missing:
        return False, f"the container imports {missing} but the image has no pin for it"
    return True, f"gpu {route.modal_gpu}; image pins {', '.join(IMAGE_PIP_PINS)}"


def check_function_serializes(chip: str) -> Result:
    if sys.version_info[:2] != IMAGE_PYTHON:
        return (
            False,
            f"this Python is {sys.version_info[:2]}, the image runs {IMAGE_PYTHON}",
        )
    try:
        import importlib.util

        import modal._serialization as ser  # type: ignore[import-not-found]

        spec = importlib.util.spec_from_file_location(
            "modal_app_preflight", ROOT / "runners" / "modal_app.py"
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        routes = load_routes(ROOT / "config" / "chips.yaml")
        _app, fns = mod.build_app(routes, "chipcast-preflight")
        blob = ser.serialize(fns[chip]._raw_f_)
    except Exception as e:  # noqa: BLE001 - any failure here is a FAIL line, not a crash
        return False, f"{type(e).__name__}: {e}"
    return (
        True,
        f"function pickles ({len(blob)} bytes), Python {sys.version_info[0]}.{sys.version_info[1]}",
    )


def check_freeze(chip: str, freeze_id: str) -> Result:
    from chipcast.ledger import Ledger

    try:
        g = check_launch(Ledger.open(ROOT), freeze_id, chip)
    except GateError as e:
        return False, str(e)
    return (
        True,
        f"{freeze_id} verified, app name {g.app_name}, t_freeze_tsa {g.t_freeze_tsa}",
    )


def check_spend(chip: str, freeze_id: str, run_id: str, question: str) -> Result:
    from chipcast.ledger import Ledger
    from chipcast.spend import (
        RunRequest,
        SpendRefused,
        check,
        load_budget,
        owner_approved,
        require_chip_in_question,
    )

    routes = load_routes(ROOT / "config" / "chips.yaml")
    route = routes[chip]
    budget = load_budget(ROOT / "config" / "budget.yaml")
    req = RunRequest(run_id, freeze_id, chip, question, 1200.0)
    try:
        require_chip_in_question(req, route)
        est = check(
            Ledger.open(ROOT),
            req,
            route,
            budget,
            dt.datetime.now(dt.UTC),
            owner_ok=owner_approved(ROOT, run_id),
        )
    except SpendRefused as e:
        return False, str(e)
    return (
        True,
        f"estimate ${est:.2f} fits every cap (v0.1 cap ${budget.v0_1_cap_usd:.2f})",
    )


def check_ots() -> Result:
    path = shutil.which("ots")
    return (True, f"ots at {path}") if path else (False, "`ots` is not installed")


def check_network_smoke() -> Result:
    p = subprocess.run(
        [
            "uv",
            "run",
            "--frozen",
            "pytest",
            "-q",
            "-m",
            "network",
            "tests/test_witness_network.py",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    tail = (p.stdout.strip().splitlines() or ["no output"])[-1]
    return p.returncode == 0, tail


def check_gates() -> Result:
    p = subprocess.run(
        ["make", "gate-build"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    tail = (p.stdout.strip().splitlines() or ["no output"])[-1]
    return p.returncode == 0, tail


def run_checks(args: argparse.Namespace) -> list[tuple[str, Result]]:
    plan: list[tuple[str, Callable[[], Result]]] = [
        ("modal import", check_modal_import),
        ("modal profile", check_modal_profile),
        ("tree clean", check_tree_clean),
        ("config at HEAD", check_config_at_head),
        ("route and image", lambda: check_route_and_image(args.chip)),
        ("function pickles", lambda: check_function_serializes(args.chip)),
        ("freeze", lambda: check_freeze(args.chip, args.freeze_id)),
        (
            "spend gate",
            lambda: check_spend(args.chip, args.freeze_id, args.run_id, args.question),
        ),
        ("ots installed", check_ots),
    ]
    if args.network:
        plan.append(("sigstore smoke test", check_network_smoke))
    if args.run_gates:
        plan.append(("make gate-build", check_gates))
    out = []
    for name, fn in plan:
        try:
            res = fn()
        except Exception as e:  # noqa: BLE001 - one broken check must not hide the others
            res = (False, f"{type(e).__name__}: {e}")
        out.append((name, res))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--chip", required=True)
    ap.add_argument("--freeze-id", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--question", required=True)
    ap.add_argument(
        "--network", action="store_true", help="run the sigstore smoke test"
    )
    ap.add_argument("--run-gates", action="store_true", help="run `make gate-build`")
    args = ap.parse_args(argv)
    results = run_checks(args)
    for name, (ok, detail) in results:
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
    bad = [n for n, (ok, _) in results if not ok]
    print(f"{len(results) - len(bad)} of {len(results)} checks pass")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
