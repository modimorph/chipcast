from __future__ import annotations

import pytest
from conftest import make_meas, make_pred, measurement_dict, prediction_dict
from pydantic import ValidationError

from chipcast.schema import (
    Card,
    CardField,
    Manifest,
    Prediction,
    SourceRow,
    canonical_json,
    make_prediction,
    parse_sources_text,
    render_sources,
    resolve_sources,
)

# ---------------------------------------------------------------- prediction


def test_prediction_roundtrip_and_id():
    p = make_pred()
    again = Prediction.model_validate(p.dump())
    assert again == p
    assert p.pred_id == p.compute_id()


def test_pred_id_changes_with_body():
    assert make_pred(point=1.0).pred_id != make_pred(point=1.01, high=1.3).pred_id


def test_edited_prediction_fails_id_check():
    d = make_pred().dump()
    d["point"] = 1.05
    with pytest.raises(ValidationError, match="pred_id"):
        Prediction.model_validate(d)


def test_unknown_field_rejected():
    with pytest.raises(ValidationError):
        make_prediction(prediction_dict(extra_field=1))


@pytest.mark.parametrize(
    "over",
    [
        {"low": 1.1},  # low > point
        {"high": 0.9},  # high < point
        {"point": 0.0, "low": 0.0, "high": 0.0},
        {"interval": 1.0},
        {"class": "unknown"},
        {"transfer_mode": "other"},
        {"instr_match": "maybe"},
        {"created_utc": "2026-11-17 10:00"},
        {"slice": "out", "precondition_reasons": []},
        {"slice": "in", "instr_match": "same", "precondition_reasons": ["x"]},
        {"slice": "in", "instr_match": "differs", "precondition_reasons": []},
    ],
)
def test_invalid_prediction(over):
    with pytest.raises(ValidationError):
        make_prediction(prediction_dict(**over))


def test_slice_in_valid():
    p = make_pred(slice="in", instr_match="same", precondition_reasons=[])
    assert p.slice == "in"


def test_rough_prior_can_never_be_default():
    ok = {
        "predictor": {"name": "eff_transfer", "version": "x", "tier": "rough_prior"},
        "slice": "in",
        "instr_match": "same",
        "precondition_reasons": [],
        # P1-6: a rough_prior prediction must state the class it expects
        "inputs": {
            "src_card": "a",
            "dst_card": "b",
            "history_cutoff_utc": "2026-11-17T10:00:00Z",
            "expected_instr_class": "mma_sync",
        },
    }
    assert make_pred(**ok).predictor.tier == "rough_prior"
    for tier in ("default", "candidate", "baseline"):
        bad = dict(ok, predictor={"name": "eff_transfer", "version": "x", "tier": tier})
        with pytest.raises(ValidationError, match="rough_prior"):
            make_prediction(prediction_dict(**bad))


def test_eff_transfer_cannot_write_out_of_slice_record():
    with pytest.raises(ValidationError, match="abstains"):
        make_pred(
            predictor={"name": "eff_transfer", "version": "x", "tier": "rough_prior"}
        )


def test_canonical_json_is_key_order_independent():
    assert canonical_json({"b": 1, "a": [1, 2]}) == canonical_json(
        {"a": [1, 2], "b": 1}
    )
    with pytest.raises(ValueError):
        canonical_json({"a": float("nan")})


# ---------------------------------------------------------------- measurement


def test_measurement_valid_and_new_fields():
    m = make_meas()
    assert m.provider_job.job_id == "ap-123"
    assert m.kernels[0].instr_class == "wgmma"
    assert m.start_utc_self.endswith("Z")


def test_measurement_old_start_utc_name_rejected():
    d = measurement_dict()
    d["start_utc"] = d.pop("start_utc_self")
    with pytest.raises(ValidationError):
        make_meas(**{k: v for k, v in d.items() if k not in ("schema",)})


@pytest.mark.parametrize(
    "over",
    [
        {"provider": "runpod"},  # differs from provider_job.provider
        {"value": 0},
        {"iqr": [1.0]},
        {"order_witness": "someone"},
        {
            "provider": "pc4090",
            "order_witness": "provider",
            "provider_job": {"provider": "pc4090", "job_id": "x", "api": "ssh"},
        },
        {
            "kernels": [
                {"name": "k", "grid": [1, 1], "block": [1, 1, 1], "instr_class": "none"}
            ]
        },
        {
            "kernels": [
                {"name": "k", "grid": [1, 1, 1], "block": [1, 1, 1], "instr_class": "x"}
            ]
        },
    ],
)
def test_invalid_measurement(over):
    with pytest.raises(ValidationError):
        make_meas(**over)


def test_measurement_env_fields_required():
    d = measurement_dict()
    del d["env"]["cublas"]
    with pytest.raises(ValidationError):
        make_meas(env=d["env"])


# ---------------------------------------------------------------- manifest


def test_manifest_shape():
    m = Manifest.model_validate(
        {
            "schema": "chipcast.manifest/v1",
            "freeze_id": "v0.h100_sxm.20261117T100000",
            "files": [
                {
                    "path": "ledger/predictions/2026-11/v0.h100_sxm.spec_roofline.json",
                    "sha256": "a" * 64,
                }
            ],
            "pred_ids": ["b" * 64],
            "calibration_points": ["gemm_bf16.1024x1024x1024"],
            "prev_manifest_sha256": "0" * 64,
            "git_parent": "c" * 40,
        }
    )
    assert m.calibration_points == ["gemm_bf16.1024x1024x1024"]
    bad = m.dump()
    bad["freeze_id"] = "nonsense"
    with pytest.raises(ValidationError):
        Manifest.model_validate(bad)


# ---------------------------------------------------------------- card


def _cf(value=1.0, **kw):
    return {
        "value": value,
        "provenance": "spec",
        "source": "https://x.test/ds.pdf",
        "date": "2026-11-17",
        "verified": False,
        **kw,
    }


def test_card_field_non_null_needs_source():
    with pytest.raises(ValidationError):
        CardField(value=1.0, provenance="spec")
    assert CardField(value=None, provenance="spec").value is None


def test_card_model():
    null = {
        "value": None,
        "provenance": "spec",
        "source": None,
        "date": None,
        "verified": False,
    }
    card = Card.model_validate(
        {
            "chip": "x",
            "name": "X",
            "arch": "sm_89",
            "mem_bandwidth_gb_s": _cf(1008.0),
            "sm_count": _cf(128),
            "l2_mib": _cf(72),
            "boost_clock_mhz": _cf(2520),
            "peak_tflops": {"bf16": null, "fp8": null, "fp4": null, "int8": null},
            "features": {
                "tma": _cf(False),
                "wgmma": _cf(False),
                "tcgen05": _cf(False),
                "fp4": _cf(False),
                "nvlink": _cf(False),
            },
        }
    )
    assert len(card.iter_fields()) == 13
    with pytest.raises(ValidationError):
        Card.model_validate({**card.dump(), "chip_typo": 1})


# ---------------------------------------------------------------- source rows (v3 S3 check)

BASE = (
    '{"id":"arxiv:2405.05465","score":95,"summary":"%s","year":2024,"label":"paper",'
    '"language":"English","link":"https://arxiv.org/abs/2405.05465","status":"seed",'
    '"added_date":"2026-11-17","source_run":"seed-2026-11-17"}'
)

SOURCE_LINES = [
    BASE % "Vidur is a simulator; under 9% error.",
    BASE % "a | b | c: a literal pipe round-trips",
    BASE % 'quotes \\"inside\\" and a backslash \\\\ and a tab \\t',
    BASE % "Japanese text 日本語 and an arrow → and an accent é kept as UTF-8",
    BASE % "",
    BASE.replace("arxiv:2405.05465", "gh:ai-dynamo/aisimulate") % "repo row",
    BASE.replace("arxiv:2405.05465", "gh:a/b/subtool").replace('"seed"', '"adopted"')
    % "x",
    BASE.replace("arxiv:2405.05465", "x:2098775822136168920").replace(
        '"paper"', '"X post"'
    )
    % "x row",
    BASE.replace("arxiv:2405.05465", "url:0123456789ab") % "u",
    BASE.replace("arxiv:2405.05465", "doi:10.1145/3600006.3613165") % "d",
]


@pytest.mark.parametrize("line", SOURCE_LINES)
def test_source_line_reserializes_byte_identical(line):
    row = SourceRow.from_line(line)
    assert row.to_line() == line
    assert row.to_line().encode("utf-8") == line.encode("utf-8")


def test_sources_file_roundtrip_bytes():
    text = "".join(line + "\n" for line in SOURCE_LINES)
    rows = parse_sources_text(text)
    assert len(rows) == len(SOURCE_LINES)
    assert render_sources(rows).encode("utf-8") == text.encode("utf-8")


def test_source_key_order_is_fixed():
    keys = list(SourceRow.from_line(SOURCE_LINES[0]).model_dump())
    assert keys == [
        "id",
        "score",
        "summary",
        "year",
        "label",
        "language",
        "link",
        "status",
        "added_date",
        "source_run",
    ]


def test_noncanonical_source_lines_refused():
    good = SOURCE_LINES[0]
    spaced = good.replace('","', '", "')
    reordered = (
        '{"score":95,"id":"arxiv:2405.05465","summary":"x","year":2024,"label":"paper",'
        '"language":"English","link":"https://arxiv.org/abs/2405.05465","status":"seed",'
        '"added_date":"2026-11-17","source_run":"s"}'
    )
    escaped_unicode = SOURCE_LINES[3].replace("日本語", "\\u65e5\\u672c\\u8a9e")
    for bad in (spaced, reordered, escaped_unicode, good + "\r"):
        with pytest.raises(ValueError):
            SourceRow.from_line(bad)
    with pytest.raises(ValueError):
        parse_sources_text("".join(line + "\n" for line in SOURCE_LINES).rstrip("\n"))
    with pytest.raises(ValueError):
        parse_sources_text(good + "\r\n")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.replace("arxiv:2405.05465", "arxiv:2405.05465v2"),
        lambda s: s.replace('"score":95', '"score":101'),
        lambda s: s.replace('"status":"seed"', '"status":"new"'),
        lambda s: s.replace("https://arxiv.org", "ftp://arxiv.org"),
        lambda s: s.replace('"year":2024', '"year":"2024"'),
        lambda s: s.replace("}", ',"extra":1}'),
    ],
)
def test_invalid_source_rows(mutate):
    with pytest.raises(ValueError):
        SourceRow.from_line(mutate(SOURCE_LINES[0]))


def test_last_line_per_id_wins():
    a = SourceRow.from_line(SOURCE_LINES[0])
    b = SourceRow.from_line(SOURCE_LINES[0].replace('"seed"', '"adopted"'))
    assert resolve_sources([a, b])[a.id].status == "adopted"
