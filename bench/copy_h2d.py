"""Host-to-device copy (issue #83): pinned or pageable host bytes into a device buffer, one direction. Time per call in ms."""

from __future__ import annotations

from typing import Any

from common import Bench, Skip


def build(w: dict[str, Any]) -> Bench:
    import torch

    if not torch.cuda.is_available():
        raise Skip("copy_h2d: no CUDA device in this torch build")
    n, pinned = int(w["params"]["bytes"]), bool(int(w["params"]["pinned"]))
    try:
        src = torch.empty(n, dtype=torch.uint8, pin_memory=pinned)
    except RuntimeError as e:
        raise Skip(
            f"copy_h2d: host allocation of {n} bytes (pinned={pinned}) failed: {e}"
        ) from e
    if pinned and not src.is_pinned():
        raise Skip(f"copy_h2d: {n} host bytes were not pinned")
    src.fill_(1)
    dst = torch.empty(n, dtype=torch.uint8, device="cuda")
    return Bench(lambda: dst.copy_(src, non_blocking=True))
