"""BPMN+BPSim parser (VKR 2.5.2, Stage 1 of transformation).

Two-pass parse:
  Pass 1 — structural layer (process, tasks, events, gateways, flows, lanes).
  Pass 2 — parametric layer (BPSim inside extensionElements) and ssot-ext.

Output: a Tables container ready for the validator and mapper.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pandas as pd
from lxml import etree

from .model.tables import Tables, create_empty_tables
from .namespaces import BPMN_NS, BPSIM_NS, SSOT_EXT_NS, bpmn, bpsim, ssot


# BPMN elements we recognise as tasks (VKR 2.6.3: all task types collapse to
# one class in the MVP).
TASK_TAGS = {
    bpmn("task"),
    bpmn("userTask"),
    bpmn("serviceTask"),
    bpmn("sendTask"),
    bpmn("receiveTask"),
    bpmn("scriptTask"),
    bpmn("manualTask"),
    bpmn("businessRuleTask"),
    # callActivity is treated as an opaque task in the MVP — sub-process
    # expansion is a Phase 3 concern.
    bpmn("callActivity"),
    # Parsed as an opaque activity so validator can flag presence.
    bpmn("subProcess"),
}

GATEWAY_TAGS = {
    bpmn("exclusiveGateway"): "exclusive",
    bpmn("parallelGateway"): "parallel",
    bpmn("inclusiveGateway"): "inclusive",
}

EVENT_TAGS = {
    bpmn("startEvent"): "start",
    bpmn("endEvent"): "end",
    bpmn("intermediateCatchEvent"): "intermediate_catch",
    bpmn("intermediateThrowEvent"): "intermediate_throw",
    bpmn("boundaryEvent"): "boundary",
}


class ParseError(RuntimeError):
    pass


def parse_bpmn(path: str | Path) -> Tables:
    """Parse an SSoT BPMN+BPSim file and return a Tables container."""
    path = Path(path)
    if not path.exists():
        raise ParseError(f"File not found: {path}")

    try:
        tree = etree.parse(str(path))
    except etree.XMLSyntaxError as e:
        raise ParseError(f"XML syntax error: {e}") from e
    root = tree.getroot()

    tables = create_empty_tables()
    collab_profile = _extract_collaboration_profile(root)
    tables.has_collaboration = collab_profile["has_collaboration"]
    tables.process_count = collab_profile["process_count"]
    tables.participants_count = collab_profile["participants_count"]
    tables.message_flows_count = collab_profile["message_flows_count"]
    if collab_profile["has_collaboration"] and collab_profile["message_flows_count"] > 0:
        tables.warnings.append(
            f"Collaboration contains {collab_profile['message_flows_count']} messageFlow(s); "
            "only sequenceFlow semantics are executable in this runtime."
        )

    # --- Pass 1: structural layer ------------------------------------------
    process = _find_main_process(root, tables.warnings, collab_profile)
    if process is None:
        raise ParseError("No <bpmn:process> found")
    tables.process_id = process.get("id")
    tables.selected_process_id = tables.process_id

    activities: list[dict[str, Any]] = []
    gateways: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    flows: list[dict[str, Any]] = []
    resources: list[dict[str, Any]] = []
    documents: list[dict[str, Any]] = []
    manual_actions: list[dict[str, Any]] = []

    lane_for_node: dict[str, str] = _build_lane_map(process)

    for child in process:
        tag = etree.QName(child).text if False else child.tag
        if tag in TASK_TAGS:
            activity_id = child.get("id")
            activity_type = etree.QName(tag).localname
            activities.append({
                "id": activity_id,
                "name": child.get("name", ""),
                "type": activity_type,
                "lane_id": lane_for_node.get(activity_id),
                "time_distribution": None,
                "time_params": None,
                "resource_ref": None,
                "priority": None,
                "multi_instance": False,
                "mi_sequential": True,
                "mi_cardinality": 1,
                "loop_max": 1,
            })
            _apply_activity_loop_characteristics(activities[-1], child)
            if activity_type == "manualTask":
                manual_actions.append({
                    "activity_id": activity_id,
                    "activity_name": child.get("name", "") or activity_id,
                    "lane_id": lane_for_node.get(activity_id),
                    "resource_ref": None,
                    "is_manual": True,
                })

            # Parse lightweight activity-document links.
            for din in child.iter(bpmn("dataInputAssociation")):
                target = _association_target_ref(din)
                if target:
                    documents.append({
                        "id": f"{activity_id}__in__{target}",
                        "name": target,
                        "kind": "link_input",
                        "object_ref": target,
                        "source_activity": None,
                        "target_activity": activity_id,
                    })
            for dout in child.iter(bpmn("dataOutputAssociation")):
                target = _association_target_ref(dout)
                if target:
                    documents.append({
                        "id": f"{activity_id}__out__{target}",
                        "name": target,
                        "kind": "link_output",
                        "object_ref": target,
                        "source_activity": activity_id,
                        "target_activity": None,
                    })
        elif tag in GATEWAY_TAGS:
            kind = GATEWAY_TAGS[tag]
            gateways.append({
                "id": child.get("id"),
                "name": child.get("name", ""),
                "kind": kind,
                # Final direction inferred after all sequence flows are known.
                "direction": "split",
                "or_join_activation": None,
            })
        elif tag in EVENT_TAGS:
            event_kind = EVENT_TAGS[tag]
            trigger = _event_trigger(child)
            events.append({
                "id": child.get("id"),
                "name": child.get("name", ""),
                "kind": event_kind,
                "trigger": trigger,
                "interrupting": child.get("cancelActivity", "true") == "true",
                "attached_to": child.get("attachedToRef"),
                "time_params": None,
                "arrival_distribution": None,
                "arrival_params": None,
            })
        elif tag == bpmn("sequenceFlow"):
            flows.append({
                "id": child.get("id"),
                "name": child.get("name", ""),
                "source_id": child.get("sourceRef"),
                "target_id": child.get("targetRef"),
                "condition": _condition_text(child),
                "probability": None,
                "is_default": False,
            })

    # Data objects/references are treated as analytical entities for reporting.
    for d in process.iter(bpmn("dataObject")):
        did = d.get("id")
        if did:
            documents.append({
                "id": did,
                "name": d.get("name", "") or did,
                "kind": "dataObject",
                "object_ref": None,
                "source_activity": None,
                "target_activity": None,
            })
    for dref in process.iter(bpmn("dataObjectReference")):
        did = dref.get("id")
        if did:
            documents.append({
                "id": did,
                "name": dref.get("name", "") or did,
                "kind": "dataObjectReference",
                "object_ref": dref.get("dataObjectRef"),
                "source_activity": None,
                "target_activity": None,
            })

    # Resources: BPMN top-level <bpmn:resource>; capacity/policy filled later
    # by BPSim pass. Laneset-only models get a synthetic resource per lane.
    for res in root.iter(bpmn("resource")):
        resources.append({
            "id": res.get("id"),
            "name": res.get("name", ""),
            "capacity": 1,
            "policy": "fifo",
            "priority_attribute": None,
        })

    # Lanes as synthetic resources if no explicit resources declared. This
    # mirrors VKR R17 simplification: lane may carry resource semantics.
    if not resources:
        for lane_id, lane_name in _collect_lanes(process):
            resources.append({
                "id": lane_id,
                "name": lane_name,
                "capacity": 1,
                "policy": "fifo",
                "priority_attribute": None,
            })

    # Mark default sequence flow on gateways (attribute "default" on gateway).
    default_flow_ids = {g.get("default") for g in process.iter(*GATEWAY_TAGS.keys()) if g.get("default")}
    for f in flows:
        if f["id"] in default_flow_ids:
            f["is_default"] = True

    tables.activities = pd.DataFrame(activities, columns=tables.activities.columns)
    tables.gateways = pd.DataFrame(gateways, columns=tables.gateways.columns)
    tables.events = pd.DataFrame(events, columns=tables.events.columns)
    tables.flows = pd.DataFrame(flows, columns=tables.flows.columns)
    tables.resources = pd.DataFrame(resources, columns=tables.resources.columns)
    tables.documents = pd.DataFrame(_deduplicate_documents(documents), columns=tables.documents.columns)
    tables.manual_actions = pd.DataFrame(manual_actions, columns=tables.manual_actions.columns)
    _infer_gateway_directions(tables)

    # --- Pass 2: BPSim + ssot-ext ------------------------------------------
    scenarios = _parse_bpsim_scenarios(root)
    tables.scenarios = pd.DataFrame(scenarios, columns=tables.scenarios.columns)

    _apply_element_parameters(root, tables)
    _apply_ssot_extensions(root, tables)
    _bind_activities_to_resources(tables)
    _sync_manual_actions_resource_refs(tables)
    tables.validation_metadata = _parse_validation_metadata(root)

    return tables


def _bind_activities_to_resources(tables: Tables) -> None:
    """MVP heuristic (VKR R17 simplification): when an activity lacks an
    explicit resource_ref but a single top-level resource exists, bind it.
    When a lane id is itself a resource, prefer that.
    """
    if tables.resources.empty or tables.activities.empty:
        return
    resource_ids = set(tables.resources["id"].tolist())
    single_resource = tables.resources["id"].iloc[0] if len(tables.resources) == 1 else None
    for idx, act in tables.activities.iterrows():
        current = act.get("resource_ref")
        if isinstance(current, str) and current:
            continue
        lane = act.get("lane_id")
        if isinstance(lane, str) and lane in resource_ids:
            tables.activities.at[idx, "resource_ref"] = lane
        elif single_resource is not None:
            tables.activities.at[idx, "resource_ref"] = single_resource


def _sync_manual_actions_resource_refs(tables: Tables) -> None:
    if tables.manual_actions.empty:
        return
    by_id = tables.activities.set_index("id")
    for idx, row in tables.manual_actions.iterrows():
        aid = row["activity_id"]
        if aid in by_id.index:
            tables.manual_actions.at[idx, "resource_ref"] = by_id.at[aid, "resource_ref"]


# --- helpers ---------------------------------------------------------------

def _extract_collaboration_profile(root) -> dict[str, int | bool]:
    collaborations = list(root.iter(bpmn("collaboration")))
    participants = [p for c in collaborations for p in c.iter(bpmn("participant"))]
    message_flows = [m for c in collaborations for m in c.iter(bpmn("messageFlow"))]
    process_count = sum(1 for _ in root.iter(bpmn("process")))
    return {
        "has_collaboration": bool(collaborations),
        "participants_count": len(participants),
        "message_flows_count": len(message_flows),
        "process_count": process_count,
    }


def _find_main_process(
    root,
    _warnings: list[str] | None = None,
    collab_profile: dict[str, int | bool] | None = None,
) -> Any | None:
    all_procs = list(root.iter(bpmn("process")))
    if not all_procs:
        return None
    candidates = [p for p in all_procs if p.find(bpmn("startEvent")) is not None]
    if not candidates:
        candidates = all_procs
    # Pick the process with the most direct children (largest = most complete model).
    chosen = max(candidates, key=lambda p: sum(1 for _ in p))
    if len(all_procs) > 1 and _warnings is not None:
        pid = chosen.get("id", "?")
        part_cnt = int((collab_profile or {}).get("participants_count", 0))
        msg_cnt = int((collab_profile or {}).get("message_flows_count", 0))
        _warnings.append(
            f"Collaboration contains {len(all_procs)} process(es); "
            f"simulating only '{pid}' (largest with startEvent). "
            f"{len(all_procs) - 1} process(es) ignored — "
            "multi-process collaboration is not supported in this MVP."
        )
        if part_cnt or msg_cnt:
            _warnings.append(
                f"Collaboration profile: participants={part_cnt}, message_flows={msg_cnt}. "
                "Validator enforces supported subset and can block unsupported models."
            )
    return chosen


def _build_lane_map(process) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for lane in process.iter(bpmn("lane")):
        lane_id = lane.get("id")
        for ref in lane.iter(bpmn("flowNodeRef")):
            if ref.text:
                mapping[ref.text.strip()] = lane_id
    return mapping


def _collect_lanes(process) -> list[tuple[str, str]]:
    return [(lane.get("id"), lane.get("name", lane.get("id"))) for lane in process.iter(bpmn("lane"))]


def _apply_activity_loop_characteristics(row: dict[str, Any], node) -> None:
    mi = node.find(bpmn("multiInstanceLoopCharacteristics"))
    if mi is not None:
        row["multi_instance"] = True
        row["mi_sequential"] = (mi.get("isSequential", "true").lower() == "true")
        cardinality = mi.find(bpmn("loopCardinality"))
        if cardinality is not None and cardinality.text:
            try:
                row["mi_cardinality"] = max(1, int(float(cardinality.text.strip())))
            except ValueError:
                row["mi_cardinality"] = 1
    std_loop = node.find(bpmn("standardLoopCharacteristics"))
    if std_loop is not None:
        loop_max = std_loop.get("loopMaximum")
        if loop_max:
            try:
                row["loop_max"] = max(1, int(float(loop_max)))
            except ValueError:
                row["loop_max"] = 1


def _infer_gateway_directions(tables: Tables) -> None:
    if tables.gateways.empty:
        return
    out_counts = tables.flows.groupby("source_id").size().to_dict()
    in_counts = tables.flows.groupby("target_id").size().to_dict()
    for idx, gw in tables.gateways.iterrows():
        gid = gw["id"]
        incoming = int(in_counts.get(gid, 0))
        outgoing = int(out_counts.get(gid, 0))
        if outgoing > incoming:
            direction = "split"
        elif incoming > outgoing:
            direction = "join"
        else:
            direction = "split"
        tables.gateways.at[idx, "direction"] = direction


def _event_trigger(ev) -> str | None:
    for child in ev:
        local = etree.QName(child).localname
        if local.endswith("EventDefinition"):
            return local.replace("EventDefinition", "").lower() or None
    return None


def _condition_text(flow) -> str | None:
    cond = flow.find(bpmn("conditionExpression"))
    if cond is not None and cond.text:
        return cond.text.strip()
    return None


def _parse_distribution(elem) -> tuple[str, dict[str, float]] | tuple[None, None]:
    """Decode a BPSim <bpsim:*Distribution> element into (kind, params)."""
    if elem is None:
        return None, None
    local = etree.QName(elem).localname
    mapping = {
        "NormalDistribution": ("normal", {"mean": "mean", "stddev": "standardDeviation"}),
        "UniformDistribution": ("uniform", {"min": "min", "max": "max"}),
        "TriangularDistribution": ("triangular", {"min": "min", "mode": "mode", "max": "max"}),
        "ExponentialDistribution": ("exponential", {"mean": "mean"}),
        "LogNormalDistribution": ("lognormal", {"mean": "mean", "stddev": "standardDeviation"}),
        "PoissonDistribution": ("poisson", {"mean": "mean"}),
        "ConstantDistribution": ("deterministic", {"value": "value"}),
        "DeterministicDistribution": ("deterministic", {"value": "value"}),
    }
    if local not in mapping:
        return None, None
    kind, attr_map = mapping[local]
    params = {}
    for pkey, xattr in attr_map.items():
        raw = elem.get(xattr)
        if raw is None:
            # Some BPSim dialects use child elements instead of attributes.
            child = elem.find(bpsim(xattr)) or elem.find(xattr)
            if child is not None and child.text:
                raw = child.text
        if raw is not None:
            params[pkey] = float(raw)
    return kind, params


def _parse_bpsim_scenarios(root) -> list[dict[str, Any]]:
    scenarios: list[dict[str, Any]] = []
    for sc in root.iter(bpsim("Scenario")):
        sid = sc.get("id") or sc.get("name") or f"scenario_{len(scenarios)}"
        duration = _get_scenario_attr(sc, "duration", default=3600.0)
        seed = int(_get_scenario_attr(sc, "seed", default=42))
        replications = int(_get_scenario_attr(sc, "replications", default=1))
        warmup = _get_scenario_attr(sc, "warmup", default=0.0)
        scenarios.append({
            "id": sid,
            "name": sc.get("name", sid),
            "duration": duration,
            "seed": seed,
            "replications": replications,
            "warmup": warmup,
            "is_base": sc.get("base", "true") == "true",
            "run_mode": _get_scenario_attr(sc, "runMode", default="horizon"),
            "target_cases": _coerce_int(_get_scenario_attr(sc, "targetCases", default=None), default=None),
            "overrides": {},
        })
    if not scenarios:
        # Back-stop: a single default scenario so the MVP still runs when
        # the artifact forgot to declare ScenarioParameters. The validator
        # will flag the missing scenario.
        scenarios.append({
            "id": "default",
            "name": "default",
            "duration": 3600.0,
            "seed": 42,
            "replications": 1,
            "warmup": 0.0,
            "is_base": True,
            "run_mode": "horizon",
            "target_cases": None,
            "overrides": {},
        })
    return scenarios


def _get_scenario_attr(sc, name: str, default):
    direct = sc.get(name)
    if direct is not None:
        try:
            return float(direct)
        except ValueError:
            return direct
    # Nested child in BPSim is often <bpsim:ScenarioParameters><bpsim:Duration>…
    params = sc.find(bpsim("ScenarioParameters"))
    if params is not None:
        # Look for a child whose localname matches case-insensitively.
        for child in params:
            local = etree.QName(child).localname
            if local.lower() == name.lower():
                if child.text:
                    try:
                        return float(child.text)
                    except ValueError:
                        return child.text
                attr = child.get("value")
                if attr is not None:
                    try:
                        return float(attr)
                    except ValueError:
                        return attr
    return default


def _apply_element_parameters(root, tables: Tables) -> None:
    """Fill time/control/resource parameters into tables by elementRef."""
    for ep in root.iter(bpsim("ElementParameters")):
        ref = ep.get("elementRef")
        if not ref:
            continue
        # TimeParameters -> processingTime distribution
        time_params = ep.find(bpsim("TimeParameters"))
        if time_params is not None:
            proc = time_params.find(bpsim("ProcessingTime"))
            if proc is not None:
                dist_elem = _first_child(proc)
                kind, params = _parse_distribution(dist_elem)
                if kind is not None:
                    _set_activity_time(tables, ref, kind, params)

        # ControlParameters -> XOR branch probability, inter-arrival
        control = ep.find(bpsim("ControlParameters"))
        if control is not None:
            prob_elem = control.find(bpsim("Probability"))
            if prob_elem is not None:
                try:
                    prob_val = float(_first_value(prob_elem))
                except (TypeError, ValueError):
                    prob_val = None
                if prob_val is not None:
                    _set_flow_probability(tables, ref, prob_val)
            inter = control.find(bpsim("InterTriggerTimer"))
            if inter is not None:
                dist_elem = _first_child(inter)
                kind, params = _parse_distribution(dist_elem)
                if kind is not None:
                    _set_event_arrival(tables, ref, kind, params)

        # ResourceParameters -> capacity, mark as resource
        res_params = ep.find(bpsim("ResourceParameters"))
        if res_params is not None:
            qty_elem = res_params.find(bpsim("Quantity"))
            qty = None
            if qty_elem is not None:
                try:
                    qty = int(float(_first_value(qty_elem) or "1"))
                except (TypeError, ValueError):
                    qty = 1
            _set_resource_capacity(tables, ref, qty or 1)

        # PriorityParameters -> priority integer
        prio = ep.find(bpsim("PriorityParameters"))
        if prio is not None:
            inter = prio.find(bpsim("InterruptibleTaskPriority")) or prio.find(bpsim("Priority"))
            if inter is not None:
                try:
                    pv = int(float(_first_value(inter) or "0"))
                    _set_activity_priority(tables, ref, pv)
                except (TypeError, ValueError):
                    pass


def _first_child(elem):
    for c in elem:
        return c
    return None


def _first_value(elem) -> str | None:
    if elem is None:
        return None
    if elem.text and elem.text.strip():
        return elem.text.strip()
    for attr in ("value", "Value"):
        v = elem.get(attr)
        if v is not None:
            return v
    child = _first_child(elem)
    if child is not None:
        return _first_value(child)
    return None


def _set_activity_time(tables: Tables, ref: str, kind: str, params: dict[str, float]) -> None:
    mask = tables.activities["id"] == ref
    if mask.any():
        tables.activities.loc[mask, "time_distribution"] = kind
        tables.activities.loc[mask, "time_params"] = [json.dumps(params)] * mask.sum()


def _set_activity_priority(tables: Tables, ref: str, value: int) -> None:
    mask = tables.activities["id"] == ref
    if mask.any():
        tables.activities.loc[mask, "priority"] = value


def _set_flow_probability(tables: Tables, ref: str, value: float) -> None:
    mask = tables.flows["id"] == ref
    if mask.any():
        tables.flows.loc[mask, "probability"] = value


def _set_event_arrival(tables: Tables, ref: str, kind: str, params: dict[str, float]) -> None:
    mask = tables.events["id"] == ref
    if mask.any():
        tables.events.loc[mask, "arrival_distribution"] = kind
        tables.events.loc[mask, "arrival_params"] = [json.dumps(params)] * mask.sum()


def _set_resource_capacity(tables: Tables, ref: str, capacity: int) -> None:
    mask = tables.resources["id"] == ref
    if mask.any():
        tables.resources.loc[mask, "capacity"] = capacity
    else:
        # Parameters can also target a lane id; lane-as-resource handled in
        # activity pass, so we attach capacity to the activity's resource_ref
        # via lane reverse lookup. We also try adding a new resource row.
        new_row = {
            "id": ref, "name": ref, "capacity": capacity, "policy": "fifo",
            "priority_attribute": None,
        }
        tables.resources.loc[len(tables.resources)] = new_row


def _apply_ssot_extensions(root, tables: Tables) -> None:
    # ResourcePolicy
    for rp in root.iter(ssot("ResourcePolicy")):
        resource_ref = rp.get("resourceRef")
        strategy = (rp.get("strategy") or "FIFO").lower()
        strategy = {"fifo": "fifo", "lifo": "lifo", "priority": "priority"}.get(strategy, "fifo")
        if resource_ref:
            mask = tables.resources["id"] == resource_ref
            if mask.any():
                tables.resources.loc[mask, "policy"] = strategy
                prio_attr = rp.get("priorityAttribute")
                if prio_attr:
                    tables.resources.loc[mask, "priority_attribute"] = prio_attr

    # ORJoinActivation (parsed only; runtime is Phase 3).
    for orj in root.iter(ssot("ORJoinActivation")):
        gw_ref = orj.get("gatewayRef")
        spec = (orj.text or "").strip() or orj.get("condition")
        if gw_ref:
            mask = tables.gateways["id"] == gw_ref
            if mask.any():
                tables.gateways.loc[mask, "or_join_activation"] = spec

    # ScenarioSet: already covered by BPSim scenarios pass; here we fold in
    # overrides per scenario if the artifact specifies them as ssot-ext.
    for sset in root.iter(ssot("ScenarioSet")):
        base_ref = sset.get("baseScenarioRef")
        for variant in sset.iter(ssot("Scenario")):
            vid = variant.get("id")
            if not vid:
                continue
            overrides = {ov.get("target"): ov.get("value") for ov in variant.iter(ssot("Override")) if ov.get("target")}
            # Append as a new scenario row (non-base).
            tables.scenarios.loc[len(tables.scenarios)] = {
                "id": vid,
                "name": variant.get("name", vid),
                "duration": _coerce_float(variant.get("duration"), default=None),
                "seed": _coerce_int(variant.get("seed"), default=None),
                "replications": _coerce_int(variant.get("replications"), default=None),
                "warmup": _coerce_float(variant.get("warmup"), default=0.0),
                "is_base": False,
                "run_mode": variant.get("runMode"),
                "target_cases": _coerce_int(variant.get("targetCases"), default=None),
                "overrides": overrides,
            }
            if base_ref:
                base_mask = tables.scenarios["id"] == base_ref
                if base_mask.any():
                    base_row = tables.scenarios.loc[base_mask].iloc[0]
                    idx = tables.scenarios.index[-1]
                    for col in ("duration", "seed", "replications", "warmup", "run_mode", "target_cases"):
                        if pd.isna(tables.scenarios.at[idx, col]) or tables.scenarios.at[idx, col] is None:
                            tables.scenarios.at[idx, col] = base_row[col]


def _parse_validation_metadata(root) -> dict[str, Any]:
    meta = {}
    for vm in root.iter(ssot("ValidationMetadata")):
        for child in vm:
            local = etree.QName(child).localname
            meta[local] = (child.text or child.get("value") or "").strip()
        break
    return meta


def _coerce_float(raw, default):
    if raw is None:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _coerce_int(raw, default):
    if raw is None:
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


def _association_target_ref(assoc) -> str | None:
    target = assoc.find(bpmn("targetRef"))
    if target is not None and target.text:
        return target.text.strip()
    return None


def _deduplicate_documents(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        did = item.get("id")
        if not did or did in seen:
            continue
        seen.add(did)
        out.append(item)
    return out
