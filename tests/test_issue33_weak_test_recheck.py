"""Issue #33: tests that were reported as passing with wrong code (reviews S3-S5 P2-11, S12 P2-11).

Every check below is a function over text or data, so a test can run it on the real tree AND on a
mutant (a copy with one wrong thing). Each bullet of the issue has its mutants listed in the test
that covers it. A mutant that passes would mean the check is as weak as the old test.

Accepted, not changed (the reason is in the test that names it):
- `ledger.py` stays outside the "no network or subprocess" scan: it runs `git push`, `git fetch`
  and `git ls-remote` to the configured remote, and only those (checked below).
- Card values and flags are checked against the card's own quoted source text, not against the
  sources themselves; that last step needs the network (see the `network` test at the end).
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import check_sources
import pytest
import yaml
from gate_support import ROOT

SRC = ROOT / "src" / "chipcast"
NET_MODULES = {
    "urllib", "socket", "http", "requests", "httpx", "subprocess", "ssl",
    "ftplib", "smtplib", "telnetlib", "xmlrpc", "aiohttp", "paramiko",
}  # fmt: skip
OS_RUN = re.compile(r"^(system|popen|exec\w*|spawn\w*|posix_spawn\w*|startfile)$")
# the regex of the old test, kept to show what it misses
OLD_REGEX = re.compile(
    r"^\s*(import|from)\s+(urllib|socket|http|requests|httpx|subprocess)\b",
    re.MULTILINE,
)


# ------------------------------------------------------------------ S3-S5: the network surface


def network_offenders(sources: dict[str, str], allowed=("witness.py", "ledger.py")):
    """File name -> what it does that reaches the network or another process (AST, any depth)."""
    out: dict[str, list[str]] = {}
    for name, src in sources.items():
        if name in allowed:
            continue
        hits: list[str] = []
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                hits += [
                    f"import {a.name}"
                    for a in node.names
                    if a.name.split(".")[0] in NET_MODULES
                ]
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and (node.module or "").split(".")[0] in NET_MODULES:
                    hits.append(f"from {node.module} import ...")
            elif isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name) and f.id == "__import__":
                    hits.append("__import__")
                elif isinstance(f, ast.Attribute):
                    if f.attr == "import_module":
                        hits.append("import_module")
                    elif isinstance(f.value, ast.Name) and f.value.id == "os":
                        if OS_RUN.match(f.attr):
                            hits.append(f"os.{f.attr}")
                    elif f.attr.startswith("create_subprocess"):
                        hits.append(f.attr)
        if hits:
            out[name] = hits
    return out


def real_sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}


NET_MUTANTS = {
    "indented import": "def f():\n    import subprocess\n    return subprocess.run(['curl'])\n",
    "os.system": "import os\n\ndef f():\n    os.system('curl http://x')\n",
    "__import__": "def f():\n    return __import__('socket')\n",
    "import_module": "import importlib\n\nm = importlib.import_module('subprocess')\n",
    "from-import": "from subprocess import run\n",
    "aliased dotted import": "import urllib.request as u\n",
    "asyncio subprocess": "import asyncio\n\nasync def f():\n    await asyncio.create_subprocess_exec('ls')\n",
}  # fmt: skip


def test_only_witness_and_ledger_reach_the_network_or_another_process():
    assert network_offenders(real_sources()) == {}


@pytest.mark.parametrize("label", sorted(NET_MUTANTS))
def test_every_network_mutant_is_caught(label):
    assert network_offenders({"mutant.py": NET_MUTANTS[label]}), label


def test_the_old_regex_missed_three_of_the_mutants():
    missed = [k for k, v in NET_MUTANTS.items() if not OLD_REGEX.search(v)]
    assert {"os.system", "__import__", "import_module"} <= set(missed)


def ledger_network_problems(src: str) -> list[str]:
    """`ledger.py` may run git only, and the only network verbs are push, fetch and ls-remote."""
    tree = ast.parse(src)
    problems: list[str] = []
    verbs: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        f = node.func
        if (
            f.attr == "run"
            and isinstance(f.value, ast.Name)
            and f.value.id == "subprocess"
        ):
            first = node.args[0] if node.args else None
            lit = (
                first.elts[0].value
                if isinstance(first, ast.List) and first.elts and isinstance(first.elts[0], ast.Constant)
                else None
            )  # fmt: skip
            if lit != "git":
                problems.append(f"subprocess.run of {lit!r}, not git")
        if f.attr == "git" and node.args and isinstance(node.args[0], ast.Constant):
            verbs.add(str(node.args[0].value))
        if f.attr == "_git" and node.args and isinstance(node.args[0], ast.List):
            elts = node.args[0].elts
            if elts and isinstance(elts[0], ast.Constant):
                verbs.add(str(elts[0].value))
    network = verbs & {
        "push",
        "fetch",
        "pull",
        "clone",
        "ls-remote",
        "remote",
        "submodule",
    }
    problems += [
        f"network verb {v}" for v in sorted(network - {"push", "fetch", "ls-remote"})
    ]
    pushes = [ln for ln in src.splitlines() if re.search(r'self\.git\(\s*"push"', ln)]
    if len(pushes) != 1 or "{BRANCH}:{BRANCH}" not in pushes[0]:
        problems.append(f"the one push must target the ledger branch only: {pushes}")
    return problems


def test_ledger_py_exemption_is_accepted_because_it_only_pushes_the_ledger_branch():
    src = (SRC / "ledger.py").read_text(encoding="utf-8")
    assert ledger_network_problems(src) == []
    # mutants
    push_main = src.replace('f"{BRANCH}:{BRANCH}"', '"main:main"')
    assert push_main != src and ledger_network_problems(push_main)
    clone = src + '\n\ndef evil(led):\n    led.git("clone", "https://x.invalid/y")\n'
    assert any("clone" in p for p in ledger_network_problems(clone))
    curl = src + '\n\ndef evil2():\n    subprocess.run(["curl", "https://x.invalid"])\n'
    assert any("curl" in p for p in ledger_network_problems(curl))


# ------------------------------------------------------------------ S3-S5: card numbers and flags


def _numbers(note: str) -> set[float]:
    return {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", note)}


def _arch(card: dict) -> int:
    return int(str(card["arch"]).split("_")[1])


def card_problems(card: dict) -> list[str]:
    """Check each spec value and flag against the source text the card itself quotes."""
    out: list[str] = []
    fields = [
        ("mem_bandwidth_gb_s", card["mem_bandwidth_gb_s"]),
        ("sm_count", card["sm_count"]),
        ("l2_mib", card["l2_mib"]),
        ("boost_clock_mhz", card["boost_clock_mhz"]),
        *[(f"peak_tflops.{k}", v) for k, v in card["peak_tflops"].items()],
    ]
    for name, f in fields:
        if f["value"] is None:
            continue
        v, quoted = float(f["value"]), _numbers(f.get("note") or "")
        # as written, halved (sparse page -> dense), or TB/s -> GB/s
        note_text = (f.get("note") or "").lower()
        # a note that says "dense = sparse / 2" quotes the sparse number: as written is wrong
        mults = (0.5,) if "dense = sparse / 2" in note_text else (1, 0.5, 1000)
        if not any(abs(v - q * m) < 1e-6 for q in quoted for m in mults):
            out.append(f"{name}: value {v} is not in the quoted note {sorted(quoted)}")
    arch = _arch(card)
    for flag, f in card["features"].items():
        note, val = (f.get("note") or ""), f["value"]
        sm = re.findall(r"sm_(\d+)", note)
        if flag in ("tma", "tcgen05") and sm:
            want = arch >= int(sm[0])
        elif flag == "wgmma" and sm:
            want = arch == int(sm[0])
        elif flag == "fp4":
            want = "no fp4" not in note.lower()
        elif flag == "nvlink":
            want = ": no" not in note.lower()
        else:
            out.append(f"{flag}: no rule reads its note")
            continue
        if val != want:
            out.append(
                f"{flag}: card says {val}, its note and arch sm_{arch} say {want}"
            )
    return out


def load_cards() -> dict[str, dict]:
    return {
        p.stem: yaml.safe_load(p.read_text(encoding="utf-8"))
        for p in sorted((ROOT / "cards").glob("*.yaml"))
    }


def test_every_card_value_and_flag_agrees_with_its_own_quoted_source():
    cards = load_cards()
    assert len(cards) == 5
    for name, card in cards.items():
        assert card_problems(card) == [], name


def _mutants(cards: dict[str, dict]):
    h = cards["h100_sxm"]
    for path, new in (
        (("mem_bandwidth_gb_s", "value"), 3351),
        (("peak_tflops", "bf16", "value"), 1979),  # the sparse number, not halved
        (("peak_tflops", "fp8", "value"), 989.5),
        (("sm_count", "value"), 133),
        (("l2_mib", "value"), 60),
        (("features", "wgmma", "value"), False),
        (("features", "tcgen05", "value"), True),
        (("features", "tma", "value"), False),
        (("features", "fp4", "value"), True),
        (("features", "nvlink", "value"), False),
        (("arch",), "sm_100"),  # wgmma true with arch 100, tcgen05 false with arch 100
    ):
        m = copy.deepcopy(h)
        node = m
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = new
        yield "/".join(path) + f"={new}", m


def test_every_card_mutant_is_caught():
    for label, mutant in _mutants(load_cards()):
        assert card_problems(mutant), label


# ------------------------------------------------------------------ S12: UPSTREAMS rows


def upstream_rows() -> list[dict[str, str]]:
    text = (ROOT / "UPSTREAMS.md").read_text(encoding="utf-8")
    return check_sources.effective_rows(check_sources.parse_table(text))


PLACEHOLDERS = {"x", "xx", "-", "--", "?", "tbd", "todo", "tba", "n", "none"}


def placeholder_cells(rows: list[dict[str, str]]) -> list[str]:
    out = []
    for r in rows:
        for key in ("name", "role", "upstream", "pinned", "license", "where"):
            cell = check_sources.col(r, key).strip("` *").lower()
            if cell in PLACEHOLDERS or (key == "where" and len(cell) < 3):
                out.append(f"{check_sources.col(r, 'name') or '?'}: {key} is {cell!r}")
    return out


REPO_TOP = (
    "src/", "bench/", "runners/", "cards/", "gates/", ".github/", "tests/", "scripts/",
    ".claude/", "config/", "suites/", "ledger/", "docs/",
)  # fmt: skip


SPECIAL_FILES = ("Makefile", "NOTICE", "UPSTREAMS.md")
BARE_NAME_DIRS = ("src", "bench", "gates", "runners", "scripts", ".claude", "tests")


def missing_where_used_paths(
    rows: list[dict[str, str]], root: Path = ROOT
) -> list[str]:
    """Backticked paths in "Where used" that do not exist. Upstream paths (after `from`) and
    non-path words are not repository paths and are skipped."""
    out = []
    for r in rows:
        where = check_sources.col(r, "where")
        where = re.sub(
            r"\(from [^)]*\)|\bfrom `[^`]*`", "", where
        )  # upstream-side paths
        for tok in re.findall(r"`([^`]+)`", where):
            if " " in tok or tok.startswith(("/", "~", "<")) or "(" in tok:
                continue
            bare = "/" not in tok and re.fullmatch(
                r"[\w.*-]+\.(py|yml|yaml|toml|md|sh|ps1|lock|txt)", tok
            )
            if not (tok.startswith(REPO_TOP) or bare or tok in SPECIAL_FILES):
                continue  # an upstream path or a word, not a repository path
            hit = list(root.glob(tok))
            if not hit and "/" not in tok:
                hit = [h for d in BARE_NAME_DIRS for h in (root / d).rglob(tok)]
            if not hit:
                out.append(f"{check_sources.col(r, 'name')}: `{tok}` does not exist")
    return out


def test_no_upstreams_cell_is_a_placeholder():
    assert placeholder_cells(upstream_rows()) == []
    # mutants: the old test accepted `x` in every cell
    for key, cell in (
        ("pinned", "x"),
        ("license", "TBD"),
        ("where", "x"),
        ("role", "?"),
    ):
        row = {
            "name": "pkg", "role": "dependency", "upstream url": "https://x.example",
            "pinned ref": "1.0", "license": "MIT", "where used in chipcast": "`src/a.py`",
        }  # fmt: skip
        key_full = {"pinned": "pinned ref", "where": "where used in chipcast"}.get(
            key, key
        )
        row[key_full] = cell
        assert placeholder_cells([row]), key


def test_where_used_paths_all_exist_and_a_missing_one_is_caught():
    assert missing_where_used_paths(upstream_rows()) == []
    base = {
        "name": "pkg", "role": "dependency", "upstream url": "u", "pinned ref": "1",
        "license": "MIT", "accuracy": "n/a", "added": "d",
    }  # fmt: skip
    gone = {**base, "where used in chipcast": "`src/chipcast/gone.py`; `cards/*.yaml`"}
    assert any("gone.py" in p for p in missing_where_used_paths([gone]))
    glob_none = {**base, "where used in chipcast": "`cards/*.nothing`"}
    assert missing_where_used_paths([glob_none])
    fine = {**base, "where used in chipcast": "`cards/*.yaml`; `Makefile`; `cli.py`"}
    assert missing_where_used_paths([fine]) == []
    upstream_side = {
        **base,
        "where used in chipcast": "`src/chipcast/cli.py` (from `analyzer/x/{a,b}.py`)",
    }
    assert missing_where_used_paths([upstream_side]) == []


# ---- every `uses:` in every workflow and local action is pinned to a row


def uses_refs(text: str) -> list[str]:
    return re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)", text, flags=re.MULTILINE)


def unpinned_actions(files: dict[str, str], rows: list[dict[str, str]]) -> list[str]:
    out = []
    by_name = {
        check_sources.col(r, "name"): check_sources.col(r, "pinned") for r in rows
    }
    for fname, text in files.items():
        for ref in uses_refs(text):
            if ref.startswith("./"):
                continue
            repo, _, sha = ref.partition("@")
            repo = "/".join(repo.split("/")[:2])
            if not re.fullmatch(r"[0-9a-f]{40}", sha):
                out.append(f"{fname}: {ref} is not pinned to a full commit")
            elif sha not in by_name.get(repo, ""):
                out.append(
                    f"{fname}: {ref} differs from the UPSTREAMS.md row for {repo}"
                )
    return out


def action_files() -> dict[str, str]:
    files = {
        str(p.relative_to(ROOT)): p.read_text(encoding="utf-8")
        for p in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    }
    for p in sorted((ROOT / ".github" / "actions").glob("*/action.yml")):
        files[str(p.relative_to(ROOT))] = p.read_text(encoding="utf-8")
    return files


def test_every_workflow_and_action_pin_equals_its_upstreams_row():
    files = action_files()
    assert len(files) >= 6 and any(uses_refs(t) for t in files.values())
    assert unpinned_actions(files, upstream_rows()) == []


def test_a_changed_or_unpinned_action_in_any_workflow_is_caught():
    files = action_files()
    other = next(f for f in files if f.endswith("acceptance.yml"))
    sha = re.search(r"actions/checkout@([0-9a-f]{40})", files[other]).group(1)
    swapped = {**files, other: files[other].replace(sha, "0" * 40)}
    assert any(other in p for p in unpinned_actions(swapped, upstream_rows()))
    tagged = {**files, other: files[other].replace(sha, "v4")}
    assert any("not pinned" in p for p in unpinned_actions(tagged, upstream_rows()))
    composite = next(f for f in files if f.endswith("action.yml"))
    sha2 = re.search(r"astral-sh/setup-uv@([0-9a-f]{40})", files[composite]).group(1)
    bad = {**files, composite: files[composite].replace(sha2, "1" * 40)}
    assert any(composite in p for p in unpinned_actions(bad, upstream_rows()))


# ---- the habitat NOTICE block is upstream's NOTICE, byte for byte

UPSTREAM_NOTICE_BLOB = (
    "a995ef1f8db3996464149fa6521b4a68e05e65a9"  # geoffxy/habitat NOTICE at 5f01e52
)


def habitat_notice_blob(notice: str) -> str:
    lines = notice.splitlines()
    start = next(
        i
        for i, ln in enumerate(lines)
        if ln.startswith("Upstream NOTICE, copied unchanged")
    )
    block = []
    for ln in lines[start + 1 :]:
        if ln.startswith("-----"):
            break
        block.append(ln.removeprefix("    "))
    data = ("\n".join(block).strip("\n") + "\n").encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # git's blob hash


def test_the_habitat_notice_text_is_upstreams_text_not_just_four_lines():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert habitat_notice_blob(notice) == UPSTREAM_NOTICE_BLOB
    # mutants: a changed year, a dropped line, an extra sentence
    for mutant in (
        notice.replace("Copyright 2021 Geoffrey Yu", "Copyright 2022 Geoffrey Yu"),
        notice.replace("    Copyright 2021 Pavel Golikov\n", ""),
        notice.replace(
            "limitations under the License.", "limitations under the License. (edited)"
        ),
    ):
        assert mutant != notice and habitat_notice_blob(mutant) != UPSTREAM_NOTICE_BLOB


# ------------------------------------------------------------------ S12: licenses against the source


@pytest.mark.network
def test_row_licenses_agree_with_the_github_license_api():
    """`pytest -m network -k github_license_api`. One `gh api repos/<owner>/<repo>/license?ref=<ref>`
    per GitHub row with a full commit. A dual license or no clear file (`NOASSERTION`, `Other`)
    cannot be compared and is skipped by name. PyPI metadata is free text and not re-checked here
    (accepted: the GitHub files are the same projects' license files)."""
    if shutil.which("gh") is None:
        pytest.skip("gh is not installed")
    bad, compared = [], 0
    for r in upstream_rows():
        m = re.match(
            r"https://github\.com/([^/\s]+/[^/\s]+)", check_sources.col(r, "upstream")
        )
        lic = check_sources.col(r, "license")
        commit = re.search(r"\b[0-9a-f]{40}\b", check_sources.col(r, "pinned"))
        if not (m and commit) or lic.lower().startswith("none"):
            continue
        p = subprocess.run(
            ["gh", "api", f"repos/{m.group(1)}/license?ref={commit.group(0)}"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if p.returncode != 0:
            bad.append(
                f"{check_sources.col(r, 'name')}: gh api failed: {p.stderr.strip()[:100]}"
            )
            continue
        spdx = (json.loads(p.stdout).get("license") or {}).get("spdx_id")
        if spdx in (None, "NOASSERTION", "Other"):
            continue
        compared += 1
        if spdx not in check_sources.license_tokens(lic):
            bad.append(
                f"{check_sources.col(r, 'name')}: row says {lic!r}, GitHub says {spdx!r}"
            )
    assert compared >= 5 and bad == []
