import pytest

from ssot_sim.executor import run as run_executor
from ssot_sim.model.abstract import (
    AbstractActivity,
    AbstractArrivalSource,
    AbstractModel,
    AbstractRoutingPoint,
    Distribution,
    ScenarioConfig,
)
from ssot_sim.results import build_event_log


def _build_model(cond_a: str | None, cond_b: str | None) -> AbstractModel:
    model = AbstractModel()
    model.arrival_sources["Start_1"] = AbstractArrivalSource(
        id="Start_1",
        name="Start",
        interarrival=Distribution("deterministic", {"value": 0.0}),
    )
    model.routing_points["GW_1"] = AbstractRoutingPoint(
        id="GW_1",
        name="Gateway",
        kind="exclusive",
        direction="split",
    )
    model.activities["Task_A"] = AbstractActivity(
        id="Task_A",
        name="A",
        type="task",
        duration=Distribution("deterministic", {"value": 1.0}),
    )
    model.activities["Task_B"] = AbstractActivity(
        id="Task_B",
        name="B",
        type="task",
        duration=Distribution("deterministic", {"value": 1.0}),
    )
    model.end_nodes.add("End_1")
    model.edges = [
        ("Start_1", "GW_1", None, None, False),
        ("GW_1", "Task_A", None, cond_a, False),
        ("GW_1", "Task_B", None, cond_b, True),
        ("Task_A", "End_1", None, None, False),
        ("Task_B", "End_1", None, None, False),
    ]
    model.scenario = ScenarioConfig(
        id="S1",
        name="S1",
        duration=10.0,
        seed=7,
        replications=1,
        run_mode="horizon",
    )
    return model


def test_runtime_uses_safe_condition_context():
    model = _build_model("scenario.replication == 0", "false")
    trace = run_executor(model)
    log = build_event_log(trace)
    assert "Task_A" in set(log["activity_id"].tolist())
    assert "Task_B" not in set(log["activity_id"].tolist())


def test_runtime_rejects_unsupported_expression():
    model = _build_model("__import__('os').system('id')", "true")
    with pytest.raises(RuntimeError, match="Unsupported conditionExpression"):
        run_executor(model)
