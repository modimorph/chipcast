"""Launch gate and pure helpers for the runners (v2 S8, v3 S8).

`check_launch` is what a runner calls before it starts anything:
the freeze token must verify and the manifest must be on `origin/ledger`
(`freeze.assert_frozen`). It also returns the values the runner needs: the ledger commit
of the freeze (`freeze_sha`) and the Modal app name bound to the manifest.

The Modal side cannot be tested without a rented GPU, so the logic that can be tested
lives here: the plan, the container preflight and the app name.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from chipcast.freeze import FreezeError, assert_frozen
from chipcast.ledger import Ledger
from chipcast.schema import sha256_hex
from chipcast.witness import app_name_for_manifest

CONTAINER_TIMEOUT_S = 1200  # v2 S8: `timeout=1200`
# Pinned to the torch of the 4090 (`~/plan40-sglang`, probe of 17 Nov 2026): same torch and
# cuBLAS on every chip removes a confound (v2 section 4.1).
TORCH_PIN = "2.14.1"
TORCH_INDEX_URL = "https://download.pytorch.org/whl/cu130"
PYYAML_PIN = "6.0.3"
RFC3161_PIN = "1.0.9"
# `chipcast.runner_gate` (imported by the pickled Modal function) pulls in `chipcast.schema`, which
# needs pydantic. The image had no pydantic: the function could not even be loaded (issue #2).
PYDANTIC_PIN = "2.14.2"
# The pip packages of the Modal image besides torch. One list: `build_app` installs it and the
# plan prints it. A test checks that every third-party import the container reaches is in it.
IMAGE_PIP_PINS = (
    f"pyyaml=={PYYAML_PIN}",
    f"rfc3161-client=={RFC3161_PIN}",
    f"pydantic=={PYDANTIC_PIN}",
)
# The `modal` client is not a project dependency. It runs through `uv run --with` (issue #2,
# decided 20 Nov 2026): the newest release at least 14 days old that day (1.6.3, 27 Oct 2026;
# 1.6.4 came out on 12 Nov).
MODAL_CLIENT_PIN = "1.6.3"
MODAL_LIST_FIELDS = {
    "id_key": "app_id",
    "start_key": "created_at",
    "name_key": "description",
    "command": "modal app list --json",
}


# Provider strings a chip route may use. Only OWN_PROVIDERS cost nothing; every other value is
# rented (review S9 P1-5). v2 section 5.4 names the rented ones.
OWN_PROVIDERS = frozenset({"pc4090"})
RENTED_PROVIDERS = frozenset(
    {"modal", "runpod", "vast", "lambda", "lium", "hyperstack", "jarvislabs"}
)


class GateError(Exception):
    pass


def validate_timeout(timeout_s: float) -> float:
    """The one timeout used for the spend estimate AND the Modal function (review S9 P1-6).

    Above CONTAINER_TIMEOUT_S the estimate would be a lie about the cap; at or below 0 it is
    meaningless. The caller passes this same value to the estimate and to `build_app`.
    """
    if not 0 < timeout_s <= CONTAINER_TIMEOUT_S:
        raise GateError(
            f"timeout {timeout_s:g} s is outside (0, {CONTAINER_TIMEOUT_S}] s"
        )
    return float(timeout_s)


@dataclass(frozen=True)
class ChipRoute:
    chip: str
    provider: str
    arch: str
    price_per_hour_usd: float
    modal_gpu: str | None = None
    expect_device: str | None = None


def load_routes(path: Path) -> dict[str, ChipRoute]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))["chips"]
    for chip, d in raw.items():
        prov = d["provider"]
        if prov not in OWN_PROVIDERS | RENTED_PROVIDERS:
            raise ValueError(
                f"{chip}: unknown provider {prov!r} (known: "
                f"{sorted(OWN_PROVIDERS | RENTED_PROVIDERS)}); spelling matters"
            )
        if prov in RENTED_PROVIDERS and not float(d["price_per_hour_usd"]) > 0:
            raise ValueError(f"{chip}: a rented provider needs a price above 0")
    return {
        chip: ChipRoute(
            chip=chip,
            provider=d["provider"],
            arch=d["arch"],
            price_per_hour_usd=float(d["price_per_hour_usd"]),
            modal_gpu=d.get("modal_gpu"),
            expect_device=d.get("expect_device"),
        )
        for chip, d in raw.items()
    }


@dataclass(frozen=True)
class GateResult:
    freeze_id: str
    chip: str
    t_freeze_tsa: str
    freeze_sha: str  # ledger commit that holds the manifest
    manifest_sha256: str
    app_name: str  # `chipcast-<16 hex of manifest_sha256>`


def check_launch(led: Ledger, freeze_id: str, chip: str) -> GateResult:
    """Refuse (GateError) unless `freeze_id` is a verified freeze of `chip` on origin/ledger."""
    parts = freeze_id.split(".")
    if len(parts) != 3 or parts[1] != chip:
        raise GateError(f"freeze {freeze_id} is not a freeze of chip {chip}")
    led.fetch()
    try:
        t = assert_frozen(led, freeze_id)
    except FreezeError as e:
        raise GateError(str(e)) from e
    rel = f"ledger/manifests/{freeze_id}.json"
    commit = led.commit_for_path(rel)
    if commit is None:
        raise GateError(f"{freeze_id}: manifest commit not found")
    msha = sha256_hex(led.path(*rel.split("/")).read_bytes())
    return GateResult(
        freeze_id=freeze_id,
        chip=chip,
        t_freeze_tsa=t.strftime("%Y-%m-%dT%H:%M:%SZ"),
        freeze_sha=commit,
        manifest_sha256=msha,
        app_name=app_name_for_manifest(msha),
    )


def container_preflight(
    arch_list: list[str], device_name: str, route: ChipRoute, freeze_sha: str
) -> None:
    """Checks the Modal function runs first, inside the container. Raises GateError."""
    if not freeze_sha or len(freeze_sha) < 7:
        raise GateError("the function refuses to start without freeze_sha")
    if route.arch not in arch_list:
        raise GateError(f"{route.arch} is not in torch's arch list {arch_list}")
    if route.expect_device and route.expect_device not in device_name:
        raise GateError(
            f"asked for {route.expect_device}, got device {device_name!r} "
            "(an H100 request may be upgraded to an H200 unless the string is 'H100!')"
        )


def modal_plan(
    route: ChipRoute,
    app_name: str,
    freeze_id: str,
    run_id: str,
    timeout_s: float = CONTAINER_TIMEOUT_S,
) -> dict[str, Any]:
    """What a Modal launch would do. Printed by `--dry-run`; nothing is contacted."""
    return {
        "chip": route.chip,
        "freeze_id": freeze_id,
        "run_id": run_id,
        "app_name": app_name,
        "gpu": route.modal_gpu,
        "timeout_s": validate_timeout(timeout_s),
        "image": {
            "base": "debian_slim, python 3.12",
            "pip": [
                f"torch=={TORCH_PIN}+cu130 from {TORCH_INDEX_URL} (a 2.14.1+cu130 cp312 manylinux x86_64 wheel exists there, listed 17 Nov 2026)",
                *IMAGE_PIP_PINS,
            ],
            "local": [
                "bench/",
                "suites/v0.yaml",
                f"cards/{route.chip}.yaml",
                "src/chipcast (witness only is imported)",
            ],
        },
        "container_checks": [
            "freeze_sha given",
            f"{route.arch} in torch.cuda.get_arch_list()",
            f"device name contains {route.expect_device!r}",
        ],
        "provider_time_field": {
            **MODAL_LIST_FIELDS,
            "reads": (
                f"`{MODAL_LIST_FIELDS['command']}` -> entry whose "
                f"`{MODAL_LIST_FIELDS['id_key']}` is the app id -> `{MODAL_LIST_FIELDS['start_key']}` "
                "(server-side creation time, seconds, with zone offset)"
            ),
            "binding": (
                f"entry `{MODAL_LIST_FIELDS['name_key']}` must carry {app_name!r} "
                "(settle refuses the order check otherwise)"
            ),
        },
        "modal_client": f"modal=={MODAL_CLIENT_PIN} (uv run --with; not a project dependency)",
        "self_stamp": "the function stamps its own measurement file (tsa_stamp) before it returns",
        "witness_fallback": "if no provider time can be read, settle uses order_witness=self and the record fails go-bar item 1",
    }


def _cmd_check(args: argparse.Namespace) -> int:
    led = Ledger.open(Path(args.repo))
    try:
        res = check_launch(led, args.freeze_id, args.chip)
    except GateError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(res), sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="chipcast.runner_gate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="verify a freeze before a run; prints JSON")
    c.add_argument("--repo", default=".")
    c.add_argument("--freeze-id", required=True)
    c.add_argument("--chip", required=True)
    c.set_defaults(fn=_cmd_check)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
