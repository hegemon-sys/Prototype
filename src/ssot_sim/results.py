"""Results: build event log + summary from the trace (VKR 2.5.3, Stage 6)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import pandas as pd

from .instantiator import TraceRecord


EVENT_LOG_COLUMNS = [
    "case_id", "activity_id", "activity_name", "activity_type",
    "start_time", "end_time", "resource_id", "resource_capacity",
    "is_manual", "document_ids", "scenario_id", "replication",
    "token_id", "loop_iteration", "mi_index", "boundary_event_id",
]


def build_event_log(trace: list[TraceRecord]) -> pd.DataFrame:
    rows = [{
        "case_id": t.case_id,
        "activity_id": t.node_id,
        "activity_name": t.node_name,
        "activity_type": t.node_type,
        "start_time": t.start_time,
        "end_time": t.end_time,
        "resource_id": t.resource_id,
        "resource_capacity": t.resource_capacity,
        "is_manual": t.is_manual,
        "document_ids": t.document_ids,
        "scenario_id": t.scenario_id,
        "replication": t.replication,
        "token_id": t.token_id,
        "loop_iteration": t.loop_iteration,
        "mi_index": t.mi_index,
        "boundary_event_id": t.boundary_event_id,
    } for t in trace]
    df = pd.DataFrame(rows, columns=EVENT_LOG_COLUMNS)
    # Canonical sort order: deterministic for diffing.
    if not df.empty:
        df = df.sort_values(
            by=["replication", "case_id", "start_time", "activity_id"],
            kind="mergesort",
        ).reset_index(drop=True)
    return df


def build_summary(event_log: pd.DataFrame) -> dict[str, Any]:
    if event_log.empty:
        return {
            "cases": 0,
            "cycle_time": {},
            "waiting_time": {},
            "resource_utilization": {},
            "throughput": {},
            "manual_actions": [],
            "documents": [],
            "bottlenecks": [],
        }

    work = event_log.copy()
    # Cycle time per case: last end - first start.
    grouped = work.groupby(["replication", "case_id"])
    cycle = (grouped["end_time"].max() - grouped["start_time"].min()).dropna()

    # Waiting time uses a non-overlap cursor, so parallel branches do not
    # create artificial negative waiting samples.
    waiting_samples: list[float] = []
    waiting_by_activity: dict[str, list[float]] = defaultdict(list)
    for _, group in grouped:
        g = group.sort_values("start_time")
        prev_end = None
        for _, r in g.iterrows():
            if prev_end is not None:
                gap = r["start_time"] - prev_end
                if gap > 0:
                    waiting_samples.append(gap)
                    waiting_by_activity[str(r["activity_id"])].append(float(gap))
            prev_end = max(float(prev_end or 0.0), float(r["end_time"]))

    wait_series = pd.Series(waiting_samples, dtype=float)

    # Resource utilization: busy time / (capacity * duration).
    durations = (work["end_time"] - work["start_time"]).clip(lower=0)
    busy_by_resource: dict[str, float] = defaultdict(float)
    capacity_by_resource: dict[str, int] = {}
    for rid, cap in zip(work["resource_id"].fillna(""), work["resource_capacity"].fillna(1)):
        if rid:
            capacity_by_resource[rid] = max(int(cap), capacity_by_resource.get(rid, 1))
    for rid, dur in zip(work["resource_id"].fillna(""), durations):
        if rid:
            busy_by_resource[rid] += float(dur)
    n_reps = work["replication"].nunique() or 1
    horizon_by_rep = work.groupby("replication")["end_time"].max().to_dict()
    total_horizon = sum(float(v) for v in horizon_by_rep.values()) or float(work["end_time"].max())
    utilization = {
        rid: busy / (total_horizon * max(capacity_by_resource.get(rid, 1), 1))
        if total_horizon > 0 else 0.0
        for rid, busy in busy_by_resource.items()
    }

    completed_cases = int(
        work[work["activity_type"] == "endEvent"][["replication", "case_id"]].drop_duplicates().shape[0]
    )
    throughput_rate = completed_cases / total_horizon if total_horizon > 0 else 0.0

    activity_work = work[~work["activity_type"].isin(["startEvent", "endEvent"])].copy()
    activity_work["duration"] = (activity_work["end_time"] - activity_work["start_time"]).clip(lower=0)
    bottlenecks: list[dict[str, Any]] = []
    if not activity_work.empty:
        agg = (
            activity_work.groupby(["activity_id", "activity_name"])["duration"]
            .agg(count="count", mean_duration="mean", p95_duration=lambda s: s.quantile(0.95))
            .reset_index()
        )
        max_wait = max([max(vals) for vals in waiting_by_activity.values() if vals] or [1.0])
        max_util = max(utilization.values() or [1.0])
        for _, row in agg.iterrows():
            aid = str(row["activity_id"])
            waits = waiting_by_activity.get(aid, [])
            mean_wait = float(pd.Series(waits, dtype=float).mean()) if waits else 0.0
            util = _activity_utilization_proxy(activity_work, aid, utilization)
            wait_score = mean_wait / max_wait if max_wait > 0 else 0.0
            util_score = util / max_util if max_util > 0 else 0.0
            bottlenecks.append({
                "activity_id": aid,
                "activity_name": row["activity_name"],
                "mean_duration": float(row["mean_duration"]),
                "p95_duration": float(row["p95_duration"]),
                "mean_wait": mean_wait,
                "utilization_proxy": util,
                "bottleneck_score": round(0.6 * wait_score + 0.4 * util_score, 4),
            })
        bottlenecks.sort(key=lambda x: x["bottleneck_score"], reverse=True)

    manual_actions = sorted(
        work.loc[work["is_manual"].fillna(False).astype(bool), "activity_id"].dropna().astype(str).unique().tolist()
    )
    documents = sorted(
        {doc.strip() for raw in work["document_ids"].dropna().astype(str) for doc in raw.split(",") if doc.strip()}
    )

    max_parallel = _max_parallel_tokens(work)
    return {
        "cases": completed_cases if completed_cases > 0 else int(len(cycle)),
        "replications": int(n_reps),
        "cycle_time": {
            "mean": float(cycle.mean()) if len(cycle) else 0.0,
            "median": float(cycle.median()) if len(cycle) else 0.0,
            "p95": float(cycle.quantile(0.95)) if len(cycle) else 0.0,
            "min": float(cycle.min()) if len(cycle) else 0.0,
            "max": float(cycle.max()) if len(cycle) else 0.0,
        },
        "waiting_time": {
            "mean": float(wait_series.mean()) if len(wait_series) else 0.0,
            "p95": float(wait_series.quantile(0.95)) if len(wait_series) else 0.0,
        },
        "resource_utilization": utilization,
        "throughput": {
            "completed_cases": completed_cases,
            "total_observed_time": float(total_horizon),
            "cases_per_time_unit": float(throughput_rate),
        },
        "manual_actions": manual_actions,
        "documents": documents,
        "bottlenecks": bottlenecks,
        "parallelism": {"max_concurrent_tokens": int(max_parallel)},
    }


def _activity_utilization_proxy(
    activity_log: pd.DataFrame,
    activity_id: str,
    utilization: dict[str, float],
) -> float:
    rows = activity_log[activity_log["activity_id"] == activity_id]
    if rows.empty:
        return 0.0
    rid = rows["resource_id"].dropna().astype(str)
    if rid.empty:
        return 0.0
    return max([float(utilization.get(x, 0.0)) for x in rid.tolist()] or [0.0])


def _max_parallel_tokens(event_log: pd.DataFrame) -> int:
    if event_log.empty:
        return 0
    if "token_id" not in event_log.columns:
        return 1
    max_parallel = 0
    grouped = event_log.groupby(["replication", "case_id"])
    for _, group in grouped:
        starts = group[["start_time"]].copy()
        starts["delta"] = 1
        ends = group[["end_time"]].copy()
        ends.columns = ["start_time"]
        ends["delta"] = -1
        timeline = pd.concat([starts, ends], ignore_index=True).sort_values(
            ["start_time", "delta"], ascending=[True, False], kind="mergesort"
        )
        running = 0
        for _, row in timeline.iterrows():
            running += int(row["delta"])
            max_parallel = max(max_parallel, running)
    return max_parallel
