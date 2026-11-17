#!/usr/bin/env python3
"""Acceptance criteria generated from the DIFF, never from the PR text (v3 section 6.3 step 6).

    uv run python gates/acceptance.py --base origin/main [--online] [--out comment.md]

It reads only the merge-base diff and the repo. It never reads a PR body or an issue. The path
classes in the diff decide which criteria apply. The output is a markdown comment whose first line
is `<!-- chipcast-acceptance diff_sha256=<sha> -->`; `acceptance.yml` posts it, or updates the
comment with the same fingerprint. Exit 1 when any criterion that can be checked mechanically fails.

Statuses: pass, FAIL, skipped (not applicable or not yet applicable, with the reason), manual
(needs a person or the network; shown for the owner, never counted as a pass). Without `--online` the
URL re-fetch criteria are `manual`.

Version and CHANGELOG criteria start when the tag v0.1.0 exists on origin; before that the build
pushes straight to main and has no version history (DECISIONS.md "S10").
"""

from __future__ import annotations

import hashlib
import html.parser
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import check_no_secrets
import check_sources
from _common import RELEASE_TAG, Ctx, GateError, changes, git, make_parser

from chipcast.schema import Card
from chipcast.version import Changed, actual_level, compute_bump

URL_RE = re.compile(r"https?://[^\s)>\]\"']+")
UA = "chipcast-acceptance (CI)"


@dataclass
class Criterion:
    name: str
    status: str  # pass | FAIL | skipped | manual
    detail: str


# ------------------------------------------------------------------ pages and values

UNITS = {
    "mem_bandwidth_gb_s": (r"GB/s|TB/s|GB/sec|TB/sec|GBps|TBps", (1.0, 1e-3)),
    "l2_mib": (r"MB|MiB", (1.0,)),
    "boost_clock_mhz": (r"MHz|GHz", (1.0, 1e-3)),
    "sm_count": (r"SMs?\b|streaming multiprocessors", (1.0,)),
}
TFLOPS_UNITS = (r"TFLOPS|TOPS|PFLOPS|petaflops|teraflops", (1.0, 1e-3))


class _Text(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def page_text(raw: bytes, content_type: str, url: str) -> str:
    if (
        raw[:4] == b"%PDF"
        or "pdf" in content_type.lower()
        or url.lower().endswith(".pdf")
    ):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "doc.pdf"
            f.write_bytes(raw)
            p = subprocess.run(
                ["pdftotext", "-layout", str(f), "-"],
                capture_output=True,
                text=True,
                check=False,
            )
            if p.returncode != 0:
                raise RuntimeError("pdftotext failed or is not installed")
            return p.stdout
    t = _Text()
    t.feed(raw.decode("utf-8", errors="replace"))
    return " ".join(t.parts)


def fetch(url: str, timeout: float = 30.0) -> tuple[int, bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(8_000_000), r.headers.get("Content-Type", "")


def value_forms(value: float, scales: tuple[float, ...]) -> list[str]:
    forms: list[str] = []
    for sc in scales:
        v = value * sc
        for s in (
            f"{v:g}",
            f"{v:,.0f}" if v >= 1000 else f"{v:g}",
            f"{v:.2f}".rstrip("0").rstrip("."),
        ):
            if s not in forms:
                forms.append(s)
        if v == int(v):
            forms.append(f"{int(v):,}")
    return forms


def value_on_page(text: str, field: str, value) -> tuple[bool, str]:
    """The exact value (in a common scale) and a unit of the field both appear on the page."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False, "not a number: checked by a person"
    pat, scales = UNITS.get(field, (None, None))
    if pat is None and field.startswith("peak_tflops."):
        pat, scales = TFLOPS_UNITS
    if pat is None:
        return False, f"no unit rule for {field}: checked by a person"
    units = re.search(pat, text, re.IGNORECASE)
    for form in value_forms(float(value), scales):
        if re.search(rf"(?<![\d.,]){re.escape(form)}(?![\d]|\.\d)", text):
            return (
                (True, f"found {form}")
                if units
                else (False, f"value {form} found but no unit ({pat})")
            )
    return (
        False,
        f"value {value:g} (forms {value_forms(float(value), scales)[:3]}) not found on the page",
    )


# ------------------------------------------------------------------ criteria


def classes_of(chs) -> list[str]:
    out = set()
    for c in chs:
        out.add(check_class(c.path))
    return sorted(out)


def check_class(path: str) -> str:
    if path.startswith("cards/"):
        return "card"
    if path.startswith("src/chipcast/predictors/"):
        return "predictor"
    if path.startswith("research/"):
        return "research-only"
    if path.startswith("suites/") or path == "src/chipcast/workloads.py":
        return "suite"
    if path.startswith(("runners/", "bench/")):
        return "runner"
    if path in ("src/chipcast/score.py", "src/chipcast/report.py"):
        return "scoring"
    if path.endswith(".md") or path.startswith("docs/"):
        return "docs"
    return "other"


def diff_sha256(ctx: Ctx) -> str:
    mb = ctx.merge_base()
    text = git(ctx.root, "diff", "--no-color", "--binary", mb, ctx.head) if mb else ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def changed_with_lines(ctx: Ctx, chs) -> list[Changed]:
    mb = ctx.merge_base()
    out = []
    for c in chs:
        added: list[str] = []
        removed: list[str] = []
        if mb and c.status in ("M", "A") and c.path.endswith(".py"):
            d = git(
                ctx.root,
                "diff",
                "-U0",
                "--no-color",
                mb,
                ctx.head,
                "--",
                c.path,
                check=False,
            )
            for line in d.splitlines():
                if line.startswith("+") and not line.startswith("+++"):
                    added.append(line[1:])
                elif line.startswith("-") and not line.startswith("---"):
                    removed.append(line[1:])
        out.append(
            Changed(
                "M" if c.status == "R" else c.status,
                c.path,
                tuple(added),
                tuple(removed),
            )
        )
    return out


def tag_exists(ctx: Ctx) -> bool | None:
    p = subprocess.run(
        ["git", "ls-remote", "--tags", "origin", RELEASE_TAG],
        cwd=ctx.root,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if p.returncode != 0:
        return None
    return p.stdout.strip() != ""


def crit_secrets(ctx: Ctx) -> Criterion:
    problems, _ = check_no_secrets.check(ctx)
    return Criterion(
        "check_no_secrets is clean",
        "FAIL" if problems else "pass",
        "; ".join(problems[:5]) or "clean",
    )


def crit_version(ctx: Ctx, chs) -> Criterion:
    name = "version bump equals version.py's computed bump; CHANGELOG entry exists"
    exists = tag_exists(ctx)
    bump = compute_bump(changed_with_lines(ctx, chs))
    base_txt = ctx.show_base("pyproject.toml")
    head_txt = ctx.read_head("pyproject.toml")
    if exists is not True:
        why = "tag v0.1.0 absent on origin" if exists is False else "origin unreachable"
        return Criterion(
            name,
            "skipped",
            f"{why}: build phase, no version history yet; computed bump would be {bump.level}",
        )
    if not base_txt or not head_txt:
        return Criterion(name, "FAIL", "pyproject.toml missing at base or head")
    old = tomllib.loads(base_txt.decode())["project"]["version"]
    new = tomllib.loads(head_txt.decode())["project"]["version"]
    got = actual_level(old, new)
    log = (ctx.read_head("CHANGELOG.md") or b"").decode()
    problems = []
    if got != bump.level:
        problems.append(
            f"version {old} -> {new} is {got or 'not a plain bump'}, computed bump is {bump.level} ({'; '.join(bump.reasons[:3]) or 'no minor/major path'})"
        )
    if not re.search(rf"^## {re.escape(new)}\b", log, re.MULTILINE):
        problems.append(f"CHANGELOG.md has no heading '## {new}'")
    return Criterion(
        name,
        "FAIL" if problems else "pass",
        "; ".join(problems) or f"{old} -> {new} ({bump.level})",
    )


def card_fields(text: bytes | None) -> dict[str, object]:
    if not text:
        return {}
    card = Card.model_validate(yaml.safe_load(text.decode()))
    return dict(card.iter_fields())


def crit_cards(ctx: Ctx, chs) -> list[Criterion]:
    out: list[Criterion] = []
    for c in chs:
        if (
            not (c.path.startswith("cards/") and c.path.endswith(".yaml"))
            or c.status == "D"
        ):
            continue
        old = card_fields(ctx.show_base(c.path))
        new = card_fields(ctx.read_head(c.path))
        for name, f in new.items():
            before = old.get(name)
            if f.value is None or (before is not None and before.value == f.value):
                continue
            tag = f"{c.path}:{name}"
            if f.provenance == "measured":
                ok = "ledger/measurements/" in (f.source or "")
                out.append(
                    Criterion(
                        f"{tag}: measured field changed only with a ledger measurement",
                        "pass" if ok else "FAIL",
                        f.source or "no source",
                    )
                )
                continue
            urls = sorted(set(URL_RE.findall(f"{f.source or ''} {f.note or ''}")))
            if len(urls) < 2:
                out.append(
                    Criterion(
                        f"{tag}: two independent primary sources",
                        "FAIL",
                        f"found {len(urls)} URL(s) in source+note; the value stays null or verified: false without two",
                    )
                )
                continue
            if not ctx.online:
                out.append(
                    Criterion(
                        f"{tag}: value and unit appear on each cited page",
                        "manual",
                        f"not fetched (offline): {', '.join(urls)}",
                    )
                )
                continue
            results = []
            for u in urls:
                try:
                    _status, raw, ctype = fetch(u)
                    ok, why = value_on_page(page_text(raw, ctype, u), name, f.value)
                except (
                    OSError,
                    ValueError,
                    RuntimeError,
                ) as e:  # network, decoding, pdftotext
                    ok, why = False, f"cannot fetch or read: {type(e).__name__}"
                results.append((u, ok, why))
            good = all(r[1] for r in results)
            out.append(
                Criterion(
                    f"{tag}: value and unit appear on each cited page, sources agree",
                    "pass" if good else "FAIL",
                    "; ".join(f"{u}: {why}" for u, _, why in results),
                )
            )
    return out or [
        Criterion("cards: value changes", "skipped", "no card value changed")
    ]


def crit_predictors(ctx: Ctx, chs) -> list[Criterion]:
    files = [
        c
        for c in chs
        if c.path.startswith("src/chipcast/predictors/")
        and c.path.endswith(".py")
        and c.status in ("A", "M")
        and c.path.rsplit("/", 1)[-1]
        not in (
            "__init__.py",
            "base.py",
            "records.py",
            "intervals.py",
            "preconditions.py",
        )
    ]
    out: list[Criterion] = []
    if not files:
        return out
    for c in files:
        text = (ctx.read_head(c.path) or b"").decode()
        tiers = re.findall(r"""^\s*tier\s*=\s*["'](\w+)["']""", text, re.MULTILINE)
        bad = [t for t in tiers if t not in ("candidate", "rough_prior", "baseline")]
        out.append(
            Criterion(
                f"{c.path}: tier is candidate or rough_prior, never default",
                "FAIL" if (bad or "default" in tiers or not tiers) else "pass",
                f"tier literals: {tiers or 'none found'}",
            )
        )
    new_tests = [
        c.path
        for c in chs
        if c.status == "A" and re.match(r"tests/test_.*\.py$", c.path)
    ]
    out.append(
        Criterion(
            "a new test file is in the diff",
            "pass" if new_tests else "FAIL",
            ", ".join(new_tests) or "none",
        )
    )
    pre = [c.path for c in chs if c.path == "src/chipcast/predictors/preconditions.py"]
    out.append(
        Criterion(
            "preconditions table unchanged (a change must cite a source per added row)",
            "FAIL" if pre else "pass",
            "preconditions.py is in the diff" if pre else "unchanged",
        )
    )
    import replay

    problems, notes = replay.check_replay(ctx.root, ctx.base, None, "origin/ledger")
    out.append(
        Criterion(
            "replay shows no change for the default predictor",
            "FAIL" if problems else "pass",
            "; ".join(problems or notes)[:300],
        )
    )
    return out


def crit_sources(ctx: Ctx, chs) -> list[Criterion]:
    if not any(c.path == "research/sources.jsonl" for c in chs):
        return []
    problems, notes = check_sources.sources_problems(ctx)
    out = [
        Criterion(
            "sources.jsonl: appended only, canonical lines, view re-rendered",
            "FAIL" if problems else "pass",
            "; ".join(problems[:4]) or "; ".join(notes),
        )
    ]
    old = (ctx.show_base("research/sources.jsonl") or b"").decode()
    new = (ctx.read_head("research/sources.jsonl") or b"").decode()
    added = new[len(old) :].splitlines() if new.startswith(old) else []
    links = []
    import json

    for line in added:
        try:
            links.append(json.loads(line)["link"])
        except (ValueError, KeyError):
            pass
    if not links:
        out.append(Criterion("each new link resolves", "skipped", "no new line"))
    elif not ctx.online:
        out.append(
            Criterion(
                "each new link resolves (HTTP 200 or a valid redirect)",
                "manual",
                f"not fetched (offline): {len(links)} link(s)",
            )
        )
    else:
        dead = []
        for u in links:
            try:
                status, _, _ = fetch(u)
                if status >= 400:
                    dead.append(f"{u} -> {status}")
            except (OSError, ValueError) as e:
                dead.append(f"{u} -> {type(e).__name__}")
        out.append(
            Criterion(
                "each new link resolves (HTTP 200 or a valid redirect)",
                "FAIL" if dead else "pass",
                "; ".join(dead[:4]) or f"{len(links)} link(s) resolve",
            )
        )
    out.append(
        Criterion(
            "each new `id` equals the dedupe key of its link",
            "manual",
            "dedupe.py arrives with S14; a person checks until then",
        )
    )
    return out


def crit_adapted(ctx: Ctx, chs) -> list[Criterion]:
    touched = []
    for c in chs:
        if c.status in ("A", "M"):
            data = ctx.read_head(c.path)
            if data and check_sources.ADAPTED.search(
                data.decode("utf-8", errors="replace")
            ):
                touched.append(c.path)
    if not touched:
        return []
    problems, notes = check_sources.check(ctx)
    return [
        Criterion(
            "adapted code: UPSTREAMS.md and NOTICE rows exist, license allowed, header names a commit",
            "FAIL" if problems else "pass",
            "; ".join(problems[:4]) or "; ".join(notes) or ", ".join(touched),
        )
    ]


def evaluate(ctx: Ctx) -> tuple[list[Criterion], list[str], str]:
    chs = changes(ctx)
    classes = classes_of(chs)
    crits: list[Criterion] = []
    if "card" in classes:
        crits += crit_cards(ctx, chs)
    crits += crit_predictors(ctx, chs)
    crits += crit_sources(ctx, chs)
    crits += crit_adapted(ctx, chs)
    crits += [crit_version(ctx, chs), crit_secrets(ctx)]
    return crits, classes, diff_sha256(ctx)


def render_comment(sha: str, classes: list[str], crits: list[Criterion]) -> str:
    failed = [c for c in crits if c.status == "FAIL"]
    lines = [
        f"<!-- chipcast-acceptance diff_sha256={sha} -->",
        f"## Acceptance criteria (diff_sha256 `{sha[:16]}`)",
        "",
        f"Path classes in the diff: {', '.join(classes) or 'none'}. Generated from the diff only.",
        f"Result: **{'FAIL (' + str(len(failed)) + ')' if failed else 'no mechanical failure'}**",
        "",
        "| Status | Criterion | Detail |",
        "|---|---|---|",
    ]
    for c in crits:
        mark = "**FAIL**" if c.status == "FAIL" else c.status
        detail = c.detail.replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {mark} | {c.name.replace('|', chr(92) + '|')} | {detail} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = make_parser(__doc__)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    ctx = Ctx(
        root=args.root,
        base=args.base,
        head=args.head,
        online=args.online,
        build_phase_flag=args.build_phase,
    )
    try:
        crits, classes, sha = evaluate(ctx)
    except GateError as e:
        print(f"FAIL acceptance\n  - gate could not run: {e}")
        return 1
    text = render_comment(sha, classes, crits)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 1 if any(c.status == "FAIL" for c in crits) else 0


if __name__ == "__main__":
    raise SystemExit(main())
