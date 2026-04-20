"""Instantiator: AbstractModel -> SimPy runtime (VKR 2.5.3, Stage 4).

This is the only module that imports SimPy alongside the abstract model.
It produces a SimulationContext holding SimPy resources, a trace buffer,
and the case-generator coroutine that drives the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import simpy

from .model.abstract import (
    AbstractActivity,
    AbstractModel,
    AbstractResource,
    AbstractRoutingPoint,
    Distribution,
)


@dataclass
class TraceRecord:
    case_id: str
    node_id: str
    node_name: str
    node_type: str
    start_time: float
    end_time: float
    resource_id: str | None
    resource_capacity: int | None
    is_manual: bool
    document_ids: str | None
    scenario_id: str
    replication: int


@dataclass
class SimulationContext:
    env: simpy.Environment
    rng: np.random.Generator
    model: AbstractModel
    resources: dict[str, simpy.Resource]
    trace: list[TraceRecord] = field(default_factory=list)
    scenario_id: str = "default"
    replication: int = 0
    case_counter: int = 0
    completed_cases: int = 0
    target_cases: int | None = None
    completion_event: simpy.Event | None = None


def _make_resource(env: simpy.Environment, r: AbstractResource) -> simpy.Resource:
    if r.policy == "priority":
        return simpy.PriorityResource(env, capacity=r.capacity)
    # LIFO and FIFO both use simpy.Resource (FIFO is SimPy's default). LIFO
    # is documented as Phase 3 work.
    return simpy.Resource(env, capacity=r.capacity)


def instantiate(
    model: AbstractModel,
    env: simpy.Environment,
    rng: np.random.Generator,
    replication: int,
) -> SimulationContext:
    resources = {rid: _make_resource(env, r) for rid, r in model.resources.items()}
    ctx = SimulationContext(
        env=env,
        rng=rng,
        model=model,
        resources=resources,
        scenario_id=model.scenario.id if model.scenario else "default",
        replication=replication,
        target_cases=model.scenario.target_cases if model.scenario else None,
    )
    ctx.completion_event = env.event()
    for source_id in model.arrival_sources:
        env.process(_arrival_process(ctx, source_id))
    return ctx


def _arrival_process(ctx: SimulationContext, source_id: str):
    env = ctx.env
    source = ctx.model.arrival_sources[source_id]
    run_mode = ctx.model.scenario.run_mode if ctx.model.scenario else "horizon"
    target = ctx.target_cases or 1

    def spawn_case() -> None:
        ctx.case_counter += 1
        case_id = f"case_{ctx.case_counter:06d}"
        env.process(_case_process(ctx, case_id, source_id))

    if run_mode == "ncases":
        for i in range(target):
            if i == 0:
                first = source.interarrival.sample(ctx.rng)
                if first > 0:
                    yield env.timeout(first)
            else:
                dt = source.interarrival.sample(ctx.rng)
                if dt > 0:
                    yield env.timeout(dt)
            spawn_case()
        return

    first = source.interarrival.sample(ctx.rng)
    if first > 0:
        yield env.timeout(first)
    while True:
        if run_mode == "throughput_until_n" and ctx.completed_cases >= target:
            return
        spawn_case()
        if run_mode == "horizon":
            # Deterministic zero inter-arrival == single-shot start.
            if source.interarrival.kind == "deterministic" and source.interarrival.params.get("value", 0.0) == 0.0:
                return
        dt = source.interarrival.sample(ctx.rng)
        if run_mode == "throughput_until_n" and dt <= 0:
            # Protect against zero-interarrival overload in throughput mode.
            dt = 1.0
        yield env.timeout(max(dt, 0.0))


def _case_process(ctx: SimulationContext, case_id: str, entry_node: str):
    """Drive one case through the graph from `entry_node` until an end node."""
    env = ctx.env
    model = ctx.model
    current = entry_node

    # Record the arrival timestamp on the start event.
    ctx.trace.append(TraceRecord(
        case_id=case_id,
        node_id=entry_node,
        node_name=model.arrival_sources[entry_node].name if entry_node in model.arrival_sources else entry_node,
        node_type="startEvent",
        start_time=env.now,
        end_time=env.now,
        resource_id=None,
        resource_capacity=None,
        is_manual=False,
        document_ids=None,
        scenario_id=ctx.scenario_id,
        replication=ctx.replication,
    ))

    current = _pick_next(ctx, entry_node)

    while current is not None:
        if current in model.end_nodes:
            ctx.trace.append(TraceRecord(
                case_id=case_id,
                node_id=current,
                node_name=current,
                node_type="endEvent",
                start_time=env.now,
                end_time=env.now,
                resource_id=None,
                resource_capacity=None,
                is_manual=False,
                document_ids=None,
                scenario_id=ctx.scenario_id,
                replication=ctx.replication,
            ))
            ctx.completed_cases += 1
            if (
                ctx.completion_event is not None
                and not ctx.completion_event.triggered
                and ctx.target_cases is not None
                and ctx.completed_cases >= ctx.target_cases
            ):
                ctx.completion_event.succeed(env.now)
            return

        if current in model.activities:
            yield from _run_activity(ctx, case_id, model.activities[current])
            current = _pick_next(ctx, current)
        elif current in model.routing_points:
            gw = model.routing_points[current]
            if gw.direction == "split":
                current = _pick_next(ctx, current)
            else:
                # MVP: join nodes simply pass through (proper join semantics
                # require token tracking — Phase 3). This is sufficient for
                # acyclic MVP models.
                current = _pick_next(ctx, current)
        elif current in model.signal_events:
            sig = model.signal_events[current]
            if sig.duration is not None:
                yield env.timeout(max(sig.duration.sample(ctx.rng), 0.0))
            current = _pick_next(ctx, current)
        else:
            return


def _run_activity(ctx: SimulationContext, case_id: str, act: AbstractActivity):
    env = ctx.env
    resource = ctx.resources.get(act.resource_id) if act.resource_id else None
    is_manual = act.id in ctx.model.manual_actions
    doc_ids = _documents_for_activity(ctx, act.id)
    docs_serialized = ",".join(doc_ids) if doc_ids else None

    if resource is None:
        start = env.now
        yield env.timeout(max(act.duration.sample(ctx.rng), 0.0))
        end = env.now
        ctx.trace.append(TraceRecord(
            case_id=case_id, node_id=act.id, node_name=act.name, node_type=act.type,
            start_time=start, end_time=end, resource_id=None,
            resource_capacity=None,
            is_manual=is_manual, document_ids=docs_serialized,
            scenario_id=ctx.scenario_id, replication=ctx.replication,
        ))
        return

    # Acquire the resource.
    if isinstance(resource, simpy.PriorityResource):
        priority = act.priority if act.priority is not None else 0
        req = resource.request(priority=priority)
    else:
        req = resource.request()
    yield req
    try:
        start = env.now
        yield env.timeout(max(act.duration.sample(ctx.rng), 0.0))
        end = env.now
    finally:
        resource.release(req)
    ctx.trace.append(TraceRecord(
        case_id=case_id, node_id=act.id, node_name=act.name, node_type=act.type,
        start_time=start, end_time=end, resource_id=act.resource_id,
        resource_capacity=getattr(resource, "capacity", None),
        is_manual=is_manual, document_ids=docs_serialized,
        scenario_id=ctx.scenario_id, replication=ctx.replication,
    ))


def _pick_next(ctx: SimulationContext, node_id: str) -> str | None:
    """Return the next node id from `node_id` per BPMN routing semantics."""
    succ = ctx.model.successors(node_id)
    if not succ:
        return None
    succ = _filter_by_conditions(succ)
    if not succ:
        return None
    if node_id in ctx.model.routing_points:
        gw = ctx.model.routing_points[node_id]
        if gw.kind == "exclusive" and gw.direction == "split":
            return _choose_branch_xor(ctx, succ, node_id)
        if gw.kind == "parallel" and gw.direction == "split":
            # MVP: collapse parallel split to first branch. True AND-fork
            # requires concurrent tokens (Phase 3 work).
            return succ[0][0]
    # Default: single outgoing flow (sequence) or first available.
    if len(succ) == 1:
        return succ[0][0]
    return _choose_branch_xor(ctx, succ, node_id)


def _choose_branch_xor(
    ctx: SimulationContext,
    succ: list[tuple[str, float | None, str | None, bool]],
    node_id: str,
) -> str:
    # Prefer declared probabilities; otherwise uniform.
    # Default flow (None probability with a sibling that has probabilities)
    # takes residual mass.
    probs = [p for _, p, _, _ in succ]
    defaults = [d for _, _, _, d in succ]
    if all(p is None for p in probs):
        explicit_defaults = [i for i, d in enumerate(defaults) if d]
        if explicit_defaults:
            idx = int(ctx.rng.choice(explicit_defaults))
            return succ[idx][0]
        # Uniform choice over all branches.
        idx = ctx.rng.integers(0, len(succ))
        return succ[int(idx)][0]
    # Replace unspecified probabilities with residual mass for explicit defaults.
    known = sum(p for p in probs if p is not None)
    residual = max(0.0, 1.0 - known)
    n_default = sum(1 for d in defaults if d)
    filled: list[float] = []
    for p, is_default in zip(probs, defaults):
        if p is not None:
            filled.append(p)
        elif is_default and n_default:
            filled.append(residual / n_default)
        else:
            filled.append(0.0)
    if sum(filled) <= 0:
        # Fallback to uniform over all outgoing branches.
        idx = ctx.rng.integers(0, len(succ))
        return succ[int(idx)][0]
    total = sum(filled)
    normalised = [p / total for p in filled]
    idx = int(ctx.rng.choice(len(succ), p=normalised))
    return succ[idx][0]


def _evaluate_condition(cond: str | None) -> bool | None:
    if cond is None:
        return None
    text = cond.strip().lower()
    if text in {"true", "1", "yes"}:
        return True
    if text in {"false", "0", "no"}:
        return False
    return None


def _filter_by_conditions(
    succ: list[tuple[str, float | None, str | None, bool]],
) -> list[tuple[str, float | None, str | None, bool]]:
    evaluated = []
    undecidable = []
    for edge in succ:
        verdict = _evaluate_condition(edge[2])
        if verdict is True:
            evaluated.append(edge)
        elif verdict is None:
            undecidable.append(edge)
    if evaluated:
        return evaluated
    if undecidable:
        return undecidable
    # All explicit false: only default flow (if any) remains.
    defaults = [edge for edge in succ if edge[3]]
    return defaults


def _documents_for_activity(ctx: SimulationContext, activity_id: str) -> list[str]:
    docs: list[str] = []
    for d in ctx.model.documents.values():
        if d.source_activity == activity_id or d.target_activity == activity_id:
            docs.append(d.object_ref or d.id)
    docs.sort()
    return docs
