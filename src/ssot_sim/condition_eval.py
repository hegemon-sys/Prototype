"""Safe evaluator for BPMN conditionExpression subset.

Supported subset:
- Boolean literals: true / false
- Comparisons: ==, !=, <, <=, >, >=
- Boolean composition: and, or, not
- Context lookups: case.<attr>, scenario.<attr>, context.<attr>
"""

from __future__ import annotations

from dataclasses import dataclass
import ast
import re
from typing import Any


@dataclass(frozen=True)
class ConditionEvalResult:
    supported: bool
    value: bool | None
    reason: str | None = None


_BOOL_ALIASES = {
    "true": "True",
    "false": "False",
    "yes": "True",
    "no": "False",
}


def validate_condition_expression(expr: str | None) -> ConditionEvalResult:
    if expr is None or not str(expr).strip():
        return ConditionEvalResult(supported=True, value=None)
    normalized = _normalize_literals(expr)
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError as exc:
        return ConditionEvalResult(False, None, f"syntax error: {exc.msg}")
    ok, reason = _is_supported_ast(tree)
    return ConditionEvalResult(ok, None if ok else None, reason if not ok else None)


def evaluate_condition_expression(
    expr: str | None,
    runtime_context: dict[str, dict[str, Any]] | None = None,
) -> ConditionEvalResult:
    if expr is None or not str(expr).strip():
        return ConditionEvalResult(supported=True, value=None)
    normalized = _normalize_literals(expr)
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError as exc:
        return ConditionEvalResult(False, None, f"syntax error: {exc.msg}")
    ok, reason = _is_supported_ast(tree)
    if not ok:
        return ConditionEvalResult(False, None, reason)
    try:
        value = _safe_eval(tree.body, runtime_context or {})
    except (ValueError, TypeError) as exc:
        return ConditionEvalResult(False, None, str(exc))
    if isinstance(value, bool):
        return ConditionEvalResult(True, value)
    return ConditionEvalResult(False, None, "expression does not evaluate to bool")


def _normalize_literals(expr: str) -> str:
    text = expr.strip()
    low = text.lower()
    if low in _BOOL_ALIASES:
        return _BOOL_ALIASES[low]
    text = re.sub(r"\btrue\b", "True", text, flags=re.IGNORECASE)
    text = re.sub(r"\bfalse\b", "False", text, flags=re.IGNORECASE)
    text = re.sub(r"\byes\b", "True", text, flags=re.IGNORECASE)
    text = re.sub(r"\bno\b", "False", text, flags=re.IGNORECASE)
    return text


def _is_supported_ast(tree: ast.AST) -> tuple[bool, str | None]:
    allowed_nodes = (
        ast.Expression,
        ast.BoolOp,
        ast.UnaryOp,
        ast.Compare,
        ast.Name,
        ast.Load,
        ast.Attribute,
        ast.Constant,
        ast.And,
        ast.Or,
        ast.Not,
        ast.Eq,
        ast.NotEq,
        ast.Lt,
        ast.LtE,
        ast.Gt,
        ast.GtE,
    )
    for node in ast.walk(tree):
        if isinstance(node, allowed_nodes):
            continue
        return False, f"unsupported syntax node: {node.__class__.__name__}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in {"case", "scenario", "context", "True", "False"}:
                return False, f"unsupported identifier: {node.id}"
    return True, None


def _safe_eval(node: ast.AST, runtime_context: dict[str, dict[str, Any]]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in {"True", "False"}:
            return node.id == "True"
        return runtime_context.get(node.id, {})
    if isinstance(node, ast.Attribute):
        base = _safe_eval(node.value, runtime_context)
        if not isinstance(base, dict):
            raise ValueError("attribute access is allowed only on context maps")
        if node.attr not in base:
            raise ValueError(f"unknown attribute '{node.attr}' in condition expression")
        return base[node.attr]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not bool(_safe_eval(node.operand, runtime_context))
    if isinstance(node, ast.BoolOp):
        values = [_safe_eval(v, runtime_context) for v in node.values]
        if isinstance(node.op, ast.And):
            return all(bool(v) for v in values)
        if isinstance(node.op, ast.Or):
            return any(bool(v) for v in values)
    if isinstance(node, ast.Compare):
        left = _safe_eval(node.left, runtime_context)
        for op, comparator in zip(node.ops, node.comparators):
            right = _safe_eval(comparator, runtime_context)
            if isinstance(op, ast.Eq):
                verdict = left == right
            elif isinstance(op, ast.NotEq):
                verdict = left != right
            elif isinstance(op, ast.Lt):
                verdict = left < right
            elif isinstance(op, ast.LtE):
                verdict = left <= right
            elif isinstance(op, ast.Gt):
                verdict = left > right
            elif isinstance(op, ast.GtE):
                verdict = left >= right
            else:
                raise ValueError("unsupported comparison operator")
            if not verdict:
                return False
            left = right
        return True
    raise ValueError(f"unsupported expression node: {node.__class__.__name__}")
