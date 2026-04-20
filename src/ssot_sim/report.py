"""Generate an Excel results report from a simulated event log (VKR 2.6).

Workbook sheets (Russian headers):
  Сводка          — key-value summary statistics
  Журнал событий  — full event log with translated column names
  Активности      — per-activity aggregates
  Ресурсы         — resource utilisation table
  Узкие места     — bottleneck ranking + heat colors
  Артефакты       — manual actions and document ids
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


_HEADER_FONT = Font(bold=True)
_HEADER_FILL = PatternFill("solid", fgColor="D9E1F2")


def write_report(
    event_log: pd.DataFrame,
    summary: dict[str, Any] | None,
    out_path: Path | str,
) -> Path:
    """Write an Excel report with summary, log and analytics sheets.

    If *summary* is None it is recalculated from *event_log* so the command
    can be driven by event_log.csv alone.
    """
    from .results import build_summary

    out_path = Path(out_path)
    if summary is None:
        summary = build_summary(event_log)

    wb = Workbook()
    wb.remove(wb.active)  # remove default empty sheet

    _sheet_summary(wb, summary)
    _sheet_event_log(wb, event_log)
    _sheet_activities(wb, event_log)
    _sheet_resources(wb, summary)
    _sheet_bottlenecks(wb, summary)
    _sheet_artifacts(wb, summary)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_path))
    return out_path


# ---------------------------------------------------------------------------
# Sheet builders
# ---------------------------------------------------------------------------

def _sheet_summary(wb: Workbook, summary: dict[str, Any]) -> None:
    ws = wb.create_sheet("Сводка")
    ws.freeze_panes = "B2"

    rows: list[tuple[str, Any]] = [
        ("Кейсов завершено", summary.get("cases", 0)),
        ("Повторений", summary.get("replications", "")),
    ]

    ct = summary.get("cycle_time", {})
    if ct:
        rows += [
            ("Среднее время цикла (с)", _fmt(ct.get("mean"))),
            ("Медианное время цикла (с)", _fmt(ct.get("median"))),
            ("p95 времени цикла (с)", _fmt(ct.get("p95"))),
            ("Мин. время цикла (с)", _fmt(ct.get("min"))),
            ("Макс. время цикла (с)", _fmt(ct.get("max"))),
        ]

    wt = summary.get("waiting_time", {})
    if wt:
        rows += [
            ("Среднее время ожидания (с)", _fmt(wt.get("mean"))),
            ("p95 времени ожидания (с)", _fmt(wt.get("p95"))),
        ]

    tp = summary.get("throughput", {})
    if tp:
        rows += [
            ("Завершено кейсов", tp.get("completed_cases", 0)),
            ("Суммарное наблюдаемое время (с)", _fmt(tp.get("total_observed_time"))),
            ("Пропускная способность (кейсов/с)", _fmt(tp.get("cases_per_time_unit"))),
        ]

    rows += [
        ("Кол-во ручных действий", len(summary.get("manual_actions", []))),
        ("Кол-во документов", len(summary.get("documents", []))),
    ]
    parallel = summary.get("parallelism", {})
    if parallel:
        rows.append(("Макс. параллельных токенов", parallel.get("max_concurrent_tokens", 0)))

    for rid, u in summary.get("resource_utilization", {}).items():
        rows.append((f"Загрузка ресурса: {rid}", f"{u * 100:.1f}%"))

    # Header row
    _write_header(ws, 1, ["Показатель", "Значение"])
    for i, (label, value) in enumerate(rows, start=2):
        ws.cell(i, 1, label)
        ws.cell(i, 2, value)

    _autowidth(ws, [30, 20])


def _sheet_event_log(wb: Workbook, event_log: pd.DataFrame) -> None:
    ws = wb.create_sheet("Журнал событий")
    ws.freeze_panes = "A2"

    ru_headers = {
        "case_id": "Кейс",
        "activity_id": "Активность_ИД",
        "activity_name": "Название",
        "activity_type": "Тип",
        "start_time": "Начало_с",
        "end_time": "Конец_с",
        "resource_id": "Ресурс",
        "token_id": "Токен",
        "loop_iteration": "Итерация_цикла",
        "mi_index": "MI_Индекс",
        "boundary_event_id": "Boundary_ИД",
        "scenario_id": "Сценарий",
        "replication": "Повторение",
    }

    cols = [c for c in event_log.columns if c in ru_headers]
    headers = [ru_headers[c] for c in cols]

    # Add computed duration column
    if "start_time" in cols and "end_time" in cols:
        headers.insert(headers.index("Конец_с") + 1, "Длительность_с")

    _write_header(ws, 1, headers)

    for row_i, (_, row) in enumerate(event_log[cols].iterrows(), start=2):
        values = list(row)
        if "start_time" in cols and "end_time" in cols:
            si = cols.index("start_time")
            ei = cols.index("end_time")
            dur = round(float(values[ei]) - float(values[si]), 2)
            values.insert(ei + 1, dur)
        for col_i, v in enumerate(values, start=1):
            ws.cell(row_i, col_i, _coerce(v))

    _autowidth(ws, None)


def _sheet_activities(wb: Workbook, event_log: pd.DataFrame) -> None:
    ws = wb.create_sheet("Активности")
    ws.freeze_panes = "A2"

    headers = ["Активность_ИД", "Название", "Кол-во", "Среднее_с",
               "Медиана_с", "p95_с", "Мин_с", "Макс_с"]
    _write_header(ws, 1, headers)

    if event_log.empty:
        return

    event_log = event_log.copy()
    event_log["duration"] = (event_log["end_time"] - event_log["start_time"]).clip(lower=0)

    agg = (
        event_log.groupby(["activity_id", "activity_name"])["duration"]
        .agg(
            count="count",
            mean="mean",
            median="median",
            p95=lambda s: s.quantile(0.95),
            min="min",
            max="max",
        )
        .reset_index()
        .sort_values("activity_id")
    )

    for row_i, (_, r) in enumerate(agg.iterrows(), start=2):
        ws.cell(row_i, 1, r["activity_id"])
        ws.cell(row_i, 2, r["activity_name"])
        ws.cell(row_i, 3, int(r["count"]))
        ws.cell(row_i, 4, round(r["mean"], 1))
        ws.cell(row_i, 5, round(r["median"], 1))
        ws.cell(row_i, 6, round(r["p95"], 1))
        ws.cell(row_i, 7, round(r["min"], 1))
        ws.cell(row_i, 8, round(r["max"], 1))

    _autowidth(ws, None)


def _sheet_resources(wb: Workbook, summary: dict[str, Any]) -> None:
    ws = wb.create_sheet("Ресурсы")
    ws.freeze_panes = "A2"

    _write_header(ws, 1, ["Ресурс", "Загрузка_%"])

    util = summary.get("resource_utilization", {})
    for row_i, (rid, u) in enumerate(util.items(), start=2):
        ws.cell(row_i, 1, rid)
        ws.cell(row_i, 2, round(u * 100, 1))

    _autowidth(ws, [30, 15])


def _sheet_bottlenecks(wb: Workbook, summary: dict[str, Any]) -> None:
    ws = wb.create_sheet("Узкие места")
    ws.freeze_panes = "A2"
    headers = [
        "Активность_ИД", "Название", "BottleneckScore",
        "MeanWait_s", "MeanDuration_s", "P95Duration_s", "UtilProxy",
    ]
    _write_header(ws, 1, headers)
    rows = summary.get("bottlenecks", [])
    for row_i, row in enumerate(rows, start=2):
        ws.cell(row_i, 1, row.get("activity_id"))
        ws.cell(row_i, 2, row.get("activity_name"))
        ws.cell(row_i, 3, float(row.get("bottleneck_score", 0)))
        ws.cell(row_i, 4, round(float(row.get("mean_wait", 0)), 2))
        ws.cell(row_i, 5, round(float(row.get("mean_duration", 0)), 2))
        ws.cell(row_i, 6, round(float(row.get("p95_duration", 0)), 2))
        ws.cell(row_i, 7, round(float(row.get("utilization_proxy", 0)), 4))
        score = float(row.get("bottleneck_score", 0))
        fill = "D7F5D7"
        if score >= 0.66:
            fill = "FFB3B3"
        elif score >= 0.33:
            fill = "FFE0A3"
        ws.cell(row_i, 3).fill = PatternFill("solid", fgColor=fill)
    _autowidth(ws, None)


def _sheet_artifacts(wb: Workbook, summary: dict[str, Any]) -> None:
    ws = wb.create_sheet("Артефакты")
    ws.freeze_panes = "A2"
    _write_header(ws, 1, ["Тип", "Значение"])
    row_i = 2
    for aid in summary.get("manual_actions", []):
        ws.cell(row_i, 1, "manual_action")
        ws.cell(row_i, 2, aid)
        row_i += 1
    for did in summary.get("documents", []):
        ws.cell(row_i, 1, "document")
        ws.cell(row_i, 2, did)
        row_i += 1
    _autowidth(ws, [20, 40])


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _write_header(ws, row: int, headers: list[str]) -> None:
    for col_i, h in enumerate(headers, start=1):
        cell = ws.cell(row, col_i, h)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center")


def _autowidth(ws, hint_widths: list[int] | None) -> None:
    for col_idx, col_cells in enumerate(ws.columns, start=1):
        if hint_widths and col_idx <= len(hint_widths):
            ws.column_dimensions[get_column_letter(col_idx)].width = hint_widths[col_idx - 1]
        else:
            max_len = max((len(str(c.value)) for c in col_cells if c.value is not None), default=8)
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 2, 40)


def _fmt(v: Any) -> Any:
    if v is None:
        return ""
    try:
        return round(float(v), 1)
    except (TypeError, ValueError):
        return v


def _coerce(v: Any) -> Any:
    if isinstance(v, float):
        if v != v:  # NaN
            return ""
        return round(v, 2)
    return v
