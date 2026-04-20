"""Validator tests — positive case + a few synthetic negatives."""

from pathlib import Path

import pandas as pd

from ssot_sim.model.tables import create_empty_tables
from ssot_sim.parser import parse_bpmn
from ssot_sim.validator import validate


SAMPLE = Path(__file__).parent.parent / "samples" / "procurement.bpmn"
PHASE3_SAMPLE = Path(__file__).parent.parent / "samples" / "phase3_constructs.bpmn"


def test_sample_passes_blocking_rules():
    tables = parse_bpmn(SAMPLE)
    report = validate(tables)
    assert not report.is_blocking(), report.render()


def test_fail_on_missing_start_event():
    tables = parse_bpmn(SAMPLE)
    # Remove the start event.
    tables.events = tables.events[tables.events["kind"] != "start"].reset_index(drop=True)
    report = validate(tables)
    assert report.is_blocking()
    ids = {r.rule_id for r in report.results if r.status == "FAIL"}
    assert "R1" in ids


def test_fail_on_duplicate_ids():
    tables = parse_bpmn(SAMPLE)
    dup_row = tables.activities.iloc[0].copy()
    tables.activities = pd.concat([tables.activities, dup_row.to_frame().T], ignore_index=True)
    report = validate(tables)
    ids = {r.rule_id for r in report.results if r.status == "FAIL"}
    assert "R4" in ids


def test_fail_on_bad_xor_probabilities():
    tables = parse_bpmn(SAMPLE)
    # Break the XOR: sum != 1 and no default route (remove default flag).
    tables.flows.loc[tables.flows["id"] == "Flow_Check_Approve", "probability"] = 0.5
    tables.flows.loc[tables.flows["id"] == "Flow_Check_Approve", "is_default"] = False
    report = validate(tables)
    ids = {r.rule_id for r in report.results if r.status == "FAIL"}
    assert "R16" in ids


def test_empty_tables_fail_all_blocking():
    tables = create_empty_tables()
    report = validate(tables)
    assert report.is_blocking()
    # At least R1 (no start event) and R21 (no scenarios).
    ids = {r.rule_id for r in report.results if r.status == "FAIL"}
    assert "R1" in ids
    assert "R21" in ids


def test_phase3_sample_passes_new_rules():
    tables = parse_bpmn(PHASE3_SAMPLE)
    report = validate(tables)
    assert not report.is_blocking(), report.render()
    by_id = {r.rule_id: r for r in report.results}
    assert by_id["R11"].status == "PASS"
    assert by_id["R12"].status == "PASS"
    assert by_id["R13"].status == "PASS"
    assert by_id["R14"].status == "PASS"


def test_r11_fails_without_or_join_activation():
    tables = parse_bpmn(PHASE3_SAMPLE)
    tables.gateways.loc[tables.gateways["id"] == "GW_OR_Join", "or_join_activation"] = None
    report = validate(tables)
    by_id = {r.rule_id: r for r in report.results}
    assert by_id["R11"].status == "FAIL"
