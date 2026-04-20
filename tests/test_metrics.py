"""Phase 2 metric tests — self-comparison + perturbed reference."""

from pathlib import Path

import pandas as pd
import pytest

from ssot_sim.executor import run as run_executor
from ssot_sim.mapper import map_to_abstract
from ssot_sim.metrics import (
    CFLS_THRESHOLD,
    CTD_THRESHOLD,
    POSC_THRESHOLD,
    UTILIZATION_DELTA_THRESHOLD,
    WTD_THRESHOLD,
    cfls,
    ctd,
    evaluate_against_thresholds,
    posc,
    resource_utilization_delta,
    wtd,
)
from ssot_sim.parser import parse_bpmn
from ssot_sim.results import build_event_log


SAMPLE = Path(__file__).parent.parent / "samples" / "procurement.bpmn"


def _build_log() -> pd.DataFrame:
    tables = parse_bpmn(SAMPLE)
    model = map_to_abstract(tables)
    trace = run_executor(model)
    return build_event_log(trace)


# --- self-comparison: identical logs ---------------------------------------

def test_self_cfls_equals_one():
    log = _build_log()
    assert cfls(log, log) == pytest.approx(1.0, abs=1e-12)


def test_self_ctd_is_zero():
    log = _build_log()
    assert ctd(log, log) == pytest.approx(0.0, abs=1e-12)


def test_self_wtd_is_zero():
    log = _build_log()
    assert wtd(log, log) == pytest.approx(0.0, abs=1e-12)


def test_self_utilization_delta_is_zero():
    log = _build_log()
    assert resource_utilization_delta(log, log) == pytest.approx(0.0, abs=1e-12)


def test_self_evaluation_passes_all_thresholds():
    log = _build_log()
    report = evaluate_against_thresholds(log, log)
    assert report["overall_passed"]
    for name in ("CFLS", "CTD", "WTD", "UtilizationDelta"):
        assert report[name]["passed"], f"{name} failed against threshold"


# --- perturbed reference: metrics react in the right direction -------------

def test_cfls_drops_when_variants_diverge():
    log = _build_log()
    # Modify the simulated log so half the variants change activity order.
    sim = log.copy()
    flip_cases = sim["case_id"].drop_duplicates().iloc[: len(sim["case_id"].unique()) // 2].tolist()
    flip_mask = sim["case_id"].isin(flip_cases) & (sim["activity_id"] == "Task_Approve")
    sim.loc[flip_mask, "activity_id"] = "Task_PlaceOrder_Variant"
    score = cfls(sim, log)
    assert score < 1.0
    # And the unmodified self-comparison stays at 1.
    assert cfls(log, log) == pytest.approx(1.0)


def test_ctd_grows_when_cycle_times_shifted():
    log = _build_log()
    sim = log.copy()
    # Shift every end-time later by 50% of the mean cycle so cycle times grow.
    cycle_mean = (log.groupby("case_id")["end_time"].max() - log.groupby("case_id")["start_time"].min()).mean()
    shift = 0.5 * cycle_mean
    sim["end_time"] = sim["end_time"] + shift
    distance = ctd(sim, log)
    assert distance > 0.1, f"expected meaningful CTD increase, got {distance}"


def test_utilization_delta_grows_when_busy_time_changes():
    log = _build_log()
    sim = log.copy()
    # Halve every activity duration -> utilization drops, delta > 0.
    sim["end_time"] = sim["start_time"] + 0.5 * (sim["end_time"] - sim["start_time"])
    delta = resource_utilization_delta(sim, log)
    assert delta > 0.0


def test_thresholds_have_expected_values():
    assert CFLS_THRESHOLD == 0.8
    assert CTD_THRESHOLD == 0.2
    assert WTD_THRESHOLD == 0.2
    assert UTILIZATION_DELTA_THRESHOLD == 0.15


def test_posc_returns_similarity_score():
    log = _build_log()
    assert posc(log, log) == pytest.approx(1.0, abs=1e-12)


def test_evaluation_includes_posc_threshold():
    log = _build_log()
    report = evaluate_against_thresholds(log, log)
    assert "POSC" in report
    assert report["POSC"]["threshold"] == POSC_THRESHOLD
    assert report["POSC"]["passed"]
