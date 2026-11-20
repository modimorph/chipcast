"""Issue #7 (review S3-S5 P2-3, P2-10; review S9 P2-5): NaN, inf and impossible dates are refused."""

from __future__ import annotations

import datetime as dt
import json
import math

import pytest
from conftest import make_meas, measurement_dict, prediction_dict
from ledger_support import T0, World, no_socket  # noqa: F401
from pydantic import ValidationError
from test_score import cell_of, rec

from chipcast.report import write_report
from chipcast.schema import (
    Card,
    EnvInfo,
    MeasuredValue,
    Measurement,
    Prediction,
    make_prediction,
)
from chipcast.score import NONFINITE_REASON, load_records_counted, score
from chipcast.settle import settle_run

pytestmark = pytest.mark.usefixtures("no_socket")


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_a_non_finite_measurement_value_is_a_validation_error(bad):
    with pytest.raises(ValidationError):
        make_meas(value=bad)
    with pytest.raises(ValidationError):
        make_meas(iqr=[1.0, bad])


def test_nan_in_json_text_is_refused_too():
    text = json.dumps(measurement_dict()).replace('"value": 1.1', '"value": NaN')
    assert "NaN" in text
    with pytest.raises(ValidationError):
        Measurement.model_validate_json(text)


@pytest.mark.parametrize("field", ["point", "low", "high"])
def test_a_non_finite_prediction_number_is_refused(field):
    with pytest.raises(ValidationError):
        make_prediction(prediction_dict(**{field: float("nan")}))
    with pytest.raises(ValidationError):
        make_prediction(prediction_dict(**{field: float("inf")}))


def test_a_non_finite_env_or_card_number_is_refused():
    env = measurement_dict()["env"]
    with pytest.raises(ValidationError):
        EnvInfo.model_validate({**env, "temp_c": float("nan")})
    with pytest.raises(ValidationError):
        MeasuredValue.model_validate(
            {
                "value": float("inf"),
                "run_id": "r",
                "workload_id": "w",
                "source": "s",
                "date": "2026-11-20",
            }
        )


@pytest.mark.parametrize(
    "stamp",
    [
        "2026-13-45T99:99:99Z",
        "2026-02-30T10:00:00Z",
        "2026-11-20T24:00:00Z",
        "2026-11-20T10:60:00Z",
    ],
)
def test_an_impossible_utc_stamp_is_refused_everywhere_it_is_used(stamp):
    with pytest.raises(ValidationError):
        make_meas(end_utc=stamp)
    with pytest.raises(ValidationError):
        make_prediction(prediction_dict(created_utc=stamp))


@pytest.mark.parametrize("day", ["2026-13-45", "2026-02-30", "2026-00-10"])
def test_an_impossible_date_is_refused(day):
    with pytest.raises(ValidationError):
        MeasuredValue.model_validate(
            {
                "value": 1.0,
                "run_id": "r",
                "workload_id": "w",
                "source": "s",
                "date": day,
            }
        )


def test_real_stamps_and_dates_still_pass():
    make_meas(end_utc="2026-11-17T11:05:00.250Z")
    make_prediction(prediction_dict(created_utc="2026-02-28T23:59:59Z"))
    assert Prediction.model_validate(make_prediction(prediction_dict()).dump()).pred_id
    assert Card  # imported so a schema import error shows here


def test_scoring_drops_a_non_finite_record_and_counts_it():
    rows = [rec(i, abs_err=float(i + 1), family=f"fam{i % 6}") for i in range(40)]
    rows[5] = rec(5, abs_err=math.nan, family="fam5")
    cells, dropped = score(rows)
    assert dropped == {NONFINITE_REASON: 1}
    c = cell_of(cells)
    assert c.n == 39
    # the median of the 39 finite errors (1..40 without 6) is 21.0; the NaN used to skew it
    assert c.metrics["mdape_pct"] == 21.0


def test_a_ledger_with_one_nan_row_scores_the_finite_rows_and_reports_one_dropped():
    w = World()
    wids = ("gemm_bf16.4096x4096x4096", "gemm_bf16.2048x2048x2048")
    fr = w.freeze(T0, preds=w.preds(workloads=wids))
    w.measure(
        fr,
        provider_start=T0 + dt.timedelta(seconds=120),
        end=T0 + dt.timedelta(seconds=600),
        values={wids[0]: 1.1, wids[1]: 1.2},
    )
    settle_run(w.led, fr.freeze_id, "run-001", publish=False, net=w.net)
    f = w.led.path("ledger", "measurements", "h100_sxm", "run-001.jsonl")
    lines = f.read_text().splitlines()
    assert '"value":1.2' in lines[1]
    lines[1] = lines[1].replace('"value":1.2', '"value":NaN')
    f.write_text("\n".join(lines) + "\n")
    recs, refused = load_records_counted(w.led)
    assert len(recs) == 1 and refused == {NONFINITE_REASON: 1}
    mp, jp = write_report(w.led, "t", "t")
    assert f"1 x {NONFINITE_REASON}" in mp.read_text()
    assert json.loads(jp.read_text())["excluded"][NONFINITE_REASON] == 1
