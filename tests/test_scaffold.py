"""Round-trip test: parse -> scaffold -> fill blanks -> apply-params -> parse.

Uses the existing procurement.bpmn (which already has all parameters) and
synthesises a "missing parameters" variant by stripping the BPSim block
from the parsed Tables, then walking the workflow.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from lxml import etree

from ssot_sim.inject import apply_params
from ssot_sim.namespaces import bpsim
from ssot_sim.parser import parse_bpmn
from ssot_sim.scaffold import (
    SHEET_ACTIVITIES,
    SHEET_ARRIVALS,
    SHEET_RESOURCES,
    SHEET_SCENARIOS,
    SHEET_XOR,
    write_template,
)
from ssot_sim.validator import validate


SAMPLE = Path(__file__).parent.parent / "samples" / "procurement.bpmn"


def _strip_bpsim(bpmn_path: Path, dst: Path) -> Path:
    """Copy the BPMN with all <bpsim:BPSimData> removed — simulates a
    Camunda Modeler export without parameters."""
    tree = etree.parse(str(bpmn_path))
    root = tree.getroot()
    for bpd in list(root.iter(bpsim("BPSimData"))):
        bpd.getparent().remove(bpd)
    dst.write_bytes(etree.tostring(tree, xml_declaration=True, encoding="UTF-8"))
    return dst


def test_scaffold_roundtrip(tmp_path: Path):
    naked = _strip_bpsim(SAMPLE, tmp_path / "naked.bpmn")

    # Confirm validator flags the missing parameters.
    naked_tables = parse_bpmn(naked)
    naked_report = validate(naked_tables)
    assert naked_report.is_blocking()
    assert "R15" in naked_report.parameter_gaps()

    # Generate the scaffold.
    xlsx = tmp_path / "params.xlsx"
    write_template(naked_tables, xlsx)
    assert xlsx.exists()

    # Fill the blanks programmatically (= what a user does in Excel).
    sheets = pd.read_excel(xlsx, sheet_name=None)

    acts = sheets[SHEET_ACTIVITIES].copy()
    acts["distribution"] = "normal"
    acts["mean"] = 300
    acts["stddev"] = 60

    xor = sheets[SHEET_XOR].copy()
    if not xor.empty:
        xor.loc[xor["flow_id"] == "Flow_Check_Approve", "probability"] = 0.8
        xor.loc[xor["flow_id"] == "Flow_Check_Reject", "probability"] = 0.2

    arrivals = sheets[SHEET_ARRIVALS].copy()
    arrivals["distribution"] = "exponential"
    arrivals["mean"] = 600

    resources = sheets[SHEET_RESOURCES].copy()
    if not resources.empty:
        resources["capacity"] = 2
        resources["policy"] = "fifo"

    scenarios = pd.DataFrame([{
        "id": "Scenario_Base", "name": "Base", "duration": 28800,
        "seed": 42, "replications": 5, "warmup": 0, "is_base": True,
    }])

    filled_xlsx = tmp_path / "params_filled.xlsx"
    with pd.ExcelWriter(filled_xlsx, engine="openpyxl") as w:
        acts.to_excel(w, sheet_name=SHEET_ACTIVITIES, index=False)
        xor.to_excel(w, sheet_name=SHEET_XOR, index=False)
        arrivals.to_excel(w, sheet_name=SHEET_ARRIVALS, index=False)
        resources.to_excel(w, sheet_name=SHEET_RESOURCES, index=False)
        scenarios.to_excel(w, sheet_name=SHEET_SCENARIOS, index=False)

    # Inject back into the BPMN.
    out_bpmn = tmp_path / "filled.bpmn"
    apply_params(naked, filled_xlsx, out_bpmn)
    assert out_bpmn.exists()

    # Re-parse and validate — should now pass the blocking rules.
    final_tables = parse_bpmn(out_bpmn)
    final_report = validate(final_tables)
    assert not final_report.is_blocking(), final_report.render()

    # Spot checks on what came through.
    assert final_tables.activities["time_distribution"].notna().all()
    arrivals_evt = final_tables.events[final_tables.events["kind"] == "start"]
    assert arrivals_evt["arrival_distribution"].iloc[0] == "exponential"
    sc = final_tables.scenarios.iloc[0]
    assert int(sc["replications"]) == 5
    assert int(sc["seed"]) == 42


def test_scaffold_lists_missing_items(tmp_path: Path):
    from ssot_sim.scaffold import find_missing

    naked = _strip_bpsim(SAMPLE, tmp_path / "naked2.bpmn")
    naked_tables = parse_bpmn(naked)
    missing = find_missing(naked_tables)
    assert SHEET_ACTIVITIES in missing
    assert len(missing[SHEET_ACTIVITIES]) == 3  # all three procurement tasks
