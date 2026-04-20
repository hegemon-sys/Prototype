"""Mapper: Tables -> AbstractModel (VKR 2.5.3, Stage 3 of transformation).

Turns the tabular representation into the platform-independent DES model
consumed by the instantiator. No SimPy here.
"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd

from .model.abstract import (
    AbstractActivity,
    AbstractArrivalSource,
    AbstractDocument,
    AbstractManualAction,
    AbstractModel,
    AbstractResource,
    AbstractRoutingPoint,
    AbstractSignalEvent,
    Distribution,
    ScenarioConfig,
)
from .model.tables import Tables


def map_to_abstract(tables: Tables, scenario_id: str | None = None) -> AbstractModel:
    """Build an AbstractModel. `scenario_id` selects which scenario to attach."""
    model = AbstractModel()

    for _, a in tables.activities.iterrows():
        kind = _value_or_none(a.get("time_distribution")) or "deterministic"
        params = _decode_params(a.get("time_params"))
        resource_ref = _value_or_none(a.get("resource_ref")) or _value_or_none(a.get("lane_id"))
        priority = _value_or_none(a.get("priority"))
        model.activities[a["id"]] = AbstractActivity(
            id=a["id"],
            name=a.get("name") or a["id"],
            type=a.get("type") or "task",
            duration=Distribution(kind=kind, params=params),
            resource_id=resource_ref,
            priority=int(priority) if priority is not None and not _is_nan(priority) else None,
            multi_instance=bool(_value_or_none(a.get("multi_instance")) or False),
            mi_sequential=bool(_value_or_none(a.get("mi_sequential")) if _value_or_none(a.get("mi_sequential")) is not None else True),
            mi_cardinality=max(1, int(_value_or_none(a.get("mi_cardinality")) or 1)),
            loop_max=max(1, int(_value_or_none(a.get("loop_max")) or 1)),
        )

    for _, g in tables.gateways.iterrows():
        model.routing_points[g["id"]] = AbstractRoutingPoint(
            id=g["id"],
            name=g.get("name") or g["id"],
            kind=g["kind"],
            direction=g["direction"],
            or_join_activation=g.get("or_join_activation"),
        )

    for _, e in tables.events.iterrows():
        if e["kind"] == "start":
            kind = e.get("arrival_distribution")
            if kind:
                params = _decode_params(e.get("arrival_params"))
                model.arrival_sources[e["id"]] = AbstractArrivalSource(
                    id=e["id"],
                    name=e.get("name") or e["id"],
                    interarrival=Distribution(kind=kind, params=params),
                )
            else:
                # Single-shot start: deterministic arrival at t=0.
                model.arrival_sources[e["id"]] = AbstractArrivalSource(
                    id=e["id"],
                    name=e.get("name") or e["id"],
                    interarrival=Distribution(kind="deterministic", params={"value": 0.0}),
                )
        elif e["kind"] == "end":
            model.end_nodes.add(e["id"])
        else:
            duration = None
            if e.get("arrival_distribution"):
                duration = Distribution(
                    kind=e["arrival_distribution"],
                    params=_decode_params(e.get("arrival_params")),
                )
            model.signal_events[e["id"]] = AbstractSignalEvent(
                id=e["id"],
                name=e.get("name") or e["id"],
                kind="timer" if e.get("trigger") == "timer" else "signal",
                interrupting=bool(e.get("interrupting", True)),
                attached_to=e.get("attached_to"),
                duration=duration,
            )

    for _, r in tables.resources.iterrows():
        capacity = int(_value_or_none(r.get("capacity")) or 1)
        model.resources[r["id"]] = AbstractResource(
            id=r["id"],
            name=r.get("name") or r["id"],
            capacity=max(capacity, 1),
            policy=_value_or_none(r.get("policy")) or "fifo",
        )

    for _, f in tables.flows.iterrows():
        prob = f.get("probability")
        prob = float(prob) if prob is not None and not _is_nan(prob) else None
        cond = _value_or_none(f.get("condition")) or None
        is_default = bool(_value_or_none(f.get("is_default")) or False)
        model.edges.append((f["source_id"], f["target_id"], prob, cond, is_default))

    if not tables.documents.empty:
        for _, d in tables.documents.iterrows():
            did = _value_or_none(d.get("id"))
            if not did:
                continue
            model.documents[did] = AbstractDocument(
                id=did,
                name=_value_or_none(d.get("name")) or did,
                kind=_value_or_none(d.get("kind")) or "document",
                object_ref=_value_or_none(d.get("object_ref")),
                source_activity=_value_or_none(d.get("source_activity")),
                target_activity=_value_or_none(d.get("target_activity")),
            )

    if not tables.manual_actions.empty:
        for _, ma in tables.manual_actions.iterrows():
            aid = _value_or_none(ma.get("activity_id"))
            if not aid:
                continue
            model.manual_actions[aid] = AbstractManualAction(
                activity_id=aid,
                activity_name=_value_or_none(ma.get("activity_name")) or aid,
                lane_id=_value_or_none(ma.get("lane_id")),
                resource_ref=_value_or_none(ma.get("resource_ref")),
            )

    model.scenario = _select_scenario(tables, scenario_id)
    return model


def _decode_params(raw: Any) -> dict[str, float]:
    if raw is None or _is_nan(raw):
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return {}


def _is_nan(v: Any) -> bool:
    try:
        return v != v  # NaN is the only value unequal to itself
    except Exception:
        return False


def _select_scenario(tables: Tables, scenario_id: str | None) -> ScenarioConfig:
    df = tables.scenarios
    if df.empty:
        return ScenarioConfig(id="default", name="default", duration=3600.0, seed=42, replications=1)
    if scenario_id:
        match = df[df["id"] == scenario_id]
        if match.empty:
            raise ValueError(f"Scenario '{scenario_id}' not found. Available: {df['id'].tolist()}")
        row = match.iloc[0]
    else:
        base = df[df["is_base"].fillna(False).astype(bool)]
        row = base.iloc[0] if not base.empty else df.iloc[0]
    payload = {
        "id": row["id"],
        "name": row.get("name") or row["id"],
        "duration": float(row["duration"]) if _value_or_none(row.get("duration")) is not None else 3600.0,
        "seed": int(row["seed"]) if _value_or_none(row.get("seed")) is not None else 42,
        "replications": int(row["replications"]) if _value_or_none(row.get("replications")) is not None else 1,
        "warmup": float(_value_or_none(row.get("warmup")) or 0.0),
        "run_mode": _normalise_run_mode(_value_or_none(row.get("run_mode"))),
        "target_cases": _value_or_none(row.get("target_cases")),
    }

    overrides = _decode_overrides(_value_or_none(row.get("overrides")))
    for key in ("duration", "seed", "replications", "warmup", "run_mode", "target_cases"):
        if key in overrides and overrides[key] not in (None, ""):
            payload[key] = overrides[key]

    if payload["target_cases"] is not None:
        payload["target_cases"] = int(payload["target_cases"])
    if payload["run_mode"] in {"ncases", "throughput_until_n"} and not payload["target_cases"]:
        payload["target_cases"] = 1

    return ScenarioConfig(
        id=str(payload["id"]),
        name=str(payload["name"]),
        duration=float(payload["duration"]),
        seed=int(payload["seed"]),
        replications=int(payload["replications"]),
        warmup=float(payload["warmup"]),
        run_mode=_normalise_run_mode(payload["run_mode"]),
        target_cases=int(payload["target_cases"]) if payload["target_cases"] is not None else None,
    )


def _value_or_none(v: Any) -> Any | None:
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except Exception:
        pass
    return v


def _decode_overrides(raw: Any) -> dict[str, Any]:
    val = _value_or_none(raw)
    if val is None:
        return {}
    if isinstance(val, dict):
        return val
    if isinstance(val, str):
        try:
            decoded = json.loads(val)
            if isinstance(decoded, dict):
                return decoded
        except json.JSONDecodeError:
            return {}
    return {}


def _normalise_run_mode(raw: Any) -> str:
    val = str(raw or "horizon").strip().lower()
    aliases = {
        "horizon": "horizon",
        "duration": "horizon",
        "ncases": "ncases",
        "n_cases": "ncases",
        "throughput_until_n": "throughput_until_n",
        "throughput": "throughput_until_n",
    }
    return aliases.get(val, "horizon")
