"""Record shapes for chipcast v0.1 (v2 section 4.3 plus v3 section 4.3).

Every model rejects unknown fields. `schema.py` is the source of truth: the ledger,
freeze and settle code build and read records only through these models.

Canonical form: `canonical_json` (sorted keys, no spaces, UTF-8, no NaN). A
prediction's `pred_id` is the sha256 of the canonical body without `pred_id`.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

GENESIS_SHA256 = "0" * 64

PRED_SCHEMA = "chipcast.prediction/v1"
MEAS_SCHEMA = "chipcast.measurement/v1"
SETTLE_SCHEMA = "chipcast.settlement/v1"
MANIFEST_SCHEMA = "chipcast.manifest/v1"
CARD_SCHEMA = "chipcast.card/v1"

Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


def _real_utc_stamp(text: str) -> str:
    """The regex checks the shape; this checks that the stamp is a real calendar time.

    `2026-13-45T99:99:99Z` matches the shape and is refused here (issue #7, review S3-S5 P2-10).
    """
    try:
        dt.datetime.fromisoformat(text)
    except ValueError as e:
        raise ValueError(f"{text!r} is not a real UTC time") from e
    return text


def _real_date(text: str) -> str:
    try:
        dt.date.fromisoformat(text)
    except ValueError as e:
        raise ValueError(f"{text!r} is not a real calendar date") from e
    return text


UtcStamp = Annotated[
    str,
    StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$"),
    AfterValidator(_real_utc_stamp),
]
DateStr = Annotated[
    str,
    StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$"),
    AfterValidator(_real_date),
]

Klass = Literal["transferable", "feature_gap"]
Kind = Literal[
    "gemm",
    "copy",
    "gemv",
    "attn_decode",
    "launch",
    "llm_decode",
    "copy_h2d",
    "attn_prefill",
    "nvme_read",
    "moe_offload_decode",
]
TransferMode = Literal["zero_shot", "calibrated"]
InstrMatch = Literal["same", "differs", "unknown"]
Slice = Literal["in", "out"]
PredictorTier = Literal["baseline", "candidate", "default", "rough_prior"]
OrderWitness = Literal["provider", "self"]
ProviderName = Literal["modal", "runpod", "pc4090"]
InstrClass = Literal["mma_sync", "wgmma", "tcgen05", "none", "unknown"]
ChipTier = Literal["T0", "T1", "T2", "T3"]
SourceStatus = Literal["seed", "adopted", "superseded", "withdrawn"]

# The one list of predictors that may write a record (issue #17, review S3-S5 P2-5 / E12).
# A (name, tier) pair outside it is refused by `PredictorRef` and by `freeze`. Only a name listed
# here with tier `rough_prior` is a rough prior; score and report filter on the frozen TIER, so a
# new rough-prior predictor cannot reach a headline just by getting a new name. Adding a predictor
# is a change to this list (a reviewed change on `main`), never a change to a ledger record.
ALLOWED_PREDICTORS: frozenset[tuple[str, str]] = frozenset(
    {
        ("spec_roofline", "baseline"),
        ("spec_roofline", "default"),
        ("wave_scaling", "candidate"),
        ("wave_scaling", "default"),
        ("roofline_floor", "candidate"),
        ("kernel_floor", "candidate"),
        ("decode_budget", "candidate"),
        ("llmfit_estimate", "baseline"),
        ("host_link", "candidate"),
        ("oref_offload", "candidate"),
        ("oref_llmfit", "baseline"),
        ("eff_transfer", "rough_prior"),
    }
)
ROUGH_PRIOR_NAMES: frozenset[str] = frozenset(
    n for n, t in ALLOWED_PREDICTORS if t == "rough_prior"
)


# ---------------------------------------------------------------- canonical form


def canonical_json(obj: Any) -> str:
    """Sorted keys, compact separators, UTF-8 text, NaN and Infinity refused."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def canonical_bytes(obj: Any) -> bytes:
    return canonical_json(obj).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Strict(BaseModel):
    # allow_inf_nan=False applies to every float of every record: a NaN or inf is a
    # ValidationError, never a number that reaches a median (issue #7, review S3-S5 P2-3).
    model_config = ConfigDict(
        extra="forbid", populate_by_name=True, allow_inf_nan=False
    )

    def dump(self) -> dict[str, Any]:
        """JSON-ready dict with the on-disk key names (aliases)."""
        return self.model_dump(by_alias=True, mode="json")


# ---------------------------------------------------------------- cards and workloads


class MeasuredValue(_Strict):
    """A number measured on the chip, stored NEXT TO the datasheet value, never over it (S13).

    `run_id` names a stored run on the `ledger` branch; `source` is that run's file with the
    ledger commit (`ledger/measurements/<chip>/<run_id>.jsonl@<sha12>`).
    """

    value: float
    provenance: Literal["measured"] = "measured"
    run_id: str
    workload_id: str
    source: str
    date: DateStr
    note: str | None = None

    @model_validator(mode="after")
    def _positive(self) -> MeasuredValue:
        if self.value <= 0:
            raise ValueError("a measured value must be positive")
        return self


class CardField(_Strict):
    """One hardware number with its provenance (v2 S5: every field has a source)."""

    value: float | int | bool | str | None
    provenance: Literal["spec", "measured", "assumed"]
    source: str | None = None
    date: DateStr | None = None
    verified: bool = False
    note: str | None = None  # quote, unit and derivation (for example "= sparse / 2")
    measured: MeasuredValue | None = (
        None  # additive (S13): the achieved number, beside `value`
    )

    @model_validator(mode="after")
    def _non_null_needs_source(self) -> CardField:
        if self.value is not None and (not self.source or not self.date):
            raise ValueError("a non-null card field needs `source` and `date`")
        return self


class PeakTflops(_Strict):
    """Dense (no sparsity) peak per dtype."""

    bf16: CardField
    fp8: CardField
    fp4: CardField
    int8: CardField


class Features(_Strict):
    tma: CardField
    wgmma: CardField
    tcgen05: CardField
    fp4: CardField
    nvlink: CardField


class Card(_Strict):
    schema_: Literal["chipcast.card/v1"] = Field(default=CARD_SCHEMA, alias="schema")
    chip: str
    name: str
    arch: str
    # The source of `arch` (issue #16, B300): a CardField whose `value` equals `arch`. Optional in
    # the schema so older card dicts still load (tests pin `iter_fields()` at 13 and build cards
    # without it); `chipcast card lint` demands it for every card file.
    arch_source: CardField | None = None
    # The measured empty-kernel launch time in MICROSECONDS (issue #46): `value` is a `launch.empty`
    # median from a stored run. Optional and outside `iter_fields()`: no card file needs it today and
    # `roofline_floor` abstains while it is absent. The card PR that fills it is a separate change.
    launch_empty_us: MeasuredValue | None = None
    pcie_gb_s: CardField | None = None
    mem_bandwidth_gb_s: CardField
    peak_tflops: PeakTflops
    sm_count: CardField
    l2_mib: CardField
    boost_clock_mhz: CardField
    features: Features

    def iter_fields(self) -> list[tuple[str, CardField]]:
        out: list[tuple[str, CardField]] = [
            ("mem_bandwidth_gb_s", self.mem_bandwidth_gb_s),
            ("sm_count", self.sm_count),
            ("l2_mib", self.l2_mib),
            ("boost_clock_mhz", self.boost_clock_mhz),
        ]
        out += [
            (f"peak_tflops.{k}", getattr(self.peak_tflops, k))
            for k in PeakTflops.model_fields
        ]
        out += [
            (f"features.{k}", getattr(self.features, k)) for k in Features.model_fields
        ]
        return out


NUMERIC_PARAMS = {
    "copy": ("bytes",),
    "copy_h2d": ("bytes", "pinned"),
    "nvme_read": ("bytes", "direct"),
    "moe_offload_decode": (
        "expert_bytes",
        "dense_bytes",
        "moe_cache_mib",
        "resident_share",
        "cpu_share",
    ),
}


class Workload(_Strict):
    workload_id: str
    suite: str
    kind: Kind
    klass: Klass = Field(alias="class")
    dtype: str | None = None
    params: dict[str, int | float | str] = Field(default_factory=dict)

    @field_validator("params", mode="before")
    @classmethod
    def _validate_raw_params(cls, value: Any, info: ValidationInfo) -> Any:
        if not isinstance(value, Mapping):
            return value
        kind = info.data.get("kind")
        if kind in NUMERIC_PARAMS:
            for key in NUMERIC_PARAMS[kind]:
                raw = value.get(key)
                if raw is True or raw is False:
                    raise ValueError(
                        f"{kind}: param {key!r} must be numeric, got a boolean"
                    )
        if kind != "attn_prefill":
            return value
        params = dict(value)
        for short, names in (
            ("B", ("batch",)),
            ("H", ("heads_q", "heads_kv")),
            ("S", ("seq_q", "seq_kv")),
            ("D", ("head_dim",)),
        ):
            if short in params:
                dim = params.pop(short)
                for name in names:
                    if name in params:
                        raise ValueError(
                            f"attn_prefill: supply either {short} or {name}"
                        )
                    params[name] = dim
            for name in names:
                n = params.get(name)
                if type(n) is not int or n <= 0:
                    raise ValueError(f"attn_prefill: {name} must be a positive integer")
                if n > 2**31:
                    raise ValueError(f"attn_prefill: {name} must be at most {2**31}")
        if params.get("causal") not in (True, False) or not isinstance(
            params["causal"], int
        ):
            raise ValueError("attn_prefill: causal must be a boolean or 0 or 1")
        if params["causal"] and params["seq_q"] > params["seq_kv"]:
            raise ValueError("attn_prefill: causal requires seq_q <= seq_kv")
        if params["heads_q"] % params["heads_kv"]:
            raise ValueError("attn_prefill: heads_q must be divisible by heads_kv")
        return params

    @model_validator(mode="after")
    def _check_kind(self) -> Workload:
        if self.kind == "copy_h2d":
            _check_copy_h2d(self.dtype, self.params)
        if self.kind == "nvme_read":
            _check_nvme_read(self.dtype, self.params)
        if self.kind == "moe_offload_decode":
            _check_moe_offload(self.dtype, self.params)
        if self.kind == "attn_prefill":
            if self.dtype != "bf16":
                raise ValueError("attn_prefill: dtype must be bf16")
            if not self.params:
                raise ValueError("attn_prefill: params are required")
        return self


def _whole(v: object) -> bool:
    return not isinstance(v, bool) and isinstance(v, int | float) and v == int(v)


def copy_h2d_family(pinned: float | str) -> str:
    return "copy_h2d.pinned" if pinned else "copy_h2d.pageable"


def _check_copy_h2d(dtype: str | None, params: dict[str, int | float | str]) -> None:
    n, pinned = params.get("bytes"), params.get("pinned")
    if not _whole(n) or n <= 0:
        raise ValueError(
            f"copy_h2d: param 'bytes' must be a positive integer, got {n!r}"
        )
    if not _whole(pinned) or pinned not in (0, 1):
        raise ValueError(f"copy_h2d: param 'pinned' must be 0 or 1, got {pinned!r}")
    want = copy_h2d_family(pinned)
    if params.get("family", want) != want:
        raise ValueError(f"copy_h2d: family must be {want!r} for pinned={int(pinned)}")
    if dtype is not None:
        raise ValueError(f"copy_h2d: dtype must be null (raw bytes), got {dtype!r}")


def nvme_read_family(direct: float | str) -> str:
    return "nvme_read.direct" if direct else "nvme_read.buffered"


def _check_nvme_read(dtype: str | None, params: dict[str, int | float | str]) -> None:
    n, direct = params.get("bytes"), params.get("direct")
    if not _whole(n) or n <= 0:
        raise ValueError(
            f"nvme_read: param 'bytes' must be a positive integer, got {n!r}"
        )
    if not _whole(direct) or direct not in (0, 1):
        raise ValueError(f"nvme_read: param 'direct' must be 0 or 1, got {direct!r}")
    want = nvme_read_family(direct)
    if params.get("family", want) != want:
        raise ValueError(f"nvme_read: family must be {want!r} for direct={int(direct)}")
    if dtype is not None:
        raise ValueError(f"nvme_read: dtype must be null (raw bytes), got {dtype!r}")


OFFLOAD_METRICS = ("tok_s", "pp_tok_s")


def _check_moe_offload(dtype: str | None, params: dict[str, int | float | str]) -> None:
    for key, low in (("expert_bytes", 1), ("dense_bytes", 0), ("moe_cache_mib", 0)):
        v = params.get(key)
        if not _whole(v) or v < low:
            raise ValueError(
                f"moe_offload_decode: param {key!r} must be an integer >= {low}, got {v!r}"
            )
    for key in ("resident_share", "cpu_share"):
        v = params.get(key)
        if isinstance(v, bool) or not isinstance(v, int | float) or not 0 <= v <= 1:
            raise ValueError(
                f"moe_offload_decode: param {key!r} must be a number in [0, 1], got {v!r}"
            )
    if params.get("metric") not in OFFLOAD_METRICS:
        raise ValueError(
            f"moe_offload_decode: param 'metric' must be one of {OFFLOAD_METRICS}"
        )
    if dtype is not None:
        raise ValueError(
            "moe_offload_decode: dtype must be null (the quant is a param)"
        )


# ---------------------------------------------------------------- prediction


class Metric(_Strict):
    name: str
    better: Literal["lower", "higher"]


class PredictorRef(_Strict):
    name: str
    version: str
    tier: PredictorTier

    @model_validator(mode="after")
    def _allowed_pair(self) -> PredictorRef:
        # v3 section 4.1: eff_transfer is a rough prior and may never be promoted. Issue #17:
        # the rule is a list of allowed (name, tier) pairs, not one exact name.
        if (self.name, self.tier) not in ALLOWED_PREDICTORS:
            allowed = ", ".join(f"{n}:{t}" for n, t in sorted(ALLOWED_PREDICTORS))
            raise ValueError(
                f"predictor {self.name!r} with tier {self.tier!r} is not an allowed pair "
                f"({allowed}); eff_transfer must carry tier rough_prior (never default)"
            )
        return self


class PredictionInputs(_Strict):
    src_card: str
    dst_card: str
    history_cutoff_utc: UtcStamp
    # target instruction class the predictor expects (used by settle to compare with
    # the observed kernel class, v3 S6 check 1). Not in the plan text; see report.
    expected_instr_class: InstrClass | None = None


class Prediction(_Strict):
    schema_: Literal["chipcast.prediction/v1"] = Field(
        default=PRED_SCHEMA, alias="schema"
    )
    pred_id: Sha256Hex
    suite: str
    workload_id: str
    klass: Klass = Field(alias="class")
    kind: Kind
    metric: Metric
    chip: str
    predictor: PredictorRef
    transfer_mode: TransferMode
    held_out: bool
    inputs: PredictionInputs
    point: float
    low: float
    high: float
    interval: float = Field(gt=0, lt=1)
    author: Literal["tool", "owner"]
    created_utc: UtcStamp
    instr_match: InstrMatch
    slice: Slice
    precondition_reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _rules(self, info: ValidationInfo) -> Prediction:
        if not (self.low <= self.point <= self.high):
            raise ValueError("need low <= point <= high")
        if self.point <= 0:
            raise ValueError("point must be positive")
        if self.slice == "out" and not self.precondition_reasons:
            raise ValueError("slice=out needs at least one precondition reason")
        if self.slice == "in" and self.precondition_reasons:
            raise ValueError("slice=in must have no failed precondition reasons")
        if self.slice == "in" and self.instr_match != "same":
            raise ValueError("slice=in needs instr_match=same (check 1 of the slice)")
        if self.predictor.tier == "rough_prior" and self.slice != "in":
            raise ValueError(
                "eff_transfer abstains outside the slice; it cannot write a record"
            )
        if (
            self.predictor.tier == "rough_prior"
            and self.inputs.expected_instr_class is None
        ):
            raise ValueError(
                "a rough_prior prediction must state inputs.expected_instr_class "
                "(without it the precondition can never be checked)"
            )
        skip = (info.context or {}).get("skip_id_check")
        if not skip and self.pred_id != self.compute_id():
            raise ValueError("pred_id does not match the canonical body")
        return self

    def compute_id(self) -> str:
        """sha256 of the canonical body as it was STORED, without `pred_id`.

        Only the fields that were present in the stored record are hashed (`exclude_unset`).
        A field added to the schema later is absent from every old record, so it is not part of
        an old record's hash and an old `pred_id` still verifies (issue #17, review P2-6).
        `make_prediction` marks every field as set when it creates a record, so a new record
        hashes everything it writes.
        """
        body = self.model_dump(by_alias=True, mode="json", exclude_unset=True)
        body.pop("pred_id", None)
        return sha256_hex(canonical_bytes(body))

    def semantic_id(self) -> str:
        """sha256 of the body with EVERY field written out (defaults included), without `pred_id`.

        Two records that mean the same thing share this id even when one of them omits an
        optional field and so has a different `pred_id` (review P1-6). It is not stored anywhere.
        """
        body = self.model_dump(by_alias=True, mode="json")
        body.pop("pred_id", None)
        return sha256_hex(canonical_bytes(body))


def make_prediction(data: dict[str, Any]) -> Prediction:
    """Validate `data` (any key spelling) and fill `pred_id`.

    The record is rebuilt from its full dump first, so every field (defaults too) counts as
    present: what `dump()` writes to disk is exactly what `compute_id` hashed.
    """
    data = {k: v for k, v in data.items() if k != "pred_id"}
    data["pred_id"] = GENESIS_SHA256
    ctx = {"skip_id_check": True}
    full = Prediction.model_validate(data, context=ctx).dump()
    p = Prediction.model_validate(full, context=ctx)
    return p.model_copy(update={"pred_id": p.compute_id()})


# ---------------------------------------------------------------- measurement


class EnvInfo(_Strict):
    gpu_name: str
    driver: str
    cuda: str
    torch: str
    cublas: str
    sm_clock_mhz: int
    mem_clock_mhz: int
    power_limit_w: float
    temp_c: float
    throttle_reasons: str
    clocks_locked: bool
    ncu_available: bool
    # The SM clock read while the GPU was busy with this workload (issue #7; GEMM lines only).
    # Absent on lines from before this field and on lines whose workload was too short to read.
    loaded_sm_clock_mhz: int | None = None
    loaded_throttle_reasons: str | None = None
    loaded_busy_ms: float | None = None
    # GPU load read just before the suite started (issue #71): the highest of a few samples of
    # GPU 0. `gpu_gate` is idle, busy_overridden or not_checked; `contaminated` is true only when
    # the run was started over a busy GPU on purpose, and null when the load was not checked.
    # Absent on lines from before this field.
    pre_gpu_util: float | None = None
    pre_mem_used_mib: float | None = None
    gpu_gate: Literal["idle", "busy_overridden", "not_checked"] | None = None
    contaminated: bool | None = None
    loaded_pcie_link_gen: int | None = None
    loaded_pcie_link_width: int | None = None
    pcie_link_gen_max: int | None = None
    pcie_link_width_max: int | None = None


class Kernel(_Strict):
    name: str
    grid: Annotated[list[int], Field(min_length=3, max_length=3)]
    block: Annotated[list[int], Field(min_length=3, max_length=3)]
    instr_class: InstrClass


class ProviderJob(_Strict):
    provider: ProviderName
    job_id: str
    api: str


class Measurement(_Strict):
    schema_: Literal["chipcast.measurement/v1"] = Field(
        default=MEAS_SCHEMA, alias="schema"
    )
    run_id: str
    chip: str
    provider: ProviderName
    workload_id: str
    value: float
    iqr: Annotated[list[float], Field(min_length=2, max_length=2)]
    iters: int
    warmup: int
    freeze_id: str
    freeze_sha: str
    start_utc_self: UtcStamp  # informational only (v3 section 4.1)
    end_utc: UtcStamp
    env: EnvInfo
    anomaly: str | None = None
    provider_job: ProviderJob
    kernels: list[Kernel] = Field(default_factory=list)
    order_witness: OrderWitness
    timing: Literal["cuda_events/v1", "cuda_graph/v1"] | None = None
    graph_calls: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _rules(self) -> Measurement:
        if self.provider != self.provider_job.provider:
            raise ValueError("provider and provider_job.provider differ")
        if self.provider == "pc4090" and self.order_witness != "self":
            raise ValueError("pc4090 records are order_witness=self")
        if (self.provider == "pc4090") != (self.chip == "rtx4090"):
            raise ValueError(
                "provider pc4090 and chip rtx4090 go together (the own machine is "
                "the only rtx4090, and it measures nothing else)"
            )
        if self.value <= 0:
            raise ValueError("value must be positive")
        # issue #71: a run over a busy or unchecked GPU is written, never scored. `settle`
        # validates each line with this class and names the reason.
        if self.env.contaminated is True or self.env.gpu_gate == "busy_overridden":
            raise ValueError(
                "contaminated run: the GPU was busy with another job when it started "
                "(env.contaminated); it is not scored"
            )
        if self.env.gpu_gate == "not_checked":
            raise ValueError(
                "GPU load was not checked before this run (env.gpu_gate=not_checked); "
                "it is not scored"
            )
        graph = self.timing == "cuda_graph/v1"
        if graph != (self.graph_calls is not None):
            raise ValueError("timing cuda_graph/v1 needs graph_calls, and only it does")
        if graph:
            raise ValueError(
                "graph-timed line (timing cuda_graph/v1): every freeze is scored on event "
                "timing, so settle never compares it (issue #41)"
            )
        return self


# ---------------------------------------------------------------- manifest


class ManifestFile(_Strict):
    path: str
    sha256: Sha256Hex


class CalibratedFrom(_Strict):
    """A measurement (run + workload) that may calibrate this freeze's `calibrated` predictions."""

    run_id: str
    workload_id: str


class ManifestAbstention(_Strict):
    """A predictor declined a workload at freeze time. Stamped, so it cannot be added later."""

    workload_id: str
    predictor: str
    failed_checks: list[str]


class Manifest(_Strict):
    schema_: Literal["chipcast.manifest/v1"] = Field(
        default=MANIFEST_SCHEMA, alias="schema"
    )
    freeze_id: str
    files: list[ManifestFile]
    pred_ids: list[Sha256Hex]
    calibration_points: list[str]
    # measurements this freeze's calibrated predictions were fitted on (empty: zero_shot only)
    calibrated_from: list[CalibratedFrom] = Field(default_factory=list)
    # abstentions made at freeze time (additive field; absent in older manifests = none).
    # `ledger/abstentions.jsonl` may hold only rows that this list names.
    abstentions: list[ManifestAbstention] = Field(default_factory=list)
    prev_manifest_sha256: Sha256Hex
    git_parent: str
    # sha256 of `suites/<suite>.yaml` at freeze time, for a suite other than the built-in v0
    # (whose families come from the code). Report time refuses a suite file that no longer
    # matches (review P2-5). Written only when set, so older manifests stay byte-identical.
    suite_sha256: Sha256Hex | None = None

    def dump(self) -> dict[str, Any]:
        d = super().dump()
        if d.get("suite_sha256") is None:
            d.pop("suite_sha256", None)
        return d

    @field_validator("freeze_id")
    @classmethod
    def _freeze_id_shape(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.\d{8}T\d{6}", v):
            raise ValueError("freeze_id must be <suite>.<chip>.<yyyymmddThhmmss>")
        return v


# ---------------------------------------------------------------- settlement


class CheckResult(_Strict):
    name: str
    ok: bool
    detail: str


class MeasurementRef(_Strict):
    run_id: str
    chip: str
    workload_id: str


class Settlement(_Strict):
    schema_: Literal["chipcast.settlement/v1"] = Field(
        default=SETTLE_SCHEMA, alias="schema"
    )
    pred_id: Sha256Hex
    freeze_id: str
    measurement: MeasurementRef
    checks: list[CheckResult]
    ok: bool  # "valid record", never "accurate prediction"
    signed_pct_error: float
    abs_pct_error: float
    in_interval: bool
    held_out: bool
    tier: ChipTier
    t_freeze_tsa: UtcStamp | None
    t_start_provider: UtcStamp | None
    t_end_tsa: UtcStamp | None
    order_witness: OrderWitness
    instr_match_observed: InstrMatch
    slice: Slice
    precondition_violated: bool = False
    # sha256 of the stored raw provider answer that proved the start time (None: no such proof)
    provider_raw_sha256: Sha256Hex | None = None
    # True only when the order check passed on a provider witness (start more than 60 s after
    # the freeze). Additive (issue #17): absent in older rows (None), which readers derive from
    # `ok` and `order_witness`. A rented-chip row with this False means go-bar item 1 fails.
    order_proven: bool | None = None
    prev_sha256: Sha256Hex
    sha256: Sha256Hex


# ---------------------------------------------------------------- sources.jsonl row

SOURCE_ID_RE = re.compile(
    r"^(arxiv:(\d{4}\.\d{4,5}|[a-z\-]+(\.[A-Z]{2})?/\d{7})"
    r"|gh:[^/\s]+/[^/\s]+(/[^\s]+)?"
    r"|doi:10\.\S+"
    r"|x:\d+"
    r"|url:[0-9a-f]{12})$"
)


class SourceRow(_Strict):
    """One line of `research/sources.jsonl`. Field order here IS the key order on disk."""

    id: str
    score: int = Field(ge=0, le=100)
    summary: str
    year: int = Field(ge=1990, le=2100)
    label: str
    language: str
    link: str
    status: SourceStatus
    added_date: DateStr
    source_run: str

    @field_validator("id")
    @classmethod
    def _id_shape(cls, v: str) -> str:
        if not SOURCE_ID_RE.match(v):
            raise ValueError(f"id {v!r} is not a dedupe key")
        return v

    @field_validator("link")
    @classmethod
    def _link_shape(cls, v: str) -> str:
        if not re.match(r"^https?://\S+$", v):
            raise ValueError("link must be an http(s) URL without spaces")
        return v

    def to_line(self) -> str:
        """Canonical line: fixed key order, compact, ensure_ascii=False, no newline."""
        return json.dumps(
            self.model_dump(mode="json"),
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )

    @classmethod
    def from_line(cls, line: str) -> SourceRow:
        """Parse one line. Refuses a line that is not byte-identical to its canonical form."""
        if "\n" in line or "\r" in line:
            raise ValueError("a source line must not contain a line break")
        row = cls.model_validate(json.loads(line))
        if row.to_line() != line:
            raise ValueError(
                "source line is not in canonical form (key order, spacing, escapes)"
            )
        return row


def parse_sources_text(text: str) -> list[SourceRow]:
    """Whole `sources.jsonl`: LF only, one canonical row per line, final LF."""
    if "\r" in text:
        raise ValueError("sources.jsonl must use LF line endings")
    if text and not text.endswith("\n"):
        raise ValueError("sources.jsonl must end with a newline")
    return [SourceRow.from_line(line) for line in text.split("\n")[:-1]] if text else []


def render_sources(rows: list[SourceRow]) -> str:
    return "".join(r.to_line() + "\n" for r in rows)


def resolve_sources(rows: list[SourceRow]) -> dict[str, SourceRow]:
    """Event-style file: the last line per id wins (v3 section 4.3)."""
    out: dict[str, SourceRow] = {}
    for r in rows:
        out[r.id] = r
    return out
