from pathlib import Path

from ssot_sim.executor import run as run_executor
from ssot_sim.mapper import map_to_abstract
from ssot_sim.parser import parse_bpmn
from ssot_sim.results import build_event_log, build_summary
from ssot_sim.validator import validate


SAMPLE = Path(__file__).parent.parent / "samples" / "phase3_constructs.bpmn"


def test_phase3_runtime_emits_boundary_and_parallel_metadata():
    tables = parse_bpmn(SAMPLE)
    report = validate(tables)
    assert not report.is_blocking(), report.render()

    model = map_to_abstract(tables)
    trace = run_executor(model)
    event_log = build_event_log(trace)
    summary = build_summary(event_log)

    assert summary["cases"] == 2
    assert "parallelism" in summary
    assert summary["parallelism"]["max_concurrent_tokens"] >= 1
    assert {"token_id", "mi_index", "loop_iteration", "boundary_event_id"}.issubset(event_log.columns)
    assert (event_log["activity_id"] == "Boundary_Timer_Main").any()
