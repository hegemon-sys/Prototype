from pathlib import Path

from ssot_sim.executor import run as run_executor
from ssot_sim.mapper import map_to_abstract
from ssot_sim.parser import parse_bpmn
from ssot_sim.results import build_event_log, build_summary


SAMPLE = Path(__file__).parent.parent / "samples" / "mvp_minimal.bpmn"


def test_parser_extracts_documents_and_manual_actions():
    tables = parse_bpmn(SAMPLE)
    assert not tables.documents.empty
    assert not tables.manual_actions.empty
    assert "Task_ManualApprove" in tables.manual_actions["activity_id"].tolist()


def test_summary_contains_document_and_manual_lists():
    tables = parse_bpmn(SAMPLE)
    model = map_to_abstract(tables)
    trace = run_executor(model)
    summary = build_summary(build_event_log(trace))
    assert "Task_ManualApprove" in summary["manual_actions"]
    assert "Doc_RequestRef" in summary["documents"]
