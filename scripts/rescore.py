#!/usr/bin/env python3
"""Re-score a published report from its pinned commits (issue #60). Read-only.

Archives the pinned `chipcast_commit` and the ledger before the report's first commit, scores
again, compares every numeric field except the sections named in the last line. Exit 0 EQUAL,
1 DIFFERENT, 2 cannot run, 3 OVERRIDDEN (`--chipcast-commit` is not the pinned commit; no
check of the pin). An old report with no pin uses `origin/main`: exit 0, line says EQUAL
UNPINNED, which certifies the numbers, not the input bytes.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from chipcast.report import ledger_inputs_sha256
from chipcast.schema import sha256_hex

SKIP_FIELDS = {"spend", "chipcast_commit", "scorer_sha256", "ledger_inputs_sha256"}
SKIP_FIELDS.add("preregistered_bars")  # issue #63: not a score; older reports lack it
PROSE = (".go_bar_item_1", ".residual")

RUNNER = """
import json, sys
from pathlib import Path
import chipcast
from chipcast.ledger import Ledger
from chipcast.report import build_report
code, ledger, title, chips = json.loads(sys.argv[1])
assert Path(chipcast.__file__).resolve().is_relative_to(Path(code).resolve()), chipcast.__file__
led = Ledger(Path(code))
led.root = Path(ledger)
print(json.dumps(build_report(led, title, supply_limited=chips)[1], sort_keys=True))
"""


class RescoreError(Exception): ...


def git(repo: Path, *args: str, raw: bool = False) -> Any:
    p = subprocess.run(["git", *args], cwd=repo, capture_output=True, check=False)
    if p.returncode != 0:
        raise RescoreError(f"git {' '.join(args)}: {p.stderr.decode().strip()}")
    return p.stdout if raw else p.stdout.decode().strip()


def unpack(repo: Path, ref: str, dest: Path) -> Path:
    dest.mkdir()
    tar = git(repo, "archive", "--format=tar", ref, raw=True)
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(dest, filter="data")
    return dest


def flatten(obj: Any, path: tuple = ()) -> dict[tuple, Any]:
    """Keys are tuples of path parts, so a dotted key cannot hide a nested one."""
    if isinstance(obj, (dict, list)):
        d = isinstance(obj, dict)
        out = {} if d else {(*path, "[]"): len(obj)}
        for k, v in obj.items() if d else enumerate(obj):
            if d and not path and k in SKIP_FIELDS:
                continue
            out.update(flatten(v, (*path, f".{k}" if d else f"[{k}]")))
        return out
    return {path: obj}


def fmt(path: tuple) -> str:
    return "".join(path).lstrip(".")


def same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return a == b


def diff(stored: dict[str, Any], new: dict[str, Any]) -> list[str]:
    a, b = flatten(stored), flatten(new)
    a.pop(PROSE, None), b.pop(PROSE, None)
    out = []
    for k in sorted(a.keys() | b.keys(), key=fmt):
        if k not in a or k not in b:
            out.append(f"{fmt(k)}: missing in {'re-score' if k in a else 'stored'}")
        elif not same(a[k], b[k]):
            out.append(f"{fmt(k)}: stored {a[k]!r} re-score {b[k]!r}")
    return out


def run_scorer(
    code: Path, ledger: Path, title: str, chips: list[str]
) -> dict[str, Any]:
    args = json.dumps([str(code), str(ledger), title, chips])
    p = subprocess.run(
        [sys.executable, "-c", RUNNER, args],
        cwd=code,
        env={**os.environ, "PYTHONPATH": str(code / "src")},
        capture_output=True,
        text=True,
        check=False,
    )
    if p.returncode != 0:
        raise RescoreError(f"the pinned scorer failed:\n{p.stderr.strip()[-1500:]}")
    return json.loads(p.stdout)


def rescore(
    repo: Path, name: str, ledger_ref: str, commit_arg: str | None
) -> tuple[int, list[str]]:
    rel = f"reports/{name}.json"
    stored = json.loads(git(repo, "show", f"{ledger_ref}:{rel}"))
    pinned = stored.get("chipcast_commit")
    pin = commit_arg or pinned or "origin/main"
    out = []
    if pin.endswith("+dirty"):
        raise RescoreError(f"the report was made from a dirty tree ({pin})")
    code_sha = git(repo, "rev-parse", "--verify", f"{pin}^{{commit}}")
    added = git(
        repo, "log", "--diff-filter=A", "--format=%H", "-n", "1", ledger_ref, "--", rel
    )
    if not added:
        raise RescoreError(f"{rel} was never added on {ledger_ref}")
    input_sha = git(repo, "rev-parse", f"{added}^")
    over = bool(pinned) and code_sha != git(repo, "rev-parse", f"{pinned}^{{commit}}")
    out.append(f"report {name}: code {code_sha[:12]}, inputs {input_sha[:12]}")
    with tempfile.TemporaryDirectory(prefix="rescore-") as tmp:
        code = unpack(repo, code_sha, Path(tmp) / "code")
        ledger = unpack(repo, input_sha, Path(tmp) / "ledger")
        lines = []
        pins = {
            "scorer_sha256": sha256_hex((code / "src/chipcast/score.py").read_bytes()),
            "ledger_inputs_sha256": ledger_inputs_sha256(ledger),
        }
        for k, got in pins.items():
            if k in stored and stored[k] == got:
                out.append(f"{k}: equal")
            elif k in stored:
                lines.append(f"{k}: stored {stored[k]} re-score {got}")
            elif pinned:
                lines.append(f"{k}: missing in a pinned report")
            else:
                out.append(f"{k}: not stored (old report); computed {got}")
        lines += diff(
            stored,
            run_scorer(
                code,
                ledger,
                stored["title"],
                sorted(
                    {
                        c
                        for x in stored["cells"]
                        if x.get("supply_limited")
                        for c in x["chips"]
                    }
                ),
            ),
        )
    tag = " OVERRIDDEN" if over else "" if pinned else " UNPINNED"
    skipped = f"not compared: {', '.join(sorted(SKIP_FIELDS))}"
    if lines:
        out += lines
        out.append(f"DIFFERENT{tag}: {len(lines)} field(s) changed; {skipped}")
        return 1, out
    out.append(
        f"{'OVERRIDDEN' if over else 'EQUAL' + tag}: ran {code_sha[:12]}; {skipped}"
    )
    return (3 if over else 0), out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--report", required=True)
    ap.add_argument("--ledger-ref", default="origin/ledger")
    ap.add_argument("--chipcast-commit")
    a = ap.parse_args(argv)
    try:
        code, lines = rescore(Path.cwd(), a.report, a.ledger_ref, a.chipcast_commit)
    except RescoreError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
