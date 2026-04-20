"""Parser tests — parse the procurement sample and check counts/links."""

from pathlib import Path

import pytest

from ssot_sim.parser import parse_bpmn


SAMPLE = Path(__file__).parent.parent / "samples" / "procurement.bpmn"
PHASE3_SAMPLE = Path(__file__).parent.parent / "samples" / "phase3_constructs.bpmn"


def test_parse_counts():
    tables = parse_bpmn(SAMPLE)
    assert len(tables.activities) == 3
    assert len(tables.gateways) == 1
    assert len(tables.events) == 2  # 1 start + 1 end
    # 6 flows: start->create, create->gw, gw->approve, gw->create (reject),
    #          approve->place, place->end
    assert len(tables.flows) == 6
    assert len(tables.resources) >= 1
    assert len(tables.scenarios) >= 1


def test_parse_process_id():
    tables = parse_bpmn(SAMPLE)
    assert tables.process_id == "Process_Procurement"


def test_parse_time_parameters():
    tables = parse_bpmn(SAMPLE)
    acts = tables.activities.set_index("id")
    assert acts.loc["Task_CreateRequest", "time_distribution"] == "normal"
    assert acts.loc["Task_Approve", "time_distribution"] == "triangular"
    assert acts.loc["Task_PlaceOrder", "time_distribution"] == "normal"


def test_parse_xor_probabilities():
    tables = parse_bpmn(SAMPLE)
    flows = tables.flows.set_index("id")
    assert flows.loc["Flow_Check_Approve", "probability"] == 0.8
    assert flows.loc["Flow_Check_Reject", "probability"] == 0.2


def test_parse_arrival_distribution():
    tables = parse_bpmn(SAMPLE)
    start = tables.events[tables.events["kind"] == "start"].iloc[0]
    assert start["arrival_distribution"] == "exponential"


def test_parse_scenario():
    tables = parse_bpmn(SAMPLE)
    sc = tables.scenarios.iloc[0]
    assert int(sc["replications"]) == 10
    assert int(sc["seed"]) == 42
    assert float(sc["duration"]) == 28800.0


def test_parse_validation_metadata():
    tables = parse_bpmn(SAMPLE)
    assert "Author" in tables.validation_metadata
    assert tables.validation_metadata["Author"] == "VKR Prototype"


def test_parse_missing_file():
    with pytest.raises(Exception):
        parse_bpmn(Path("does_not_exist.bpmn"))


def test_parse_phase3_constructs_extensions():
    tables = parse_bpmn(PHASE3_SAMPLE)
    gateways = tables.gateways.set_index("id")
    assert gateways.loc["GW_OR_Join", "or_join_activation"].startswith("any(")

    activities = tables.activities.set_index("id")
    assert bool(activities.loc["Task_B", "multi_instance"])
    assert int(activities.loc["Task_B", "mi_cardinality"]) == 2
    assert int(activities.loc["Task_A", "loop_max"]) == 2

    boundaries = tables.events[tables.events["kind"] == "boundary"].set_index("id")
    assert boundaries.loc["Boundary_Timer_Main", "attached_to"] == "Task_Main"
    assert boundaries.loc["Boundary_Timer_Main", "trigger"] == "timer"
