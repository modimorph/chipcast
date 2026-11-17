"""Device-to-device copy (v2 S4.4): 64 MiB, 256 MiB, 1 GiB. Time per call in ms."""

from __future__ import annotations

from typing import Any

from common import Bench


def build(w: dict[str, Any]) -> Bench:
    import torch

    n = int(w["params"]["bytes"])
    src = torch.empty(n, dtype=torch.uint8, device="cuda")
    dst = torch.empty(n, dtype=torch.uint8, device="cuda")
    src.fill_(1)
    return Bench(lambda: dst.copy_(src))
