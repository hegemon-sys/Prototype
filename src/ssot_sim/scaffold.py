"""Excel scaffolding for missing BPSim parameters.

Workflow:
    parse_bpmn(path) -> Tables
    write_template(tables, xlsx_path)        # produces a multi-sheet workbook
    # user fills in the blanks in Excel
    # then `inject.apply_params(bpmn, xlsx, out_bpmn)` re-emits the BPMN

Sheets:
    Activities     — id, name, lane, distribution, value/mean, stddev, min, mode, max
    XOR_Branches   — flow_id, gateway_id, source, target, probability, is_default, condition
    ArrivalSources — event_id, name, distribution, mean
    Resources      — id, name, capacity, policy
    Scenarios      — id, name, duration, seed, replications, warmup, is_base

Predefined values are pre-filled; missing parameters appear as blank cells
the user can edit. The first row of every sheet is a frozen header; the
second row is a comment with allowed values for the *distribution* column.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from .model.tables import Tables


SHEET_ACTIVITIES = "Activities"
SHEET_XOR = "XOR_Branches"
SHEET_ARRIVALS = "ArrivalSources"
SHEET_RESOURCES = "Resources"
SHEET_SCENARIOS = "Scenarios"

ALLOWED_DISTRIBUTIONS = (
    "deterministic", "normal", "uniform", "triangular",
    "exponential", "lognormal", "poisson",
)

ACTIVITY_COLS = [
    "id", "name", "lane_id", "distribution",
    "value", "mean", "stddev", "min", "mode", "max",
]
XOR_COLS = [
    "flow_id", "gateway_id", "source", "target",
    "probability", "is_default", "condition",
]
ARRIVAL_COLS = ["event_id", "name", "distribution", "mean"]
RESOURCE_COLS = ["id", "name", "capacity", "policy"]
SCENARIO_COLS = [
    "id", "name", "duration", "seed", "replications",
    "warmup", "is_base", "run_mode", "target_cases",
]


def _decode_params(raw: Any) -> dict[str, float]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if isinstance(raw, float) and pd.isna(raw):
        return {}
    return {}


def build_activities_sheet(tables: Tables) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for _, a in tables.activities.iterrows():
        params = _decode_params(a.get("time_params"))
        rows.append({
            "id": a["id"],
            "name": a.get("name") or "",
            "lane_id": a.get("lane_id") or "",
            "distribution": a.get("time_distribution") or "",
            "value": params.get("value", ""),
            "mean": params.get("mean", ""),
            "stddev": params.get("stddev", ""),
            "min": params.get("min", ""),
            "mode": params.get("mode", ""),
            "max": params.get("max", ""),
        })
    return pd.DataFrame(rows, columns=ACTIVITY_COLS)


def build_xor_sheet(tables: Tables) -> pd.DataFrame:
    """Only flows leaving an exclusive (XOR) split gateway need probabilities."""
    if tables.gateways.empty or tables.flows.empty:
        return pd.DataFrame(columns=XOR_COLS)
    xor_split_ids = set(
        tables.gateways[
            (tables.gateways["kind"] == "exclusive")
            & (tables.gateways["direction"] == "split")
        ]["id"].tolist()
    )
    rows: list[dict[str, Any]] = []
    for _, f in tables.flows.iterrows():
        if f["source_id"] in xor_split_ids:
            rows.append({
                "flow_id": f["id"],
                "gateway_id": f["source_id"],
                "source": f["source_id"],
                "target": f["target_id"],
                "probability": f.get("probability") if f.get("probability") is not None else "",
                "is_default": bool(f.get("is_default")),
                "condition": f.get("condition") or "",
            })
    return pd.DataFrame(rows, columns=XOR_COLS)


def build_arrivals_sheet(tables: Tables) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for _, e in tables.events.iterrows():
        if e["kind"] != "start":
            continue
        params = _decode_params(e.get("arrival_params"))
        rows.append({
            "event_id": e["id"],
            "name": e.get("name") or "",
            "distribution": e.get("arrival_distribution") or "",
            "mean": params.get("mean", ""),
        })
    return pd.DataFrame(rows, columns=ARRIVAL_COLS)


def build_resources_sheet(tables: Tables) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for _, r in tables.resources.iterrows():
        rows.append({
            "id": r["id"],
            "name": r.get("name") or "",
            "capacity": int(r.get("capacity") or 1),
            "policy": r.get("policy") or "fifo",
        })
    return pd.DataFrame(rows, columns=RESOURCE_COLS)


def build_scenarios_sheet(tables: Tables) -> pd.DataFrame:
    if tables.scenarios.empty:
        n_acts = max(len(tables.activities), 1)
        est_duration = n_acts * 3600 * 10
        return pd.DataFrame([{
            "id": "Scenario_Base",
            "name": "Base scenario",
            "duration": est_duration,
            "seed": 42,
            "replications": 10,
            "warmup": 0,
            "is_base": True,
            "run_mode": "horizon",
            "target_cases": "",
        }], columns=SCENARIO_COLS)
    rows: list[dict[str, Any]] = []
    for _, s in tables.scenarios.iterrows():
        rows.append({
            "id": s["id"],
            "name": s.get("name") or s["id"],
            "duration": s.get("duration"),
            "seed": s.get("seed"),
            "replications": s.get("replications"),
            "warmup": s.get("warmup") or 0,
            "is_base": bool(s.get("is_base", True)),
            "run_mode": s.get("run_mode") or "horizon",
            "target_cases": s.get("target_cases") if s.get("target_cases") is not None else "",
        })
    return pd.DataFrame(rows, columns=SCENARIO_COLS)


def write_template(tables: Tables, xlsx_path: str | Path) -> Path:
    """Build a multi-sheet xlsx workbook for editing parameters."""
    xlsx_path = Path(xlsx_path)
    xlsx_path.parent.mkdir(parents=True, exist_ok=True)

    sheets = {
        SHEET_ACTIVITIES: build_activities_sheet(tables),
        SHEET_XOR: build_xor_sheet(tables),
        SHEET_ARRIVALS: build_arrivals_sheet(tables),
        SHEET_RESOURCES: build_resources_sheet(tables),
        SHEET_SCENARIOS: build_scenarios_sheet(tables),
    }

    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        for name, df in sheets.items():
            df.to_excel(writer, sheet_name=name, index=False)
        _decorate(writer, tables)

    return xlsx_path


def _decorate(writer: pd.ExcelWriter, tables: Tables) -> None:
    """Add notes to header cells where the user might need a hint."""
    from openpyxl.comments import Comment

    book = writer.book

    if SHEET_ACTIVITIES in book.sheetnames:
        ws = book[SHEET_ACTIVITIES]
        ws["D1"].comment = Comment(
            "Allowed: " + ", ".join(ALLOWED_DISTRIBUTIONS) + ".\n"
            "Use 'value' for deterministic; 'mean'+'stddev' for normal/lognormal;\n"
            "'min'+'max' for uniform; 'min'+'mode'+'max' for triangular;\n"
            "'mean' for exponential/poisson.",
            "ssot_sim",
        )
        ws.freeze_panes = "A2"

    if SHEET_XOR in book.sheetnames:
        ws = book[SHEET_XOR]
        ws["E1"].comment = Comment(
            "For each XOR-split gateway the outgoing probabilities must\n"
            "sum to 1.0 (or sum to <=1.0 if one branch is marked is_default=true).",
            "ssot_sim",
        )
        ws.freeze_panes = "A2"

    if SHEET_ARRIVALS in book.sheetnames:
        ws = book[SHEET_ARRIVALS]
        ws["C1"].comment = Comment(
            "Same allowed distribution names as on the Activities sheet.\n"
            "Leave blank for a single-shot start (one case at t=0).",
            "ssot_sim",
        )
        ws.freeze_panes = "A2"

    if SHEET_RESOURCES in book.sheetnames:
        ws = book[SHEET_RESOURCES]
        ws["D1"].comment = Comment("Allowed: fifo, priority. (lifo is Phase 3.)", "ssot_sim")
        ws.freeze_panes = "A2"

    if SHEET_SCENARIOS in book.sheetnames:
        ws = book[SHEET_SCENARIOS]
        n_acts = max(len(tables.activities), 1)
        est = n_acts * 3600 * 10
        ws["C1"].comment = Comment(
            f"Total simulated time, seconds.\n"
            f"Estimated for this model: {est:,}s "
            f"({n_acts} activities × 3600s × 10).\n"
            "Increase if 'Cases completed: 0' after first run.",
            "ssot_sim",
        )
        ws["G1"].comment = Comment("Mark one row as TRUE (the base scenario).", "ssot_sim")
        ws["H1"].comment = Comment(
            "Run mode: horizon | ncases | throughput_until_n",
            "ssot_sim",
        )
        ws["I1"].comment = Comment(
            "Required for ncases/throughput_until_n: number of cases.",
            "ssot_sim",
        )
        ws.freeze_panes = "A2"


def find_missing(tables: Tables) -> dict[str, list[str]]:
    """Diagnostic: list element ids that need user input on each sheet."""
    missing: dict[str, list[str]] = {}

    no_time = tables.activities[tables.activities["time_distribution"].isna()]["id"].tolist()
    if no_time:
        missing[SHEET_ACTIVITIES] = no_time

    if not tables.gateways.empty:
        xor_splits = tables.gateways[
            (tables.gateways["kind"] == "exclusive")
            & (tables.gateways["direction"] == "split")
        ]["id"].tolist()
        bad: list[str] = []
        for gw_id in xor_splits:
            out = tables.flows[tables.flows["source_id"] == gw_id]
            if out["probability"].isna().all() and not out["is_default"].any():
                bad.append(gw_id)
        if bad:
            missing[SHEET_XOR] = bad

    no_arrival = tables.events[
        (tables.events["kind"] == "start") & (tables.events["arrival_distribution"].isna())
    ]["id"].tolist()
    if no_arrival:
        missing[SHEET_ARRIVALS] = no_arrival

    if tables.scenarios.empty:
        missing[SHEET_SCENARIOS] = ["(no scenarios declared)"]

    return missing
