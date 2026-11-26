"""Kernel sanity section over `origin/ledger` or the ref given (issue #64). Exit 0: a kernel tag was compared with its card; 1: none was; 2: any error."""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from chipcast import kernel_sanity as ks

RUN = {"capture_output": True, "text": True, "errors": "replace"}


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], check=True, **RUN).stdout


def stored_lines(ref: str = "origin/ledger") -> list:
    names = git("ls-tree", "-r", "--name-only", ref, "ledger/measurements/").split()
    bodies = [git("show", f"{ref}:{n}") for n in names if n.endswith(".jsonl")]
    return [ks.parse_line(x) for body in bodies for x in body.splitlines() if x]


def fail(message: str, code: int = 2) -> int:
    print(message, file=sys.stderr)
    return code


def main(ref: str = "origin/ledger") -> int:
    try:
        counts, text = ks.report_section(stored_lines(ref), REPO / "cards")
    except subprocess.CalledProcessError as e:
        return fail(f"Cannot read {ref}: {' '.join((e.stderr or '').split())}")
    except Exception as e:  # noqa: BLE001 - last resort: one line, never a traceback
        return fail(f"Cannot run: {type(e).__name__}: {' '.join(str(e).split())}")
    print("\n".join(text))
    if not any(state in (ks.FLAGGED, ks.MATCHED) for _, state in counts):
        return fail("No kernel tag was compared with a card. Nothing was checked.", 1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:2]))
