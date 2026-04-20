from pathlib import Path

from ssot_sim.executor import run as run_executor
from ssot_sim.mapper import map_to_abstract
from ssot_sim.parser import parse_bpmn
from ssot_sim.results import build_event_log, build_summary


SAMPLE = Path(__file__).parent.parent / "samples" / "mvp_minimal.bpmn"


def test_ncases_mode_runs_exact_target():
    tables = parse_bpmn(SAMPLE)
    tables.scenarios.loc[:, "replications"] = 1
    tables.scenarios.loc[:, "run_mode"] = "ncases"
    tables.scenarios.loc[:, "target_cases"] = 7
    model = map_to_abstract(tables)
    trace = run_executor(model)
    summary = build_summary(build_event_log(trace))
    assert summary["cases"] == 7


def test_throughput_until_n_mode_runs_exact_target():
    tables = parse_bpmn(SAMPLE)
    # Throughput mode needs a stream of arrivals.
    start_mask = tables.events["kind"] == "start"
    tables.events.loc[start_mask, "arrival_distribution"] = "exponential"
    tables.events.loc[start_mask, "arrival_params"] = '{"mean": 30.0}'
    tables.scenarios.loc[:, "replications"] = 1
    tables.scenarios.loc[:, "run_mode"] = "throughput_until_n"
    tables.scenarios.loc[:, "target_cases"] = 12
    model = map_to_abstract(tables)
    trace = run_executor(model)
    summary = build_summary(build_event_log(trace))
    assert summary["cases"] == 12
