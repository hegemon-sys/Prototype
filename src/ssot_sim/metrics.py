"""Quality metrics for comparing a simulated event log against a reference
log (VKR Chapter 3, Phase 2).

Implemented:
  * CFLS  — Control-Flow Log Similarity (variant-frequency intersection).
  * CTD   — Cycle Time Distance (normalised Wasserstein-1).
  * WTD   — Waiting Time Distance (normalised Wasserstein-1).
  * Resource utilization Delta — mean absolute deviation across resources.

`posc` in this module is an approximation metric based on precedence-pair
distribution overlap. It is intentionally named as a POSC proxy and should
not be treated as a strict implementation of Leemans et al. (2025).

Event-log columns required: case_id, activity_id, start_time, end_time,
resource_id. The replication column is optional but used to compute the
denominator of utilization (one horizon per replication).
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import wasserstein_distance


CFLS_THRESHOLD = 0.8
CTD_THRESHOLD = 0.2
WTD_THRESHOLD = 0.2
UTILIZATION_DELTA_THRESHOLD = 0.15
POSC_THRESHOLD = 0.7

_EPS = 1e-9
# Activity types excluded from variant signatures: start/end events are
# structural and not part of the control-flow trace a process miner sees.
_NON_VARIANT_TYPES = {"startEvent", "endEvent"}


# --- helpers ---------------------------------------------------------------

def _filter_activities(log: pd.DataFrame) -> pd.DataFrame:
    if "activity_type" in log.columns:
        return log[~log["activity_type"].isin(_NON_VARIANT_TYPES)]
    return log


def _variants(log: pd.DataFrame) -> Counter[tuple[str, ...]]:
    """Return Counter of variant tuples keyed by case_id."""
    work = _filter_activities(log).sort_values(["case_id", "start_time"], kind="mergesort")
    variants: Counter[tuple[str, ...]] = Counter()
    group_keys = ["replication", "case_id"] if "replication" in work.columns else ["case_id"]
    for _, group in work.groupby(group_keys, sort=False):
        seq = tuple(group["activity_id"].astype(str).tolist())
        if seq:
            variants[seq] += 1
    return variants


def _cycle_times(log: pd.DataFrame) -> np.ndarray:
    if log.empty:
        return np.array([], dtype=float)
    group_keys = ["replication", "case_id"] if "replication" in log.columns else ["case_id"]
    grouped = log.groupby(group_keys)
    cycles = grouped["end_time"].max() - grouped["start_time"].min()
    return cycles.dropna().to_numpy(dtype=float)


def _waiting_samples(log: pd.DataFrame) -> np.ndarray:
    """Waiting time per (case, non-first activity) = start − prev_end.

    Waiting time is computed on a non-overlap cursor to stay stable for
    parallel traces.
    """
    if log.empty:
        return np.array([], dtype=float)
    samples: list[float] = []
    work = _filter_activities(log).sort_values(["case_id", "start_time"], kind="mergesort")
    group_keys = ["replication", "case_id"] if "replication" in work.columns else ["case_id"]
    for _, group in work.groupby(group_keys, sort=False):
        prev_end = None
        for _, row in group.iterrows():
            if prev_end is not None:
                gap = row["start_time"] - prev_end
                if gap > 0:
                    samples.append(float(gap))
            prev_end = max(float(prev_end or 0.0), float(row["end_time"]))
    return np.asarray(samples, dtype=float)


def _utilization_per_resource(log: pd.DataFrame) -> dict[str, float]:
    """busy_time(r) / (horizon · replications), same MVP semantics as
    results.build_summary. Capacity is not factored in (we do not know
    it from the log alone)."""
    if log.empty:
        return {}
    busy = (log["end_time"] - log["start_time"]).clip(lower=0)
    has_resource = log["resource_id"].fillna("") != ""
    busy_by: dict[str, float] = {}
    for rid, dur in zip(log.loc[has_resource, "resource_id"], busy[has_resource]):
        busy_by[rid] = busy_by.get(rid, 0.0) + float(dur)
    horizon = float(log["end_time"].max())
    n_reps = int(log["replication"].nunique()) if "replication" in log.columns else 1
    n_reps = max(n_reps, 1)
    denom = horizon * n_reps if horizon > 0 else 1.0
    return {rid: busy_t / denom for rid, busy_t in busy_by.items()}


# --- metrics ---------------------------------------------------------------

def cfls(sim_log: pd.DataFrame, ref_log: pd.DataFrame) -> float:
    """Control-Flow Log Similarity = histogram intersection of variant
    frequency distributions. Equals 1.0 iff the two logs realise the same
    variants in the same proportions; 0.0 if they share none.
    """
    sim_v = _variants(sim_log)
    ref_v = _variants(ref_log)
    n_sim = sum(sim_v.values())
    n_ref = sum(ref_v.values())
    if n_sim == 0 or n_ref == 0:
        return 0.0 if (n_sim or n_ref) else 1.0
    keys = set(sim_v) | set(ref_v)
    return float(sum(min(sim_v[k] / n_sim, ref_v[k] / n_ref) for k in keys))


def _normalised_w1(sim: np.ndarray, ref: np.ndarray) -> float:
    if len(sim) == 0 and len(ref) == 0:
        return 0.0
    if len(sim) == 0 or len(ref) == 0:
        # One side has nothing to compare — treat as maximum disagreement.
        return float("inf")
    raw = float(wasserstein_distance(sim, ref))
    denom = max(float(np.mean(ref)), _EPS)
    return raw / denom


def ctd(sim_log: pd.DataFrame, ref_log: pd.DataFrame) -> float:
    """Cycle Time Distance: normalised Wasserstein-1 between per-case
    cycle time distributions, scaled by the reference mean cycle time so
    the threshold (≤0.20) is dimensionless ('20% of reference mean')."""
    return _normalised_w1(_cycle_times(sim_log), _cycle_times(ref_log))


def wtd(sim_log: pd.DataFrame, ref_log: pd.DataFrame) -> float:
    """Waiting Time Distance: normalised Wasserstein-1 between waiting
    samples (start − prev_end per case)."""
    return _normalised_w1(_waiting_samples(sim_log), _waiting_samples(ref_log))


def resource_utilization_delta(sim_log: pd.DataFrame, ref_log: pd.DataFrame) -> float:
    """Mean absolute deviation in per-resource utilization across the
    union of resources observed in the two logs. Missing resources count
    as 0.0 utilization on the missing side."""
    sim_u = _utilization_per_resource(sim_log)
    ref_u = _utilization_per_resource(ref_log)
    keys = set(sim_u) | set(ref_u)
    if not keys:
        return 0.0
    return float(np.mean([abs(sim_u.get(k, 0.0) - ref_u.get(k, 0.0)) for k in keys]))


def posc(sim_log: pd.DataFrame, ref_log: pd.DataFrame) -> float:
    """POSC approximation for Phase 3 MVP.

    We approximate partially-ordered conformance via precedence-pair
    distribution similarity across traces:
      1) For each case, build precedence edges A->B when end(A)<=start(B).
      2) Weight edges by case frequency.
      3) Return histogram intersection of normalised edge distributions.
    """
    sim_pairs = _precedence_distribution(sim_log)
    ref_pairs = _precedence_distribution(ref_log)
    n_sim = sum(sim_pairs.values())
    n_ref = sum(ref_pairs.values())
    if n_sim == 0 or n_ref == 0:
        return 0.0 if (n_sim or n_ref) else 1.0
    keys = set(sim_pairs) | set(ref_pairs)
    return float(sum(min(sim_pairs[k] / n_sim, ref_pairs[k] / n_ref) for k in keys))


# --- evaluation ------------------------------------------------------------

def evaluate_against_thresholds(
    sim_log: pd.DataFrame,
    ref_log: pd.DataFrame,
) -> dict[str, Any]:
    """Compute all metrics and check them against configured thresholds."""
    cfls_v = cfls(sim_log, ref_log)
    ctd_v = ctd(sim_log, ref_log)
    wtd_v = wtd(sim_log, ref_log)
    util_v = resource_utilization_delta(sim_log, ref_log)
    posc_v = posc(sim_log, ref_log)

    checks = {
        "CFLS": {
            "value": cfls_v,
            "threshold": CFLS_THRESHOLD,
            "direction": ">=",
            "passed": cfls_v >= CFLS_THRESHOLD,
        },
        "CTD": {
            "value": ctd_v,
            "threshold": CTD_THRESHOLD,
            "direction": "<=",
            "passed": ctd_v <= CTD_THRESHOLD,
        },
        "WTD": {
            "value": wtd_v,
            "threshold": WTD_THRESHOLD,
            "direction": "<=",
            "passed": wtd_v <= WTD_THRESHOLD,
        },
        "UtilizationDelta": {
            "value": util_v,
            "threshold": UTILIZATION_DELTA_THRESHOLD,
            "direction": "<=",
            "passed": util_v <= UTILIZATION_DELTA_THRESHOLD,
        },
        "POSC": {
            "value": posc_v,
            "threshold": POSC_THRESHOLD,
            "direction": ">=",
            "passed": posc_v >= POSC_THRESHOLD,
        },
    }
    checks["overall_passed"] = all(c["passed"] for k, c in checks.items() if isinstance(c, dict))
    return checks


def _precedence_distribution(log: pd.DataFrame) -> Counter[tuple[str, str]]:
    work = _filter_activities(log)
    if work.empty:
        return Counter()
    dist: Counter[tuple[str, str]] = Counter()
    group_keys = ["replication", "case_id"] if "replication" in work.columns else ["case_id"]
    for _, group in work.groupby(group_keys, sort=False):
        rows = group.sort_values(["start_time", "end_time", "activity_id"], kind="mergesort")
        acts = list(rows[["activity_id", "start_time", "end_time"]].itertuples(index=False, name=None))
        seen: set[tuple[str, str]] = set()
        for i, (a_id, _a_start, a_end) in enumerate(acts):
            for j, (b_id, b_start, _b_end) in enumerate(acts):
                if i == j:
                    continue
                if float(a_end) <= float(b_start):
                    pair = (str(a_id), str(b_id))
                    if pair not in seen:
                        seen.add(pair)
                        dist[pair] += 1
    return dist
