"""Shared builders for schema, ledger, freeze and settle tests."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from chipcast.schema import Measurement, Prediction, make_prediction

ENV = {
    "gpu_name": "NVIDIA H100 80GB HBM3",
    "driver": "560.35",
    "cuda": "12.6",
    "torch": "2.5.1",
    "cublas": "12.6.4.1",
    "sm_clock_mhz": 1980,
    "mem_clock_mhz": 2619,
    "power_limit_w": 700.0,
    "temp_c": 41.0,
    "throttle_reasons": "0x0",
    "clocks_locked": False,
    "ncu_available": False,
}


def prediction_dict(**over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "schema": "chipcast.prediction/v1",
        "suite": "v0",
        "workload_id": "gemm_bf16.4096x4096x4096",
        "class": "transferable",
        "kind": "gemm",
        "metric": {"name": "time_ms", "better": "lower"},
        "chip": "h100_sxm",
        "predictor": {
            "name": "spec_roofline",
            "version": "abc1234",
            "tier": "baseline",
        },
        "transfer_mode": "zero_shot",
        "held_out": True,
        "inputs": {
            "src_card": "cards/rtx4090.yaml@abc1234",
            "dst_card": "cards/h100_sxm.yaml@abc1234",
            "history_cutoff_utc": "2026-11-17T10:00:00Z",
        },
        "point": 1.0,
        "low": 0.8,
        "high": 1.25,
        "interval": 0.8,
        "author": "tool",
        "created_utc": "2026-11-17T10:00:00Z",
        "instr_match": "differs",
        "slice": "out",
        "precondition_reasons": ["instr_class differs: wgmma vs mma_sync"],
    }
    d = copy.deepcopy(d)
    d.update(over)
    return d


def make_pred(**over: Any) -> Prediction:
    return make_prediction(prediction_dict(**over))


def measurement_dict(**over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "schema": "chipcast.measurement/v1",
        "run_id": "run-001",
        "chip": "h100_sxm",
        "provider": "modal",
        "workload_id": "gemm_bf16.4096x4096x4096",
        "value": 1.1,
        "iqr": [1.05, 1.15],
        "iters": 50,
        "warmup": 10,
        "freeze_id": "v0.h100_sxm.20261117T100000",
        "freeze_sha": "0" * 40,
        "start_utc_self": "2026-11-17T11:00:00Z",
        "end_utc": "2026-11-17T11:05:00Z",
        "env": dict(ENV),
        "anomaly": None,
        "provider_job": {
            "provider": "modal",
            "job_id": "ap-123",
            "api": "modal app list --json",
        },
        "kernels": [
            {
                "name": "sm90_xmma_gemm_bf16",
                "grid": [132, 1, 1],
                "block": [128, 1, 1],
                "instr_class": "wgmma",
            }
        ],
        "order_witness": "provider",
    }
    d = copy.deepcopy(d)
    d.update(over)
    return d


def make_meas(**over: Any) -> Measurement:
    return Measurement.model_validate(measurement_dict(**over))


@pytest.fixture
def pred_dict() -> dict[str, Any]:
    return prediction_dict()
