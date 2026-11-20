#!/usr/bin/env python3
"""Exact dedupe key for chipcast sources (v3 section 4.3 id rule, v2 section 6 step 2).

`key(url)` is the `id` of a `research/sources.jsonl` row. Ids are stored forever, so these rules are
frozen: change one and every stored id of that kind drifts. The golden vectors in `--self-test` and
in `tests/test_sources_s14.py` pin them.

Rules, first match wins (the URL is first unwrapped from `web.archive.org/web/<stamp>/<url>`):
- arXiv   `arxiv:<id>`   abs, pdf, html and a trailing vN all map to one id (old style `cat/NNNNNNN` too);
- X       `x:<status id>` x.com and twitter.com (also www. and mobile.) `/<user>/status/<id>`;
- DOI     `doi:<doi>`    doi.org and dx.doi.org; the DOI is lowercased (DOIs are case-insensitive);
- GitHub  `gh:<owner>/<repo>[/<subtool>]`  owner and repo are lowercased and lose a `.git` suffix.
  `/tree/<ref>/<path>` and `/blob/<ref>/<path>` keep `<path>` as the sub-tool (the ref is dropped,
  so main and a tag give one key); the ref is one path segment. Any other tail (issues, pulls,
  releases, wiki, a bare /tree/main) is dropped: the key is the repo;
- else    `url:<12 hex>`  sha1 of `https://<lowercase host><path>`: query and fragment removed,
  trailing slash removed, default port removed, scheme forced to https, `www.` kept.

Usage: dedupe.py URL...  |  dedupe.py --self-test [--file research/sources.jsonl] [--threshold N]
`--self-test` also lists `same_idea_pairs` candidates (see `same_idea_pairs()`; informational, nothing
is ever dropped from the file because of them).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit

ARXIV_HOSTS = {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}
X_HOSTS = {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
DOI_HOSTS = {"doi.org", "dx.doi.org", "www.doi.org"}
GH_HOSTS = {"github.com", "www.github.com"}
ARXIV_ID = re.compile(
    r"^(?P<id>\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?$"
)
WAYBACK = re.compile(r"^/web/\d+[a-z_]*/(?P<url>.+)$")


def _split(url: str):
    s = url.strip()
    if "://" not in s:
        s = "https://" + s
    return urlsplit(s)


def unwrap_archive(url: str) -> str:
    """`web.archive.org/web/<stamp>/<url>` becomes `<url>` (repeated)."""
    for _ in range(5):
        p = _split(url)
        m = WAYBACK.match(p.path)
        if p.hostname != "web.archive.org" or not m:
            return url
        inner = m.group("url")
        if p.query:
            inner += "?" + p.query
        url = inner if "://" in inner else inner.replace(":/", "://", 1)
    return url


def normalize_url(url: str) -> str:
    p = _split(unwrap_archive(url))
    host = (p.hostname or "").lower()
    port = f":{p.port}" if p.port not in (None, 80, 443) else ""
    path = p.path.rstrip("/")
    return f"https://{host}{port}{path}"


def key(url: str) -> str:
    """The exact-dedupe key of a link; equal to the `id` of its sources.jsonl row."""
    u = unwrap_archive(url)
    p = _split(u)
    host = (p.hostname or "").lower()
    segs = [s for s in p.path.split("/") if s]
    if host in ARXIV_HOSTS and len(segs) >= 2 and segs[0] in {"abs", "pdf", "html"}:
        m = ARXIV_ID.match("/".join(segs[1:]))
        if m:
            return "arxiv:" + m.group("id")
    if host in X_HOSTS and len(segs) >= 3 and segs[1] == "status" and segs[2].isdigit():
        return "x:" + segs[2]
    if host in DOI_HOSTS and segs and segs[0] == "10." + segs[0][3:] and "." in segs[0]:
        return "doi:" + unquote("/".join(segs)).lower()
    if host in GH_HOSTS and len(segs) >= 2:
        owner, repo = segs[0].lower(), segs[1].lower().removesuffix(".git")
        tail = segs[2:]
        sub = (
            "/" + "/".join(tail[2:])
            if tail[:1] in (["tree"], ["blob"]) and len(tail) > 2
            else ""
        )
        return f"gh:{owner}/{repo}{sub}"
    return "url:" + hashlib.sha1(normalize_url(u).encode("utf-8")).hexdigest()[:12]


GOLDEN = {
    "https://arxiv.org/abs/2405.05465": "arxiv:2405.05465",
    "https://arxiv.org/abs/2405.05465v3": "arxiv:2405.05465",
    "https://arxiv.org/pdf/2405.05465v2.pdf": "arxiv:2405.05465",
    "https://arxiv.org/html/2405.05465v1": "arxiv:2405.05465",
    "https://arxiv.org/abs/hep-th/9901001": "arxiv:hep-th/9901001",
    "https://x.com/AChaiNotes/status/2120379859130315175": "x:2120379859130315175",
    "https://twitter.com/AChaiNotes/status/2120379859130315175?s=20": "x:2120379859130315175",
    "https://doi.org/10.1145/3579371.3589350": "doi:10.1145/3579371.3589350",
    "https://dx.doi.org/10.1145/3579371.3589350": "doi:10.1145/3579371.3589350",
    "https://github.com/ai-dynamo/aisimulate": "gh:ai-dynamo/aisimulate",
    "https://github.com/AI-Dynamo/AISimulate.git": "gh:ai-dynamo/aisimulate",
    "https://github.com/ai-dynamo/aisimulate/tree/main": "gh:ai-dynamo/aisimulate",
    "https://github.com/ai-dynamo/aisimulate/issues/3": "gh:ai-dynamo/aisimulate",
    "https://github.com/sgl-project/sglang/tree/main/tools/sglang-simulator": "gh:sgl-project/sglang/tools/sglang-simulator",
    "https://github.com/sgl-project/sglang/tree/v0.5/tools/sglang-simulator/": "gh:sgl-project/sglang/tools/sglang-simulator",
    "https://github.com/sgl-project/sglang": "gh:sgl-project/sglang",
    "https://web.archive.org/web/20251111110328/https://www.rightnowai.co/blog/cuda-kernel-emulation-architecture": "url:",
}


def _self_test_vectors() -> list[str]:
    bad = []
    for link, want in GOLDEN.items():
        got = key(link)
        if want == "url:":
            ok = got == key(
                "https://www.rightnowai.co/blog/cuda-kernel-emulation-architecture/"
            ) and re.fullmatch(r"url:[0-9a-f]{12}", got)
        else:
            ok = got == want
        if not ok:
            bad.append(f"{link} -> {got} (want {want})")
    a = key("https://Example.com:443/Path/x/?q=1#frag")
    if a != key("http://example.com/Path/x") or key("http://example.com/path/x") == a:
        bad.append(
            "url: normalization (host lowercase, path case kept, query/fragment/port off)"
        )
    return bad


def read_rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x]


def exact_duplicates(rows: list[dict]) -> list[str]:
    """Exact-key duplicates: a second line for one key with the same status (event lines with a
    new status are allowed), or an `id` that is not the key of its own link."""
    out = [
        f"{r['id']} != key({r['link']}) = {key(r['link'])}"
        for r in rows
        if key(r["link"]) != r["id"]
    ]
    out += [
        f"{k[0]} appears twice with status {k[1]}"
        for k, n in Counter((r["id"], r["status"]) for r in rows).items()
        if n > 1
    ]
    by_link: dict[str, list[str]] = {}
    for r in rows:
        by_link.setdefault(key(r["link"]), []).append(r["id"])
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def same_idea_pairs(
    rows: list[dict], threshold: int = 55
) -> list[tuple[str, str, str]]:
    """Informational candidates for the Sonnet same-idea judge (v2 section 6 step 2), never drops.

    Signals: (ratio) rapidfuzz token_set_ratio of the two summaries >= threshold; (name) a GitHub
    row's repo name (at least 6 letters or digits) appears in the other row's summary, which finds a
    paper, post or blog about a repo. Returns (id, id, signal) with the ids in file order.
    """
    from rapidfuzz import fuzz

    latest = {r["id"]: r for r in rows}
    rs = list(latest.values())
    pairs = []
    for i, a in enumerate(rs):
        for b in rs[i + 1 :]:
            s = int(fuzz.token_set_ratio(a["summary"], b["summary"]))
            sig = f"ratio {s}" if s >= threshold else ""
            for x, y in ((a, b), (b, a)):
                if x["id"].startswith("gh:"):
                    name = _norm(x["id"].split("/")[1])
                    if len(name) >= 6 and name in _norm(y["summary"]):
                        sig = (sig + " " if sig else "") + f"name {name}"
            if sig:
                pairs.append((a["id"], b["id"], sig))
    return pairs


def self_test(path: Path, threshold: int) -> int:
    bad = _self_test_vectors()
    print(f"golden vectors: {len(GOLDEN)}, failures: {len(bad)}")
    for b in bad:
        print("FAIL", b)
    if path.is_file():
        rows = read_rows(path)
        dups = exact_duplicates(rows)
        print(f"{path}: {len(rows)} rows, exact-key duplicates: {len(dups)}")
        for d in dups:
            print("FAIL", d)
        bad += dups
        pairs = same_idea_pairs(rows, threshold)
        print(
            f"same_idea_pairs (candidates, ratio >= {threshold} or repo name in the other summary): {len(pairs)}"
        )
        for a, b, sig in pairs:
            print(f"  {a} ~ {b}  [{sig}]")
    else:
        print(f"{path}: absent, only the golden vectors ran")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--file", default=None)
    ap.add_argument("--threshold", type=int, default=55)
    ap.add_argument("urls", nargs="*")
    a = ap.parse_args(argv)
    if a.self_test:
        root = Path(__file__).resolve().parents[4]
        return self_test(
            Path(a.file) if a.file else root / "research/sources.jsonl", a.threshold
        )
    for u in a.urls:
        print(f"{key(u)}\t{u}")
    return 0 if a.urls else 2


if __name__ == "__main__":
    sys.exit(main())
