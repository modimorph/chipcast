"""Suite h2d1: host-to-device copies (kind `copy_h2d`), pinned and pageable, 1 MiB to 1 GiB (issue #83 part C).

Regenerate: `uv run --frozen python -m chipcast.h2d_suite suites/h2d1.yaml`.
"""

from __future__ import annotations

import sys
from pathlib import Path

from chipcast.schema import Workload
from chipcast.workloads import MIB, render_v1

H2D_SUITE = "h2d1"
H2D_SIZES_MIB = tuple(2**i for i in range(11))
H2D_MODES = (("pinned", 1), ("pageable", 0))


def h2d_id(mode: str, mib: int) -> str:
    return f"{H2D_SUITE}.copy_h2d.{mode}.{mib}MiB"


def h2d1_workloads() -> list[Workload]:
    return [
        Workload.model_validate(
            {"workload_id": h2d_id(mode, mib), "suite": H2D_SUITE, "kind": "copy_h2d", "class": "transferable",
             "dtype": None, "params": {"bytes": mib * MIB, "pinned": pinned, "family": f"copy_h2d.{mode}"}}
        )
        for mode, pinned in H2D_MODES
        for mib in H2D_SIZES_MIB
    ]  # fmt: skip


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("suites/h2d1.yaml")
    target.write_text(render_v1(H2D_SUITE, h2d1_workloads()), encoding="utf-8")
    print(f"wrote {target} ({len(h2d1_workloads())} workloads)")
