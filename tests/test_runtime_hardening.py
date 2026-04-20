import pytest

from ssot_sim.executor import run as run_executor
from ssot_sim.model.abstract import (
    AbstractActivity,
    AbstractArrivalSource,
    AbstractModel,
    AbstractResource,
    AbstractRoutingPoint,
    Distribution,
    ScenarioConfig,
)
from ssot_sim.results import build_event_log


def _scenario_ncases(target: int) -> ScenarioConfig:
    return ScenarioConfig(
        id="S",
        name="S",
        duration=100.0,
        seed=42,
        replications=1,
        run_mode="ncases",
        target_cases=target,
    )


def test_loop_guard_blocks_unbounded_cycle():
    model = AbstractModel()
    model.arrival_sources["Start_1"] = AbstractArrivalSource(
        id="Start_1",
        name="Start",
        interarrival=Distribution("deterministic", {"value": 0.0}),
    )
    model.activities["Task_Loop"] = AbstractActivity(
        id="Task_Loop",
        name="Loop",
        type="task",
        duration=Distribution("deterministic", {"value": 0.0}),
    )
    model.edges = [
        ("Start_1", "Task_Loop", None, None, False),
        ("Task_Loop", "Task_Loop", None, None, False),
    ]
    model.scenario = ScenarioConfig(
        id="S",
        name="S",
        duration=10.0,
        seed=1,
        replications=1,
        run_mode="horizon",
    )
    with pytest.raises(RuntimeError, match="exceeded max steps"):
        run_executor(model)


def test_multi_instance_sequential_records_indices_in_order():
    model = AbstractModel()
    model.arrival_sources["Start_1"] = AbstractArrivalSource(
        id="Start_1",
        name="Start",
        interarrival=Distribution("deterministic", {"value": 0.0}),
    )
    model.activities["Task_MI"] = AbstractActivity(
        id="Task_MI",
        name="MI",
        type="task",
        duration=Distribution("deterministic", {"value": 1.0}),
        multi_instance=True,
        mi_sequential=True,
        mi_cardinality=3,
    )
    model.end_nodes.add("End_1")
    model.edges = [
        ("Start_1", "Task_MI", None, None, False),
        ("Task_MI", "End_1", None, None, False),
    ]
    model.scenario = _scenario_ncases(1)
    log = build_event_log(run_executor(model))
    mi_rows = log[log["activity_id"] == "Task_MI"].copy()
    assert mi_rows["mi_index"].tolist() == [1, 2, 3]


def test_multi_instance_parallel_records_all_indices():
    model = AbstractModel()
    model.arrival_sources["Start_1"] = AbstractArrivalSource(
        id="Start_1",
        name="Start",
        interarrival=Distribution("deterministic", {"value": 0.0}),
    )
    model.activities["Task_MI"] = AbstractActivity(
        id="Task_MI",
        name="MI",
        type="task",
        duration=Distribution("deterministic", {"value": 1.0}),
        multi_instance=True,
        mi_sequential=False,
        mi_cardinality=3,
    )
    model.end_nodes.add("End_1")
    model.edges = [
        ("Start_1", "Task_MI", None, None, False),
        ("Task_MI", "End_1", None, None, False),
    ]
    model.scenario = _scenario_ncases(1)
    log = build_event_log(run_executor(model))
    mi_rows = log[log["activity_id"] == "Task_MI"]
    assert set(mi_rows["mi_index"].dropna().astype(int).tolist()) == {1, 2, 3}


def _queue_model(policy: str) -> AbstractModel:
    model = AbstractModel()
    model.arrival_sources["Start_1"] = AbstractArrivalSource(
        id="Start_1",
        name="Start",
        interarrival=Distribution("deterministic", {"value": 0.0}),
    )
    model.resources["R1"] = AbstractResource(id="R1", name="R1", capacity=1, policy=policy)
    model.activities["Task_Q"] = AbstractActivity(
        id="Task_Q",
        name="QueueTask",
        type="task",
        duration=Distribution("deterministic", {"value": 1.0}),
        resource_id="R1",
    )
    model.end_nodes.add("End_1")
    model.edges = [
        ("Start_1", "Task_Q", None, None, False),
        ("Task_Q", "End_1", None, None, False),
    ]
    model.scenario = _scenario_ncases(3)
    return model


def test_fifo_and_lifo_have_different_service_order():
    fifo = build_event_log(run_executor(_queue_model("fifo")))
    lifo = build_event_log(run_executor(_queue_model("lifo")))
    fifo_order = fifo[fifo["activity_id"] == "Task_Q"].sort_values(["start_time", "case_id"])["case_id"].tolist()
    lifo_order = lifo[lifo["activity_id"] == "Task_Q"].sort_values(["start_time", "case_id"])["case_id"].tolist()
    assert fifo_order == ["case_000001", "case_000002", "case_000003"]
    assert lifo_order == ["case_000001", "case_000003", "case_000002"]


def test_priority_policy_prefers_lower_priority_value():
    model = AbstractModel()
    model.arrival_sources["Start_1"] = AbstractArrivalSource(
        id="Start_1",
        name="Start",
        interarrival=Distribution("deterministic", {"value": 0.0}),
    )
    model.resources["R1"] = AbstractResource(id="R1", name="R1", capacity=1, policy="priority")
    model.routing_points["GW_1"] = AbstractRoutingPoint(
        id="GW_1",
        name="Split",
        kind="parallel",
        direction="split",
    )
    model.activities["Task_Block"] = AbstractActivity(
        id="Task_Block",
        name="Block",
        type="task",
        duration=Distribution("deterministic", {"value": 2.0}),
        resource_id="R1",
        priority=-10,
    )
    model.activities["Task_High"] = AbstractActivity(
        id="Task_High",
        name="High",
        type="task",
        duration=Distribution("deterministic", {"value": 1.0}),
        resource_id="R1",
        priority=0,
    )
    model.activities["Task_Low"] = AbstractActivity(
        id="Task_Low",
        name="Low",
        type="task",
        duration=Distribution("deterministic", {"value": 1.0}),
        resource_id="R1",
        priority=5,
    )
    model.end_nodes.add("End_1")
    model.edges = [
        ("Start_1", "GW_1", None, None, False),
        ("GW_1", "Task_Block", None, None, False),
        ("GW_1", "Task_High", None, None, False),
        ("GW_1", "Task_Low", None, None, False),
        ("Task_Block", "End_1", None, None, False),
        ("Task_High", "End_1", None, None, False),
        ("Task_Low", "End_1", None, None, False),
    ]
    model.scenario = _scenario_ncases(1)
    log = build_event_log(run_executor(model))
    subset = log[log["activity_id"].isin(["Task_High", "Task_Low"])].sort_values(
        ["start_time", "activity_id"], kind="mergesort"
    )
    assert subset.iloc[0]["activity_id"] == "Task_High"
