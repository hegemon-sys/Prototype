"""Instantiator: AbstractModel -> SimPy runtime (VKR 2.5.3, Stage 4).

This is the only module that imports SimPy alongside the abstract model.
It produces a SimulationContext holding SimPy resources, a trace buffer,
and the case-generator coroutine that drives the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
import simpy

from .condition_eval import evaluate_condition_expression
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
    token_id: str | None = None
    loop_iteration: int | None = None
    mi_index: int | None = None
    boundary_event_id: str | None = None


@dataclass
class Token:
    node_id: str
    group_id: str
    token_id: str
    via_node: str | None = None


@dataclass
class CaseState:
    case_id: str
    done_event: simpy.Event
    active_tokens: int = 0
    reached_end: bool = False
    completed: bool = False
    token_seq: int = 0
    split_seq: int = 0
    step_count: int = 0
    join_waiting: dict[tuple[str, str], set[str]] = field(default_factory=dict)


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
    resource_policies: dict[str, str] = field(default_factory=dict)
    lifo_counters: dict[str, int] = field(default_factory=dict)
    boundary_events_by_activity: dict[str, list[Any]] = field(default_factory=dict)
    cases: dict[str, CaseState] = field(default_factory=dict)
    max_case_steps: int = 50000


def _make_resource(env: simpy.Environment, r: AbstractResource) -> simpy.Resource:
    if r.policy in {"priority", "lifo"}:
        return simpy.PriorityResource(env, capacity=r.capacity)
    return simpy.Resource(env, capacity=r.capacity)


def instantiate(
    model: AbstractModel,
    env: simpy.Environment,
    rng: np.random.Generator,
    replication: int,
) -> SimulationContext:
    resources = {rid: _make_resource(env, r) for rid, r in model.resources.items()}
    boundary_events_by_activity: dict[str, list[Any]] = {}
    for event in model.signal_events.values():
        if event.attached_to:
            boundary_events_by_activity.setdefault(event.attached_to, []).append(event)
    ctx = SimulationContext(
        env=env,
        rng=rng,
        model=model,
        resources=resources,
        scenario_id=model.scenario.id if model.scenario else "default",
        replication=replication,
        target_cases=model.scenario.target_cases if model.scenario else None,
        resource_policies={rid: res.policy for rid, res in model.resources.items()},
        boundary_events_by_activity=boundary_events_by_activity,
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
        env.process(_case_runner(ctx, case_id, source_id))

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


def _case_runner(ctx: SimulationContext, case_id: str, entry_node: str):
    """Run one case as a token network until all tokens finish."""
    env = ctx.env
    model = ctx.model
    state = CaseState(case_id=case_id, done_event=env.event())
    ctx.cases[case_id] = state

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

    root_token = Token(node_id=entry_node, group_id="root", token_id=f"{case_id}/root", via_node=None)
    first_hops = _pick_successors(ctx, state, root_token, entry_node, "root", entry_node)
    if not first_hops:
        state.done_event.succeed(env.now)
    for node_id, group_id in first_hops:
        _spawn_token(ctx, state, node_id, group_id, entry_node)

    yield state.done_event
    state.completed = True
    if state.reached_end:
        ctx.completed_cases += 1
        if (
            ctx.completion_event is not None
            and not ctx.completion_event.triggered
            and ctx.target_cases is not None
            and ctx.completed_cases >= ctx.target_cases
        ):
            ctx.completion_event.succeed(env.now)


def _spawn_token(
    ctx: SimulationContext,
    state: CaseState,
    node_id: str,
    group_id: str,
    via_node: str | None,
) -> None:
    state.token_seq += 1
    token = Token(
        node_id=node_id,
        group_id=group_id,
        token_id=f"{state.case_id}/t{state.token_seq:05d}",
        via_node=via_node,
    )
    state.active_tokens += 1
    ctx.env.process(_token_process(ctx, state, token))


def _token_process(ctx: SimulationContext, state: CaseState, token: Token):
    env = ctx.env
    model = ctx.model
    current = token.node_id
    via = token.via_node

    while current is not None:
        state.step_count += 1
        if state.step_count > ctx.max_case_steps:
            raise RuntimeError(
                f"Case '{state.case_id}' exceeded max steps ({ctx.max_case_steps}). "
                "Likely unbounded loop/cycle in process model."
            )
        if current in model.end_nodes:
            state.reached_end = True
            ctx.trace.append(TraceRecord(
                case_id=state.case_id,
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
                token_id=token.token_id,
            ))
            break

        next_hops: list[tuple[str, str]] = []
        if current in model.activities:
            act = model.activities[current]
            next_hops = yield from _run_activity(ctx, state, token, act)
        elif current in model.routing_points:
            next_hops = _route_gateway(ctx, state, token, current, via)
        elif current in model.signal_events:
            sig = model.signal_events[current]
            if sig.duration is not None:
                yield env.timeout(max(sig.duration.sample(ctx.rng), 0.0))
            next_hops = _pick_successors(ctx, state, token, current, token.group_id, current)
        else:
            break

        if not next_hops:
            break
        if len(next_hops) == 1:
            prev = current
            current = next_hops[0][0]
            via = prev
            token = Token(
                node_id=current,
                group_id=next_hops[0][1],
                token_id=token.token_id,
                via_node=prev,
            )
            continue

        for node_id, group_id in sorted(next_hops, key=lambda x: x[0]):
            _spawn_token(ctx, state, node_id, group_id, current)
        break

    state.active_tokens -= 1
    if state.active_tokens <= 0 and not state.done_event.triggered:
        state.done_event.succeed(env.now)


def _run_activity(
    ctx: SimulationContext,
    state: CaseState,
    token: Token,
    act: AbstractActivity,
) -> Any:
    env = ctx.env
    resource = ctx.resources.get(act.resource_id) if act.resource_id else None
    is_manual = act.id in ctx.model.manual_actions
    doc_ids = _documents_for_activity(ctx, act.id)
    docs_serialized = ",".join(doc_ids) if doc_ids else None
    loops = max(1, int(act.loop_max))
    mi_count = max(1, int(act.mi_cardinality if act.multi_instance else 1))
    if (
        act.multi_instance
        and not act.mi_sequential
        and any(sig.interrupting for sig in ctx.boundary_events_by_activity.get(act.id, []))
    ):
        raise RuntimeError(
            f"Activity '{act.id}' uses parallel MI with interrupting boundary event; "
            "this combination is outside supported runtime subset."
        )

    for loop_idx in range(1, loops + 1):
        if act.multi_instance and not act.mi_sequential and mi_count > 1:
            workers = []
            for mi_idx in range(1, mi_count + 1):
                workers.append(env.process(_run_single_instance(
                    ctx, state, token, act, resource, is_manual, docs_serialized, loop_idx, mi_idx
                )))
            results = yield simpy.events.AllOf(env, workers)
            for proc, payload in results.items():
                interrupted, boundary_hops = payload
                if interrupted:
                    return boundary_hops
        else:
            for mi_idx in range(1, mi_count + 1):
                interrupted, boundary_hops = yield from _run_single_instance(
                    ctx, state, token, act, resource, is_manual, docs_serialized, loop_idx, mi_idx
                )
                if interrupted:
                    return boundary_hops

    return _pick_successors(ctx, state, token, act.id, token.group_id, act.id)


def _run_single_instance(
    ctx: SimulationContext,
    state: CaseState,
    token: Token,
    act: AbstractActivity,
    resource: simpy.Resource | None,
    is_manual: bool,
    docs_serialized: str | None,
    loop_idx: int,
    mi_idx: int,
):
    env = ctx.env
    duration = max(act.duration.sample(ctx.rng), 0.0)
    boundary_defs = _sample_boundaries(ctx, act.id, duration)
    if resource is None:
        start = env.now
        for sig, t in boundary_defs:
            if not sig.interrupting and t < duration:
                env.process(_fire_non_interrupting_boundary(ctx, state, token, sig, t))
        int_sig, int_time = _pick_interrupting(boundary_defs, duration)
        if int_sig is not None and int_time < duration:
            yield env.timeout(int_time)
            end = env.now
            _record_activity_trace(
                ctx, state.case_id, token.token_id, act, start, end, None, None,
                is_manual, docs_serialized, loop_idx, mi_idx
            )
            _record_boundary_trace(ctx, state.case_id, token.token_id, int_sig.id, int_sig.name)
            return True, _pick_successors(ctx, state, token, int_sig.id, token.group_id, int_sig.id)
        yield env.timeout(duration)
        end = env.now
        _record_activity_trace(
            ctx, state.case_id, token.token_id, act, start, end, None, None,
            is_manual, docs_serialized, loop_idx, mi_idx
        )
        return False, []

    if isinstance(resource, simpy.PriorityResource):
        priority = _request_priority(ctx, act, act.resource_id)
        req = resource.request(priority=priority)
    else:
        req = resource.request()
    yield req
    try:
        start = env.now
        for sig, t in boundary_defs:
            if not sig.interrupting and t < duration:
                env.process(_fire_non_interrupting_boundary(ctx, state, token, sig, t))
        int_sig, int_time = _pick_interrupting(boundary_defs, duration)
        if int_sig is not None and int_time < duration:
            yield env.timeout(int_time)
            end = env.now
            _record_activity_trace(
                ctx, state.case_id, token.token_id, act, start, end, act.resource_id,
                getattr(resource, "capacity", None), is_manual, docs_serialized, loop_idx, mi_idx
            )
            _record_boundary_trace(ctx, state.case_id, token.token_id, int_sig.id, int_sig.name)
            return True, _pick_successors(ctx, state, token, int_sig.id, token.group_id, int_sig.id)
        yield env.timeout(duration)
        end = env.now
    finally:
        resource.release(req)
    _record_activity_trace(
        ctx, state.case_id, token.token_id, act, start, end, act.resource_id,
        getattr(resource, "capacity", None), is_manual, docs_serialized, loop_idx, mi_idx
    )
    return False, []


def _route_gateway(
    ctx: SimulationContext,
    state: CaseState,
    token: Token,
    gateway_id: str,
    via_node: str | None,
) -> list[tuple[str, str]]:
    gw = ctx.model.routing_points[gateway_id]
    condition_context = _condition_context(ctx, state, token, gateway_id)
    succ = _filter_by_conditions(ctx.model.successors(gateway_id), condition_context)
    if gw.direction == "split":
        if not succ:
            return []
        if gw.kind == "exclusive":
            target = _choose_branch_xor(ctx, succ, gateway_id)
            return [(target, token.group_id)]
        if gw.kind == "parallel":
            group_id = _new_split_group(state, gateway_id)
            return [(target, group_id) for target, _, _, _ in succ]
        if gw.kind == "inclusive":
            selected = _choose_inclusive_branches(ctx, succ)
            group_id = _new_split_group(state, gateway_id)
            return [(target, group_id) for target, _, _, _ in selected]
        target = succ[0][0]
        return [(target, token.group_id)]

    incoming = state.join_waiting.setdefault((gateway_id, token.group_id), set())
    if via_node:
        incoming.add(via_node)
    predecessors = ctx.model.predecessors(gateway_id)
    mode, required = _parse_join_activation(gw, predecessors)
    if _join_ready(mode, required, incoming):
        state.join_waiting.pop((gateway_id, token.group_id), None)
        return _pick_successors(ctx, state, token, gateway_id, token.group_id, gateway_id)
    return []


def _pick_successors(
    ctx: SimulationContext,
    state: CaseState,
    token: Token,
    node_id: str,
    group_id: str,
    _via_node: str,
) -> list[tuple[str, str]]:
    succ = ctx.model.successors(node_id)
    if not succ:
        return []
    condition_context = _condition_context(ctx, state, token, node_id)
    succ = _filter_by_conditions(succ, condition_context)
    if not succ:
        return []
    if len(succ) == 1:
        return [(succ[0][0], group_id)]
    if node_id in ctx.model.routing_points:
        gw = ctx.model.routing_points[node_id]
        if gw.kind == "parallel" and gw.direction == "split":
            split_group = _new_split_group(state, node_id)
            return [(target, split_group) for target, _, _, _ in succ]
        if gw.kind == "inclusive" and gw.direction == "split":
            split_group = _new_split_group(state, node_id)
            selected = _choose_inclusive_branches(ctx, succ)
            return [(target, split_group) for target, _, _, _ in selected]
        target = _choose_branch_xor(ctx, succ, node_id)
        return [(target, group_id)]
    return [(_choose_branch_xor(ctx, succ, node_id), group_id)]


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


def _choose_inclusive_branches(
    ctx: SimulationContext,
    succ: list[tuple[str, float | None, str | None, bool]],
) -> list[tuple[str, float | None, str | None, bool]]:
    true_edges = [edge for edge in succ if _evaluate_condition(edge[2]) is True]
    if true_edges:
        return true_edges
    undecidable = [edge for edge in succ if _evaluate_condition(edge[2]) is None]
    if undecidable:
        return undecidable
    defaults = [edge for edge in succ if edge[3]]
    if defaults:
        return defaults
    return [succ[int(ctx.rng.integers(0, len(succ)))]]


def _evaluate_condition(cond: str | None) -> bool | None:
    return _evaluate_condition_with_context(cond, {"case": {}, "scenario": {}, "context": {}})


def _evaluate_condition_with_context(
    cond: str | None,
    condition_context: dict[str, dict[str, Any]],
) -> bool | None:
    result = evaluate_condition_expression(cond, condition_context)
    if not result.supported:
        raise RuntimeError(
            f"Unsupported conditionExpression '{cond}': {result.reason}. "
            "Use supported safe subset only."
        )
    return result.value


def _filter_by_conditions(
    succ: list[tuple[str, float | None, str | None, bool]],
    condition_context: dict[str, dict[str, Any]],
) -> list[tuple[str, float | None, str | None, bool]]:
    evaluated = []
    undecidable = []
    for edge in succ:
        verdict = _evaluate_condition_with_context(edge[2], condition_context)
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


def _new_split_group(state: CaseState, node_id: str) -> str:
    state.split_seq += 1
    return f"{node_id}#{state.split_seq}"


def _parse_join_activation(
    gateway: AbstractRoutingPoint,
    predecessors: list[str],
) -> tuple[Literal["all", "any"], set[str]]:
    all_predecessors = set(predecessors)
    spec = (gateway.or_join_activation or "").strip()
    if not spec:
        return "all", all_predecessors
    normalized = spec.strip().lower()
    if normalized.startswith("any(") and normalized.endswith(")"):
        inside = spec[4:-1]
        refs = {x.strip() for x in inside.replace("|", ",").split(",") if x.strip()}
        if not refs:
            raise RuntimeError(f"Invalid ORJoinActivation on '{gateway.id}': any() requires refs")
        subset = refs & all_predecessors
        if not subset:
            raise RuntimeError(
                f"Invalid ORJoinActivation on '{gateway.id}': refs {sorted(refs)} "
                "do not match gateway predecessors"
            )
        return "any", subset
    if normalized.startswith("all(") and normalized.endswith(")"):
        inside = spec[4:-1]
        refs = {x.strip() for x in inside.replace("|", ",").split(",") if x.strip()}
        if not refs:
            raise RuntimeError(f"Invalid ORJoinActivation on '{gateway.id}': all() requires refs")
        subset = refs & all_predecessors
        if not subset:
            raise RuntimeError(
                f"Invalid ORJoinActivation on '{gateway.id}': refs {sorted(refs)} "
                "do not match gateway predecessors"
            )
        return "all", subset
    if "|" in spec:
        refs = {x.strip() for x in spec.split("|") if x.strip()}
        subset = refs & all_predecessors
        if not subset:
            raise RuntimeError(
                f"Invalid ORJoinActivation on '{gateway.id}': refs {sorted(refs)} "
                "do not match gateway predecessors"
            )
        return "any", subset
    if "," in spec:
        refs = {x.strip() for x in spec.split(",") if x.strip()}
        subset = refs & all_predecessors
        if not subset:
            raise RuntimeError(
                f"Invalid ORJoinActivation on '{gateway.id}': refs {sorted(refs)} "
                "do not match gateway predecessors"
            )
        return "all", subset
    if spec in all_predecessors:
        return "any", {spec}
    raise RuntimeError(
        f"Invalid ORJoinActivation on '{gateway.id}': unsupported format '{spec}'"
    )


def _join_ready(mode: Literal["all", "any"], required: set[str], arrived: set[str]) -> bool:
    if not required:
        return True
    if mode == "any":
        return any(pred in arrived for pred in required)
    return required.issubset(arrived)


def _sample_boundaries(
    ctx: SimulationContext,
    activity_id: str,
    max_duration: float,
) -> list[tuple[Any, float]]:
    sampled: list[tuple[Any, float]] = []
    for sig in ctx.boundary_events_by_activity.get(activity_id, []):
        if sig.duration is None:
            continue
        dt = max(sig.duration.sample(ctx.rng), 0.0)
        if dt <= max_duration:
            sampled.append((sig, dt))
    return sampled


def _pick_interrupting(boundaries: list[tuple[Any, float]], duration: float) -> tuple[Any | None, float]:
    interrupting = [(sig, t) for sig, t in boundaries if sig.interrupting and t < duration]
    if not interrupting:
        return None, duration
    interrupting.sort(key=lambda x: (x[1], x[0].id))
    return interrupting[0]


def _fire_non_interrupting_boundary(
    ctx: SimulationContext,
    state: CaseState,
    token: Token,
    sig: Any,
    wait_time: float,
):
    yield ctx.env.timeout(wait_time)
    if state.completed:
        return
    _record_boundary_trace(ctx, state.case_id, token.token_id, sig.id, sig.name)
    for next_node, next_group in _pick_successors(ctx, state, token, sig.id, token.group_id, sig.id):
        _spawn_token(ctx, state, next_node, next_group, sig.id)


def _request_priority(ctx: SimulationContext, act: AbstractActivity, resource_id: str | None) -> int:
    if resource_id is None:
        return 0
    policy = ctx.resource_policies.get(resource_id, "fifo")
    if policy == "priority":
        return int(act.priority or 0)
    if policy == "lifo":
        seq = ctx.lifo_counters.get(resource_id, 0) + 1
        ctx.lifo_counters[resource_id] = seq
        return -seq
    return 0


def _record_activity_trace(
    ctx: SimulationContext,
    case_id: str,
    token_id: str,
    act: AbstractActivity,
    start: float,
    end: float,
    resource_id: str | None,
    resource_capacity: int | None,
    is_manual: bool,
    docs_serialized: str | None,
    loop_idx: int,
    mi_idx: int,
) -> None:
    ctx.trace.append(TraceRecord(
        case_id=case_id,
        node_id=act.id,
        node_name=act.name,
        node_type=act.type,
        start_time=start,
        end_time=end,
        resource_id=resource_id,
        resource_capacity=resource_capacity,
        is_manual=is_manual,
        document_ids=docs_serialized,
        scenario_id=ctx.scenario_id,
        replication=ctx.replication,
        token_id=token_id,
        loop_iteration=loop_idx,
        mi_index=mi_idx,
    ))


def _record_boundary_trace(
    ctx: SimulationContext,
    case_id: str,
    token_id: str,
    boundary_id: str,
    boundary_name: str,
) -> None:
    ctx.trace.append(TraceRecord(
        case_id=case_id,
        node_id=boundary_id,
        node_name=boundary_name or boundary_id,
        node_type="boundaryEvent",
        start_time=ctx.env.now,
        end_time=ctx.env.now,
        resource_id=None,
        resource_capacity=None,
        is_manual=False,
        document_ids=None,
        scenario_id=ctx.scenario_id,
        replication=ctx.replication,
        token_id=token_id,
        boundary_event_id=boundary_id,
    ))


def _documents_for_activity(ctx: SimulationContext, activity_id: str) -> list[str]:
    docs: list[str] = []
    for d in ctx.model.documents.values():
        if d.source_activity == activity_id or d.target_activity == activity_id:
            docs.append(d.object_ref or d.id)
    docs.sort()
    return docs


def _condition_context(
    ctx: SimulationContext,
    state: CaseState,
    token: Token,
    current_node: str,
) -> dict[str, dict[str, Any]]:
    scenario = ctx.model.scenario
    return {
        "case": {
            "id": state.case_id,
            "token_id": token.token_id,
            "group_id": token.group_id,
            "current_node": current_node,
            "completed_cases": ctx.completed_cases,
        },
        "scenario": {
            "id": scenario.id if scenario else "default",
            "run_mode": scenario.run_mode if scenario else "horizon",
            "target_cases": scenario.target_cases if scenario else None,
            "replication": ctx.replication,
        },
        "context": {
            "time": float(ctx.env.now),
            "case_counter": ctx.case_counter,
        },
    }
