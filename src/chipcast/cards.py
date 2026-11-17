"""Load hardware cards from `cards/<chip>.yaml` (schema `Card`)."""

from __future__ import annotations

from pathlib import Path

import yaml

from chipcast.schema import Card, sha256_hex


def load_card(path: Path) -> Card:
    return Card.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def card_ref(path: Path, repo_root: Path | None = None) -> str:
    """`cards/<chip>.yaml@<first 12 hex of the file's sha256>` (what `inputs.src_card` stores)."""
    rel = path.relative_to(repo_root) if repo_root else Path("cards") / path.name
    return f"{rel.as_posix()}@{sha256_hex(path.read_bytes())[:12]}"
