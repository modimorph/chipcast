"""Host profiles `hosts/<host>.yaml` (schema `chipcast.host/v1`): the measured host link of one machine, apart from the chip card (issue #83)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field

from chipcast.schema import DateStr, Sha256Hex, _Strict, sha256_hex

HOST_SCHEMA = "chipcast.host/v1"
Positive = Field(gt=0)


class LinkRates(_Strict):
    pinned: float = Positive
    pageable: float = Positive


class HostProvenance(_Strict):
    run_id: str
    raw_sha256: Sha256Hex
    raw_path: str
    date: DateStr
    method: str
    note: str | None = None


class Host(_Strict):
    schema_: Literal["chipcast.host/v1"] = Field(default=HOST_SCHEMA, alias="schema")
    host: str
    chip: str
    lane: Literal["linux-wsl", "windows", "linux"]
    link_gen: int = Field(ge=1, le=7)
    link_width: Literal[1, 2, 4, 8, 16]
    h2d_gb_s: LinkRates
    d2h_gb_s: LinkRates
    provenance: HostProvenance


def load_host(path: Path) -> Host:
    host = Host.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if host.host != path.stem:
        raise ValueError(
            f"host {host.host!r} does not match the file name {path.stem!r}"
        )
    return host


def host_for_chip(repo: Path, chip: str) -> tuple[Host, str] | None:
    found = [
        (h, p)
        for p in sorted((repo / "hosts").glob("*.yaml"))
        if (h := load_host(p)).chip == chip
    ]
    if len(found) > 1:
        raise ValueError(f"{len(found)} host profiles name chip {chip!r}; keep one")
    if not found:
        return None
    host, path = found[0]
    return host, f"hosts/{path.name}@{sha256_hex(path.read_bytes())[:12]}"
