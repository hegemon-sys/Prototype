"""Validator for the SSoT artifact (VKR 2.5.4, Stage 2 of transformation).

Phase 1 coverage (per the approved plan):

  IMPLEMENTED (blocking):
    R1  single startEvent + at least one endEvent
    R2  every element reachable from start
    R3  every element reaches an end; no dangling sequence flows
    R4  unique ids across activities, gateways, events, flows
    R8  branching is explicit via gateways + conditionExpression subset is safe
    R19 timer-based waits are explicitly parameterised
    R20 start triggers provide arrival distributions
    R15 each activity has TimeParameters (processing time distribution)
    R16 XOR split: outgoing probabilities sum to 1.0 (tolerance 1e-3)
    R17 each activity either has explicit resource or inherits one via lane
    R21 ScenarioParameters present (duration, seed, replications)
    R22 XML parses (checked by the parser; here just a marker)
    R23 referential integrity: every id reference targets an existing element
    R24 collaboration/message flow policy is supported by runtime subset

  WARNING_ONLY:
    R5  task has a non-empty name
    R7  no subProcess inside the current process
    R9  gateway kind is declared (exclusive/parallel/inclusive)
    R10 sequence flows between the same pair are not duplicated
    R18 resource capacity is a positive integer
    R25 ValidationMetadata block is present

  PHASE 3 / CLASSIFIED:
    R6  activity atomicity (expert-review severity)
    R11 OR-Join activation specification for inclusive joins
    R12 multi-instance activities are explicitly parameterised
    R13 boundary events are structurally valid
    R14 explicit loop bounds are valid where declared
    R26 external formal verification status is recorded (external severity)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal

import pandas as pd

from .condition_eval import validate_condition_expression
from .model.tables import Tables


Status = Literal["PASS", "FAIL", "WARN", "SKIPPED"]
Severity = Literal["blocking", "warning", "info", "expert-review", "external"]


@dataclass
class RuleResult:
    rule_id: str
    status: Status
    severity: Severity
    message: str

    def is_blocking_failure(self) -> bool:
        return self.severity == "blocking" and self.status == "FAIL"


@dataclass
class ValidationReport:
    results: list[RuleResult] = field(default_factory=list)

    def add(self, rr: RuleResult) -> None:
        self.results.append(rr)

    def is_blocking(self) -> bool:
        return any(r.is_blocking_failure() for r in self.results)

    def summary(self) -> dict[str, int]:
        c = {"PASS": 0, "FAIL": 0, "WARN": 0, "SKIPPED": 0}
        for r in self.results:
            c[r.status] = c.get(r.status, 0) + 1
        return c

    def render(self, hint: str | None = None) -> str:
        lines = []
        for r in self.results:
            lines.append(f"[{r.status:<7}] {r.rule_id:<4} ({r.severity}) — {r.message}")
        s = self.summary()
        lines.append(
            f"\nTotal: PASS={s['PASS']} FAIL={s['FAIL']} "
            f"WARN={s['WARN']} SKIPPED={s['SKIPPED']}"
        )
        if hint:
            lines.append("")
            lines.append(hint)
        return "\n".join(lines)

    def parameter_gaps(self) -> list[str]:
        """Return the set of failing rule ids that signal missing BPSim
        parameters (R15 = TimeParameters, R16 = XOR probabilities,
        R21 = Scenario block)."""
        return [r.rule_id for r in self.results
                if r.status == "FAIL" and r.rule_id in {"R15", "R16", "R21"}]


# --- rules -----------------------------------------------------------------

def _r1_start_end(t: Tables) -> RuleResult:
    starts = t.events[t.events["kind"] == "start"]
    ends = t.events[t.events["kind"] == "end"]
    if len(starts) != 1:
        return RuleResult("R1", "FAIL", "blocking",
                          f"Expected exactly one startEvent, found {len(starts)}")
    if len(ends) < 1:
        return RuleResult("R1", "FAIL", "blocking", "No endEvent declared")
    return RuleResult("R1", "PASS", "blocking",
                      f"1 start, {len(ends)} end event(s)")


def _all_node_ids(t: Tables) -> set[str]:
    ids: set[str] = set()
    ids.update(t.activities["id"].dropna().tolist())
    ids.update(t.gateways["id"].dropna().tolist())
    ids.update(t.events["id"].dropna().tolist())
    return ids


def _successors(t: Tables) -> dict[str, list[str]]:
    m: dict[str, list[str]] = {}
    for _, row in t.flows.iterrows():
        m.setdefault(row["source_id"], []).append(row["target_id"])
    return m


def _predecessors(t: Tables) -> dict[str, list[str]]:
    m: dict[str, list[str]] = {}
    for _, row in t.flows.iterrows():
        m.setdefault(row["target_id"], []).append(row["source_id"])
    return m


def _r2_reachable_from_start(t: Tables) -> RuleResult:
    starts = t.events[t.events["kind"] == "start"]["id"].tolist()
    if not starts:
        return RuleResult("R2", "SKIPPED", "blocking",
                          "No startEvent — reachability skipped (see R1)")
    succ = _successors(t)
    visited: set[str] = set()
    stack = list(starts)
    while stack:
        n = stack.pop()
        if n in visited:
            continue
        visited.add(n)
        stack.extend(succ.get(n, []))
    # Boundary events are reachable through their attached activity, even if
    # they do not have an incoming sequenceFlow edge in BPMN XML.
    boundary_map = t.events[t.events["kind"] == "boundary"][["id", "attached_to"]]
    for _, row in boundary_map.iterrows():
        boundary_id = row["id"]
        attached_to = row.get("attached_to")
        if attached_to in visited:
            stack = [boundary_id]
            while stack:
                n = stack.pop()
                if n in visited:
                    continue
                visited.add(n)
                stack.extend(succ.get(n, []))
    all_ids = _all_node_ids(t)
    unreachable = all_ids - visited
    if unreachable:
        return RuleResult("R2", "FAIL", "blocking",
                          f"Unreachable from start: {sorted(unreachable)}")
    return RuleResult("R2", "PASS", "blocking",
                      f"All {len(all_ids)} nodes reachable from start")


def _r3_reaches_end(t: Tables) -> RuleResult:
    ends = t.events[t.events["kind"] == "end"]["id"].tolist()
    if not ends:
        return RuleResult("R3", "SKIPPED", "blocking",
                          "No endEvent — co-reachability skipped (see R1)")
    pred = _predecessors(t)
    visited: set[str] = set()
    stack = list(ends)
    while stack:
        n = stack.pop()
        if n in visited:
            continue
        visited.add(n)
        stack.extend(pred.get(n, []))
    all_ids = _all_node_ids(t)
    dead = all_ids - visited
    if dead:
        return RuleResult("R3", "FAIL", "blocking",
                          f"Cannot reach an endEvent: {sorted(dead)}")
    return RuleResult("R3", "PASS", "blocking",
                      "All nodes can reach some end")


def _r4_unique_ids(t: Tables) -> RuleResult:
    ids: list[str] = []
    for df in (t.activities, t.gateways, t.events, t.flows):
        ids.extend(df["id"].dropna().tolist())
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        return RuleResult("R4", "FAIL", "blocking",
                          f"Duplicate ids: {sorted(dup)}")
    return RuleResult("R4", "PASS", "blocking",
                      f"All {len(ids)} ids are unique")


def _r15_time_parameters(t: Tables) -> RuleResult:
    missing = t.activities[t.activities["time_distribution"].isna()]["id"].tolist()
    if missing:
        return RuleResult("R15", "FAIL", "blocking",
                          f"Activities without TimeParameters: {missing}")
    return RuleResult("R15", "PASS", "blocking",
                      f"All {len(t.activities)} activities have TimeParameters")


def _r8_explicit_routing_and_conditions(t: Tables) -> RuleResult:
    gateway_ids = set(t.gateways["id"].dropna().tolist())
    split_counts = t.flows.groupby("source_id").size().to_dict()
    bad_splits: list[str] = []
    for src, count in split_counts.items():
        if int(count) > 1 and src not in gateway_ids:
            bad_splits.append(str(src))
    unsupported_conditions: list[str] = []
    for _, flow in t.flows.iterrows():
        cond = flow.get("condition")
        if isinstance(cond, str) and cond.strip():
            check = validate_condition_expression(cond)
            if not check.supported:
                unsupported_conditions.append(f"{flow['id']}: {check.reason}")
    if bad_splits or unsupported_conditions:
        parts: list[str] = []
        if bad_splits:
            parts.append(f"Non-gateway branching nodes: {sorted(set(bad_splits))}")
        if unsupported_conditions:
            parts.append(f"Unsupported conditionExpression: {unsupported_conditions[:3]}")
        return RuleResult("R8", "FAIL", "blocking", "; ".join(parts))
    return RuleResult("R8", "PASS", "blocking", "Branching is gateway-explicit and conditions use safe subset")


def _r19_timer_waits_are_parameterised(t: Tables) -> RuleResult:
    waits = t.events[
        (t.events["kind"].isin(["boundary", "intermediate_catch"]))
        & (t.events["trigger"].fillna("").astype(str) == "timer")
    ]
    if waits.empty:
        return RuleResult("R19", "PASS", "blocking", "No timer-based waiting events detected")
    missing = waits[waits["arrival_distribution"].fillna("").astype(str).str.strip() == ""]["id"].tolist()
    if missing:
        return RuleResult(
            "R19",
            "FAIL",
            "blocking",
            f"Timer events without InterTriggerTimer distribution: {missing}",
        )
    return RuleResult("R19", "PASS", "blocking", f"Timer waiting events parameterised: {len(waits)}")


def _r20_start_arrivals(t: Tables) -> RuleResult:
    starts = t.events[t.events["kind"] == "start"]
    if starts.empty:
        return RuleResult("R20", "SKIPPED", "blocking", "No start events (see R1)")
    missing = starts[starts["arrival_distribution"].fillna("").astype(str).str.strip() == ""]["id"].tolist()
    if missing:
        return RuleResult("R20", "FAIL", "blocking", f"Start events without arrival distribution: {missing}")
    return RuleResult("R20", "PASS", "blocking", f"All {len(starts)} start events have arrival distribution")


def _r16_xor_probabilities(t: Tables) -> RuleResult:
    tol = 1e-3
    problems: list[str] = []
    xor_splits = t.gateways[
        (t.gateways["kind"] == "exclusive") & (t.gateways["direction"] == "split")
    ]
    for _, gw in xor_splits.iterrows():
        out = t.flows[t.flows["source_id"] == gw["id"]]
        if len(out) <= 1:
            continue
        probs = out["probability"].dropna().astype(float).tolist()
        is_default = out["is_default"].fillna(False).astype(bool).tolist()
        # If a default is declared, the remaining flows' probabilities should
        # sum to <= 1.0 + tol (the default flow carries the residual).
        has_default = any(is_default)
        total = sum(probs)
        if has_default:
            if total > 1.0 + tol:
                problems.append(f"{gw['id']}: probabilities sum to {total:.3f} (>1)")
        else:
            if abs(total - 1.0) > tol:
                problems.append(
                    f"{gw['id']}: probabilities sum to {total:.3f}, expected 1.0"
                )
    if problems:
        return RuleResult("R16", "FAIL", "blocking", "; ".join(problems))
    return RuleResult("R16", "PASS", "blocking",
                      f"XOR splits checked: {len(xor_splits)}")


def _r17_resource_binding(t: Tables) -> RuleResult:
    if t.resources.empty:
        return RuleResult("R17", "FAIL", "blocking",
                          "No resources declared (neither <bpmn:resource> nor lanes)")
    resource_ids = set(t.resources["id"].tolist())
    missing: list[str] = []
    for _, act in t.activities.iterrows():
        rref = act.get("resource_ref")
        lane = act.get("lane_id")
        if isinstance(rref, str) and rref in resource_ids:
            continue
        if isinstance(lane, str) and lane in resource_ids:
            continue
        missing.append(act["id"])
    if missing:
        return RuleResult("R17", "FAIL", "blocking",
                          f"Activities without resource binding: {missing}")
    return RuleResult("R17", "PASS", "blocking",
                      f"All {len(t.activities)} activities have a resource binding")


def _r21_scenario_parameters(t: Tables) -> RuleResult:
    if t.scenarios.empty:
        return RuleResult("R21", "FAIL", "blocking", "No scenarios declared")
    # Need at least one base scenario with seed/replications and either
    # duration (horizon mode) or target_cases (case-target modes).
    base = t.scenarios[t.scenarios["is_base"].fillna(False).astype(bool)]
    if base.empty:
        base = t.scenarios.head(1)
    row = base.iloc[0]
    run_mode_raw = row.get("run_mode")
    run_mode = "horizon" if run_mode_raw is None or (isinstance(run_mode_raw, float) and pd.isna(run_mode_raw)) else str(run_mode_raw)
    run_mode = run_mode.strip().lower()
    aliases = {
        "horizon": "horizon",
        "duration": "horizon",
        "ncases": "ncases",
        "n_cases": "ncases",
        "throughput_until_n": "throughput_until_n",
        "throughput": "throughput_until_n",
    }
    mode = aliases.get(run_mode)
    if mode is None:
        return RuleResult("R21", "FAIL", "blocking", f"Unknown run_mode: '{run_mode_raw}'")
    required = {"seed": row.get("seed"), "replications": row.get("replications")}
    if mode == "horizon":
        required["duration"] = row.get("duration")
    else:
        required["target_cases"] = row.get("target_cases")
    missing = [k for k, v in required.items() if v is None or (isinstance(v, float) and pd.isna(v))]
    if missing:
        return RuleResult("R21", "FAIL", "blocking",
                          f"Base scenario missing fields for mode '{mode}': {missing}")
    return RuleResult("R21", "PASS", "blocking",
                      f"Base scenario '{row['id']}' is valid for mode '{mode}'")


def _r22_xml_valid(_: Tables) -> RuleResult:
    # If we got here, lxml parse succeeded.
    return RuleResult("R22", "PASS", "blocking", "XML parsed successfully")


def _r23_referential_integrity(t: Tables) -> RuleResult:
    all_ids = _all_node_ids(t)
    problems: list[str] = []
    for _, f in t.flows.iterrows():
        if f["source_id"] not in all_ids:
            problems.append(f"flow {f['id']}: sourceRef '{f['source_id']}' missing")
        if f["target_id"] not in all_ids:
            problems.append(f"flow {f['id']}: targetRef '{f['target_id']}' missing")
    # Resource refs on activities
    resource_ids = set(t.resources["id"].tolist())
    for _, a in t.activities.iterrows():
        rref = a.get("resource_ref")
        if isinstance(rref, str) and rref and rref not in resource_ids:
            problems.append(f"activity {a['id']}: resource_ref '{rref}' missing")
    for _, d in t.documents.iterrows():
        src = d.get("source_activity")
        tgt = d.get("target_activity")
        if isinstance(src, str) and src and src not in all_ids:
            problems.append(f"document {d['id']}: source_activity '{src}' missing")
        if isinstance(tgt, str) and tgt and tgt not in all_ids:
            problems.append(f"document {d['id']}: target_activity '{tgt}' missing")
        obj_ref = d.get("object_ref")
        if isinstance(obj_ref, str) and obj_ref:
            doc_ids = set(t.documents["id"].tolist())
            if obj_ref not in doc_ids:
                problems.append(f"document {d['id']}: object_ref '{obj_ref}' missing")
    if problems:
        return RuleResult("R23", "FAIL", "blocking", "; ".join(problems[:5]))
    return RuleResult("R23", "PASS", "blocking", "All id references resolve")


def _r24_collaboration_policy(t: Tables) -> RuleResult:
    proc_count = int(getattr(t, "process_count", 0) or 0)
    participants = int(getattr(t, "participants_count", 0) or 0)
    msg_flows = int(getattr(t, "message_flows_count", 0) or 0)
    has_collab = bool(getattr(t, "has_collaboration", False))
    selected = getattr(t, "selected_process_id", None)
    if not has_collab and proc_count <= 1:
        return RuleResult("R24", "PASS", "blocking", "Single-process model (no collaboration)")
    if has_collab and proc_count <= 1 and msg_flows == 0:
        return RuleResult(
            "R24",
            "PASS",
            "blocking",
            f"Supported collaboration subset: participants={participants}, process={selected or '?'}",
        )
    return RuleResult(
        "R24",
        "FAIL",
        "blocking",
        "Unsupported collaboration/multi-process configuration for current runtime "
        f"(process_count={proc_count}, participants={participants}, message_flows={msg_flows})",
    )


def _r11_or_join_activation(t: Tables) -> RuleResult:
    joins = t.gateways[
        (t.gateways["kind"] == "inclusive") & (t.gateways["direction"] == "join")
    ]
    if joins.empty:
        return RuleResult("R11", "PASS", "blocking", "No inclusive joins detected")
    missing = joins[
        joins["or_join_activation"].fillna("").astype(str).str.strip() == ""
    ]["id"].tolist()
    if missing:
        return RuleResult("R11", "FAIL", "blocking",
                          f"Inclusive join(s) without ORJoinActivation: {missing}")
    flow_pred = t.flows.groupby("target_id")["source_id"].apply(list).to_dict()
    malformed: list[str] = []
    for _, row in joins.iterrows():
        gid = row["id"]
        spec = str(row.get("or_join_activation") or "").strip()
        preds = set(flow_pred.get(gid, []))
        parsed = _parse_or_join_spec(spec)
        if parsed is None:
            malformed.append(f"{gid}: malformed activation '{spec}'")
            continue
        mode, refs = parsed
        if refs and not (refs & preds):
            malformed.append(f"{gid}: activation refs do not match predecessors")
        if mode == "any" and not refs:
            malformed.append(f"{gid}: any() must list at least one predecessor")
    if malformed:
        return RuleResult("R11", "FAIL", "blocking", "; ".join(malformed[:5]))
    return RuleResult("R11", "PASS", "blocking",
                      f"ORJoinActivation defined for {len(joins)} inclusive join(s)")


def _r12_multi_instance_parameters(t: Tables) -> RuleResult:
    if "multi_instance" not in t.activities.columns:
        return RuleResult("R12", "PASS", "blocking", "No multi-instance declarations in activity table")
    mi = t.activities[t.activities["multi_instance"].fillna(False).astype(bool)]
    if mi.empty:
        return RuleResult("R12", "PASS", "blocking", "No multi-instance activities declared")
    bad = mi[mi["mi_cardinality"].fillna(0).astype(int) < 1]["id"].tolist()
    attached_interrupting = set(
        t.events[
            (t.events["kind"] == "boundary")
            & t.events["interrupting"].fillna(True).astype(bool)
        ]["attached_to"].dropna().astype(str).tolist()
    )
    parallel_unsafe = mi[
        (~mi["mi_sequential"].fillna(True).astype(bool))
        & (mi["id"].astype(str).isin(attached_interrupting))
    ]["id"].tolist()
    if bad:
        return RuleResult("R12", "FAIL", "blocking",
                          f"Multi-instance activities require mi_cardinality >= 1: {bad}")
    if parallel_unsafe:
        return RuleResult(
            "R12",
            "FAIL",
            "blocking",
            "Parallel MI with interrupting boundary events is outside supported subset: "
            f"{parallel_unsafe}",
        )
    return RuleResult("R12", "PASS", "blocking",
                      f"Multi-instance activities validated: {len(mi)}")


def _r13_boundary_events(t: Tables) -> RuleResult:
    boundaries = t.events[t.events["kind"] == "boundary"]
    if boundaries.empty:
        return RuleResult("R13", "PASS", "blocking", "No boundary events declared")
    activity_ids = set(t.activities["id"].dropna().tolist())
    problems: list[str] = []
    for _, row in boundaries.iterrows():
        attached = row.get("attached_to")
        trigger = row.get("trigger")
        if not isinstance(attached, str) or not attached:
            problems.append(f"{row['id']}: missing attachedToRef")
        elif attached not in activity_ids:
            problems.append(f"{row['id']}: attachedToRef '{attached}' does not reference an activity")
        if not isinstance(trigger, str) or not trigger.strip():
            problems.append(f"{row['id']}: missing event trigger definition")
    if problems:
        return RuleResult("R13", "FAIL", "blocking", "; ".join(problems[:5]))
    return RuleResult("R13", "PASS", "blocking",
                      f"Boundary events validated: {len(boundaries)}")


def _r14_bounded_loops(t: Tables) -> RuleResult:
    if "loop_max" not in t.activities.columns:
        return RuleResult("R14", "PASS", "blocking", "No explicit loop bounds in activity table")
    explicit = t.activities[t.activities["loop_max"].fillna(1).astype(int) != 1]
    if explicit.empty:
        return RuleResult("R14", "PASS", "blocking", "No explicit loop bounds declared")
    bad = explicit[explicit["loop_max"].fillna(0).astype(int) < 1]["id"].tolist()
    too_large = explicit[explicit["loop_max"].fillna(1).astype(int) > 1000]["id"].tolist()
    if bad:
        return RuleResult("R14", "FAIL", "blocking", f"Invalid loop_max values: {bad}")
    if too_large:
        return RuleResult("R14", "FAIL", "blocking", f"loop_max too large for supported subset: {too_large}")
    return RuleResult("R14", "PASS", "blocking",
                      f"Explicit loop bounds validated: {len(explicit)}")


# --- warning-only rules ----------------------------------------------------

def _r5_task_names(t: Tables) -> RuleResult:
    unnamed = t.activities[t.activities["name"].fillna("") == ""]["id"].tolist()
    if unnamed:
        return RuleResult("R5", "WARN", "warning",
                          f"Activities without name: {unnamed}")
    return RuleResult("R5", "PASS", "warning", "All activities named")


def _r7_no_subprocess(t: Tables) -> RuleResult:
    subs = t.activities[t.activities["type"].str.contains("subProcess", case=False, na=False)]
    if not subs.empty:
        return RuleResult("R7", "WARN", "warning",
                          f"subProcess nodes present (MVP treats as task): {subs['id'].tolist()}")
    return RuleResult("R7", "PASS", "warning", "No subProcess nodes")


def _r9_gateway_kind(t: Tables) -> RuleResult:
    unknown = t.gateways[~t.gateways["kind"].isin(["exclusive", "parallel", "inclusive"])]
    if not unknown.empty:
        return RuleResult("R9", "WARN", "warning",
                          f"Unknown gateway kinds: {unknown['id'].tolist()}")
    return RuleResult("R9", "PASS", "warning",
                      f"All {len(t.gateways)} gateways typed")


def _r10_no_duplicate_flows(t: Tables) -> RuleResult:
    dup = t.flows.groupby(["source_id", "target_id"]).size()
    dup = dup[dup > 1]
    if not dup.empty:
        pairs = [f"{s}->{t_}" for (s, t_) in dup.index.tolist()]
        return RuleResult("R10", "WARN", "warning",
                          f"Duplicate flow pairs: {pairs}")
    return RuleResult("R10", "PASS", "warning", "No duplicate flow pairs")


def _r18_resource_capacity(t: Tables) -> RuleResult:
    bad = t.resources[t.resources["capacity"].fillna(0).astype(int) < 1]["id"].tolist()
    if bad:
        return RuleResult("R18", "WARN", "warning",
                          f"Resources with non-positive capacity: {bad}")
    return RuleResult("R18", "PASS", "warning",
                      f"All {len(t.resources)} resources have positive capacity")


def _r25_validation_metadata(t: Tables) -> RuleResult:
    if not t.validation_metadata:
        return RuleResult("R25", "WARN", "warning",
                          "No <ssot:ValidationMetadata> block (recommended by VKR 2.4.4)")
    return RuleResult("R25", "PASS", "warning",
                      f"ValidationMetadata keys: {sorted(t.validation_metadata)}")


def _r6_activity_atomicity(t: Tables) -> RuleResult:
    # Atomicity requires domain-level judgement. We require explicit sign-off
    # metadata when teams decide to enforce it.
    status = str(t.validation_metadata.get("AtomicityReview", "")).strip().lower()
    if status in {"ok", "approved", "pass"}:
        return RuleResult("R6", "PASS", "expert-review", "AtomicityReview sign-off is present")
    return RuleResult(
        "R6",
        "WARN",
        "expert-review",
        "Atomicity requires expert review; add ValidationMetadata.AtomicityReview=approved to sign off",
    )


def _r26_external_verification(t: Tables) -> RuleResult:
    status = str(t.validation_metadata.get("FormalVerificationStatus", "")).strip().lower()
    tool = str(t.validation_metadata.get("FormalVerificationTool", "")).strip()
    if status in {"pass", "ok", "verified"}:
        msg = "External verification status is recorded as PASS"
        if tool:
            msg += f" ({tool})"
        return RuleResult("R26", "PASS", "external", msg)
    return RuleResult(
        "R26",
        "WARN",
        "external",
        "External formal verification result is not recorded (add FormalVerificationStatus/Tool metadata)",
    )


def _parse_or_join_spec(spec: str) -> tuple[str, set[str]] | None:
    text = spec.strip()
    if not text:
        return None
    low = text.lower()
    if low.startswith("any(") and text.endswith(")"):
        body = text[text.find("(") + 1:-1].strip()
        refs = {x.strip() for x in body.replace("|", ",").split(",") if x.strip()}
        return "any", refs
    if low.startswith("all(") and text.endswith(")"):
        body = text[text.find("(") + 1:-1].strip()
        refs = {x.strip() for x in body.replace("|", ",").split(",") if x.strip()}
        return "all", refs
    if "|" in text:
        refs = {x.strip() for x in text.split("|") if x.strip()}
        return ("any", refs) if refs else None
    if "," in text:
        refs = {x.strip() for x in text.split(",") if x.strip()}
        return ("all", refs) if refs else None
    if text:
        return "any", {text}
    return None


BLOCKING_RULES: list[Callable[[Tables], RuleResult]] = [
    _r1_start_end,
    _r2_reachable_from_start,
    _r3_reaches_end,
    _r4_unique_ids,
    _r8_explicit_routing_and_conditions,
    _r19_timer_waits_are_parameterised,
    _r20_start_arrivals,
    _r15_time_parameters,
    _r16_xor_probabilities,
    _r17_resource_binding,
    _r21_scenario_parameters,
    _r22_xml_valid,
    _r23_referential_integrity,
    _r24_collaboration_policy,
    _r11_or_join_activation,
    _r12_multi_instance_parameters,
    _r13_boundary_events,
    _r14_bounded_loops,
]

WARNING_RULES: list[Callable[[Tables], RuleResult]] = [
    _r5_task_names,
    _r7_no_subprocess,
    _r9_gateway_kind,
    _r10_no_duplicate_flows,
    _r18_resource_capacity,
    _r25_validation_metadata,
    _r6_activity_atomicity,
    _r26_external_verification,
]


def validate(tables: Tables) -> ValidationReport:
    """Run the validator on a Tables container."""
    report = ValidationReport()
    for rule in BLOCKING_RULES:
        report.add(rule(tables))
    for rule in WARNING_RULES:
        report.add(rule(tables))
    return report
