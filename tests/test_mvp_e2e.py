from pathlib import Path

from ssot_sim.executor import run as run_executor
from ssot_sim.mapper import map_to_abstract
from ssot_sim.parser import parse_bpmn
from ssot_sim.results import build_event_log, build_summary
from ssot_sim.validator import validate


SAMPLE = Path(__file__).parent.parent / "samples" / "mvp_minimal.bpmn"


def test_mvp_minimal_end_to_end():
    tables = parse_bpmn(SAMPLE)
    report = validate(tables)
    assert not report.is_blocking(), report.render()

    model = map_to_abstract(tables)
    trace = run_executor(model)
    event_log = build_event_log(trace)
    summary = build_summary(event_log)

    assert not event_log.empty
    assert summary["cases"] == 100
    assert {"is_manual", "document_ids", "resource_capacity"}.issubset(set(event_log.columns))
    assert "throughput" in summary
