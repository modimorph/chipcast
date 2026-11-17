"""A throwaway git repo for the gate tests: a base commit tagged `base`, then edits on top."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gates"))
sys.path.insert(0, str(ROOT / "src"))

from _common import AUTHOR_EMAIL, AUTHOR_NAME, Ctx


def sh(cwd: Path, *args: str, env: dict | None = None) -> str:
    import os

    p = subprocess.run(
        list(args),
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    return p.stdout


class GateRepo:
    """`files` become the base commit (tag `base`). `origin` is a bare repo without a v0.1.0 tag."""

    def __init__(self, files: dict[str, str]) -> None:
        base = Path(tempfile.mkdtemp(prefix="chipcast-gate-"))
        self.root = base / "repo"
        self.remote = base / "remote.git"
        self.root.mkdir()
        self.remote.mkdir()
        sh(self.remote, "git", "init", "-q", "--bare", "-b", "main")
        sh(self.root, "git", "init", "-q", "-b", "main")
        sh(self.root, "git", "config", "user.name", AUTHOR_NAME)
        sh(self.root, "git", "config", "user.email", AUTHOR_EMAIL)
        sh(self.root, "git", "remote", "add", "origin", str(self.remote))
        self.write(
            "gates/protected_paths.txt",
            (ROOT / "gates" / "protected_paths.txt").read_text(),
        )
        for p, t in files.items():
            self.write(p, t)
        self.commit("base")
        sh(self.root, "git", "tag", "base")

    def write(self, rel: str, text: str) -> None:
        f = self.root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")

    def commit(self, msg: str, env: dict | None = None) -> None:
        sh(self.root, "git", "add", "-A")
        sh(self.root, "git", "commit", "-q", "--no-verify", "-m", msg, env=env)

    def tag_release_on_origin(self) -> None:
        sh(self.root, "git", "tag", "v0.1.0")
        sh(self.root, "git", "push", "-q", "origin", "v0.1.0")

    def ctx(self, **kw) -> Ctx:
        return Ctx(root=self.root, base="base", **kw)
