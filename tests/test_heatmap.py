from pathlib import Path

from openpyxl import load_workbook

from ssot_sim.executor import run as run_executor
from ssot_sim.mapper import map_to_abstract
from ssot_sim.parser import parse_bpmn
from ssot_sim.report import write_report
from ssot_sim.results import build_event_log, build_summary


SAMPLE = Path(__file__).parent.parent / "samples" / "mvp_minimal.bpmn"


def test_summary_has_bottleneck_scores():
    tables = parse_bpmn(SAMPLE)
    model = map_to_abstract(tables)
    trace = run_executor(model)
    summary = build_summary(build_event_log(trace))
    assert summary["bottlenecks"]
    assert "bottleneck_score" in summary["bottlenecks"][0]


def test_report_contains_heatmap_sheet(tmp_path):
    tables = parse_bpmn(SAMPLE)
    model = map_to_abstract(tables)
    trace = run_executor(model)
    event_log = build_event_log(trace)
    summary = build_summary(event_log)
    out = tmp_path / "report.xlsx"
    write_report(event_log, summary, out)
    wb = load_workbook(out)
    assert "Узкие места" in wb.sheetnames
    assert "Артефакты" in wb.sheetnames
