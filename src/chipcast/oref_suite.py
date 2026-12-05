"""Offload-referee suites (issue #83): the rows of a stamped `oref.manifest/v1` as chipcast workloads, offload rows as `moe_offload_decode` with tier params from the referee's GGUF geometry, in-VRAM rows as `llm_decode`, ids `oref.<row_id>.<metric>` as `oref settle --chipcast-out` writes them.

Regenerate a suite file: `uv run --frozen python -m chipcast.oref_suite suite <name>`. Bind referee lines to a chipcast freeze and one store run: `... rebind <name> IN OUT --freeze-id F --freeze-sha SHA --run-id R`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from chipcast.predictors.llmfit_estimate import ROOT
from chipcast.predictors.oref_frozen import manifest
from chipcast.schema import Workload
from chipcast.workloads import MIB, render_v1

GEOMETRY = "research/oref/geometry"
METRICS = {"tg128": "tok_s", "pp512": "pp_tok_s"}
OFFLOAD = ("static_offload", "moe_cache")


@dataclass(frozen=True)
class OrefSuite:
    manifest: str
    sha256: str
    arm: str
    llmfit_arm: str | None
    geometry: dict[str, str]


SUITES = {
    "oref_ob1": OrefSuite(
        "research/oref/h2-offload-budget-v1/manifest.json",
        "672b7dcc237e21c916f36fe488209bea856a01fde1e44a3ac22691bf45432857",
        "offload_budget@0.1.0:roofline",
        None,
        {
            "qwen4-35b-a3b": "4b11c7b6e9fda997dbb1609196226f201e8edbab28957b1b832dfe5e20b0a6c7",
            "gpt-oss-20b": "65c898d345e74ff0c92561a518fc5762733e7a4af5d549f1540725b71d53d452",
            "lfm2-8b-a1b": "057be639b3de0de1f37968037fae4802d27c128a4523ae62c2515836b7c74f9e",
        },
    ),
    "oref_blind": OrefSuite(
        "research/oref/w3-blind-grid/manifest.json",
        "dac38c474ce37deaab4d6a5198af4bd27f008c2331ea3c2e210e0f1de16fe05a",
        "offload_budget@0.1.0:roofline",
        "llmfit@1.1.20:as_shipped",
        {
            "qwen4-35b-a3b": "4b11c7b6e9fda997dbb1609196226f201e8edbab28957b1b832dfe5e20b0a6c7",
            "gpt-oss-20b": "65c898d345e74ff0c92561a518fc5762733e7a4af5d549f1540725b71d53d452",
            "lfm2-8b-a1b": "057be639b3de0de1f37968037fae4802d27c128a4523ae62c2515836b7c74f9e",
        },
    ),
    "oref_h1": OrefSuite(
        "research/oref/wp10-h1/manifest.json",
        "61940e1c3360a3748ab1f2768a03b80a7a3f892f748823ce0471dad4f8a5a65e",
        "offload_budget@0.1.0:roofline",
        "llmfit@1.1.20:as_shipped",
        {
            "qwen4-35b-a3b": "4b11c7b6e9fda997dbb1609196226f201e8edbab28957b1b832dfe5e20b0a6c7",
            "gpt-oss-20b": "65c898d345e74ff0c92561a518fc5762733e7a4af5d549f1540725b71d53d452",
            "lfm2-8b-a1b": "057be639b3de0de1f37968037fae4802d27c128a4523ae62c2515836b7c74f9e",
        },
    ),
}


def geometry(root: Path, s: OrefSuite, model: str) -> dict:
    data = (root / GEOMETRY / f"{model}.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != s.geometry.get(model):
        raise ValueError(f"{GEOMETRY}/{model}.json is not the pinned geometry")
    return json.loads(data)


def flag(extra: list[str], name: str, default: float) -> float:
    return float(extra[extra.index(name) + 1]) if name in extra else default


def tiers(row: dict, g: dict) -> dict:
    layers, f = g["layers"], row["flags"]
    k = g["n_expert_used"] / g["n_expert"]
    active = [layer["expert_bytes"] * k for layer in layers]
    cpu = range(min(f.get("n_cpu_moe") or 0, len(layers)))
    experts, on_cpu = sum(active), sum(active[i] for i in cpu)
    cache = f.get("moe_cache_mib") or 0
    held = sum(layers[i]["expert_bytes"] for i in cpu)
    hit = min(1.0, cache * MIB / held) if cache and held else 0.0
    dense = sum(x["dense_bytes"] + x["shexp_bytes"] for x in layers)
    share = flag(f.get("extra") or [], "--moe-cache-cpu-share", 0.0)
    return {
        "expert_bytes": round(experts),
        "dense_bytes": dense + g["globals"]["output_bytes"],
        "resident_share": (experts - on_cpu * (1.0 - hit)) / experts,
        "cpu_share": share if cache else 1.0,
        "moe_cache_mib": cache,
    }


def oref_workloads(name: str, root: Path = ROOT) -> list[Workload]:
    s = SUITES[name]
    m = manifest(root / s.manifest, s.sha256)
    arms = {"oref_arm": s.arm, "oref_llmfit_arm": s.llmfit_arm}
    out = []
    for r in m["rows"]:
        offload = r["regime"] in OFFLOAD and r["is_moe"]
        kind = "moe_offload_decode" if offload else "llm_decode"
        base = {
            "model": r["model"],
            "quant": r["quant"].lower(),
            "regime": r["regime"],
            "engine": f"{r['engine']['name']} {r['engine']['version']}",
            "n_cpu_moe": r["flags"].get("n_cpu_moe") or 0,
            "ctx": r["flags"]["ctx"],
            "extra_flags": " ".join(r["flags"].get("extra") or []),
            "split": r["split"],
            "oref_freeze_id": m["freeze_id"],
            "oref_manifest": s.manifest,
            "oref_manifest_sha256": s.sha256,
            "oref_row": r["row_id"],
            **{k: v for k, v in arms.items() if v},
            **(tiers(r, geometry(root, s, r["model"])) if offload else {}),
            "family": f"{kind}.{r['model']}.{r['regime']}",
        }
        for metric in r["metrics"]:
            p = {**base, "oref_metric": metric, "metric": METRICS[metric]}
            wid = f"oref.{r['row_id']}.{metric}"
            out.append(
                Workload.model_validate(
                    {"workload_id": wid, "suite": name, "kind": kind,
                     "class": "transferable", "dtype": None, "params": p}
                )
            )  # fmt: skip
    return out


def all_oref_workloads(root: Path = ROOT) -> list[Workload]:
    there = [n for n, s in SUITES.items() if (root / s.manifest).is_file()]
    return [w for name in there for w in oref_workloads(name, root)]


def rebind(
    name: str,
    lines: list[dict],
    freeze_id: str,
    freeze_sha: str,
    run_id: str | None = None,
) -> list[dict]:
    s = SUITES[name]
    want = manifest(ROOT / s.manifest, s.sha256)["freeze_id"]
    ids = {w.workload_id for w in oref_workloads(name)}
    out, seen = [], set()
    for d in lines:
        if (d.get("freeze_id"), d.get("freeze_sha")) != (want, s.sha256):
            raise ValueError(f"{d.get('run_id')}: not a line of referee freeze {want}")
        if d.get("workload_id") not in ids:
            raise ValueError(f"{d.get('workload_id')!r} is not in suite {name}")
        if d["workload_id"] in seen:
            raise ValueError(f"{d['workload_id']!r} has two lines; settle refuses both")
        seen.add(d["workload_id"])
        job = {**d["provider_job"], "api": f"oref-queue {want}@{s.sha256[:12]}"}
        bound = {**d, "freeze_id": freeze_id, "freeze_sha": freeze_sha}
        out.append({**bound, "provider_job": job, "run_id": run_id or d.get("run_id")})
    if out and freeze_id.split(".")[0] != name:
        raise ValueError(f"{freeze_id!r} is not a freeze of suite {name}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="chipcast.oref_suite")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("suite").add_argument("name", choices=sorted(SUITES))
    rb = sub.add_parser("rebind")
    rb.add_argument("name", choices=sorted(SUITES))
    rb.add_argument("src", type=Path)
    rb.add_argument("dst", type=Path)
    rb.add_argument("--freeze-id", required=True)
    rb.add_argument("--freeze-sha", required=True)
    rb.add_argument("--run-id", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "suite":
        target = ROOT / "suites" / f"{a.name}.yaml"
        ws = oref_workloads(a.name)
        target.write_text(render_v1(a.name, ws), encoding="utf-8")
        print(f"wrote {target.relative_to(ROOT)} ({len(ws)} workloads)")
        return 0
    lines = [json.loads(x) for x in a.src.read_text("utf-8").splitlines() if x.strip()]
    out = rebind(a.name, lines, a.freeze_id, a.freeze_sha, a.run_id)
    a.dst.write_text(
        "".join(json.dumps(d, sort_keys=True) + "\n" for d in out), "utf-8"
    )
    print(f"rebound {len(out)} line(s) to {a.freeze_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
