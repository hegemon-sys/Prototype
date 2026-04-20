"""End-to-end pipeline tests — parse, map, run, event log, determinism."""

import hashlib
import json
from pathlib import Path

from ssot_sim.executor import run as run_executor
from ssot_sim.mapper import map_to_abstract
from ssot_sim.parser import parse_bpmn
from ssot_sim.results import build_event_log, build_summary


SAMPLE = Path(__file__).parent.parent / "samples" / "procurement.bpmn"


def _run_pipeline():
    tables = parse_bpmn(SAMPLE)
    model = map_to_abstract(tables)
    trace = run_executor(model)
    event_log = build_event_log(trace)
    summary = build_summary(event_log)
    return event_log, summary


def test_pipeline_produces_non_empty_event_log():
    event_log, summary = _run_pipeline()
    assert not event_log.empty
    assert summary["cases"] > 0


def test_event_log_has_required_columns():
    event_log, _ = _run_pipeline()
    required = {"case_id", "activity_id", "activity_name", "start_time",
                "end_time", "resource_id", "scenario_id", "replication"}
    assert required.issubset(set(event_log.columns))


def test_event_log_is_deterministic():
    log_a, _ = _run_pipeline()
    log_b, _ = _run_pipeline()
    csv_a = log_a.to_csv(index=False, lineterminator="\n").encode()
    csv_b = log_b.to_csv(index=False, lineterminator="\n").encode()
    assert hashlib.sha256(csv_a).hexdigest() == hashlib.sha256(csv_b).hexdigest()


def test_summary_json_serialisable():
    _, summary = _run_pipeline()
    json.dumps(summary)  # must not raise
    assert "cycle_time" in summary
    assert "resource_utilization" in summary
