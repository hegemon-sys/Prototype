import pytest

from ssot_sim.condition_eval import evaluate_condition_expression, validate_condition_expression


def test_validate_accepts_safe_subset():
    ok = validate_condition_expression("case.completed_cases >= 0 and scenario.replication == 0")
    assert ok.supported


def test_validate_rejects_unsafe_calls():
    bad = validate_condition_expression("__import__('os').system('id')")
    assert not bad.supported


def test_evaluate_numeric_and_string_conditions():
    ctx = {
        "case": {"current_node": "Task_A", "idx": 2},
        "scenario": {"replication": 1},
        "context": {"time": 12.0},
    }
    result = evaluate_condition_expression("case.idx >= 2 and case.current_node == 'Task_A'", ctx)
    assert result.supported
    assert result.value is True


def test_evaluate_unknown_attribute_is_unsupported():
    ctx = {"case": {}, "scenario": {}, "context": {}}
    result = evaluate_condition_expression("case.unknown == 1", ctx)
    assert not result.supported
    assert "unknown attribute" in (result.reason or "")


@pytest.mark.parametrize(
    "expr,expected",
    [
        ("true", True),
        ("false", False),
        ("not false", True),
        ("scenario.replication == 3", True),
    ],
)
def test_evaluate_literals_and_boolean_ops(expr, expected):
    ctx = {"case": {}, "scenario": {"replication": 3}, "context": {}}
    result = evaluate_condition_expression(expr, ctx)
    assert result.supported
    assert result.value is expected
