"""Command-line interface for the SSoT-sim prototype.

    python -m ssot_sim validate <bpmn>
    python -m ssot_sim run <bpmn> -o <dir> [--scenario NAME] [--report <xlsx>]
    python -m ssot_sim report <event_log_csv> -o <xlsx> [--summary <json>]

Returns non-zero exit codes on validation failure or runtime error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .executor import run as run_executor
from .mapper import map_to_abstract
from .parser import ParseError, parse_bpmn
from .results import build_event_log, build_summary
from .validator import validate


def _emit_parse_warnings(tables) -> None:
    """Print any parser-level warnings (e.g. multi-process) to stderr."""
    for w in tables.warnings:
        print(f"[ПРЕДУПРЕЖДЕНИЕ] {w}", file=sys.stderr)


def _print_run_summary(summary: dict, model, out_dir: Path, report_path: Path | None = None) -> None:
    sep = "=" * 56
    print(sep)
    sc = model.scenario
    print(f" Сценарий        : {sc.id}  (seed={sc.seed}, повторений={sc.replications})")
    print(f" Режим           : {sc.run_mode}")
    if sc.target_cases is not None:
        print(f" Целевые кейсы   : {sc.target_cases}")
    print(f" Кейсов завершено: {summary['cases']}")
    print(sep)

    ct = summary.get("cycle_time", {})
    if ct and summary["cases"] > 0:
        print(" Время цикла (с)")
        print(f"   среднее : {ct.get('mean', 0):.0f}"
              f"   медиана : {ct.get('median', 0):.0f}"
              f"   p95 : {ct.get('p95', 0):.0f}")
        print(f"   мин     : {ct.get('min', 0):.0f}"
              f"   макс    : {ct.get('max', 0):.0f}")
        print()

    wt = summary.get("waiting_time", {})
    if wt and summary["cases"] > 0:
        print(" Время ожидания (с)")
        print(f"   среднее : {wt.get('mean', 0):.0f}"
              f"   p95 : {wt.get('p95', 0):.0f}")
        print()

    util = summary.get("resource_utilization", {})
    if util:
        print(" Загрузка ресурсов")
        for rid, u in util.items():
            print(f"   {rid} : {u * 100:.1f}%")
        print()

    tp = summary.get("throughput", {})
    if tp:
        print(" Throughput")
        print(f"   завершено: {tp.get('completed_cases', 0)}")
        print(f"   скорость : {tp.get('cases_per_time_unit', 0):.6f} кейсов/сек")
        print()

    manual = summary.get("manual_actions", [])
    docs = summary.get("documents", [])
    if manual or docs:
        print(" Артефакты")
        if manual:
            print(f"   manual actions: {', '.join(manual)}")
        if docs:
            print(f"   documents     : {', '.join(docs)}")
        print()

    print(sep)
    print(" Файлы результатов")
    print(f"   Журнал событий : {out_dir / 'event_log.csv'}")
    print(f"   Сводка (JSON)  : {out_dir / 'summary.json'}")
    if report_path:
        print(f"   Excel-отчёт    : {report_path}")


def _cmd_validate(args: argparse.Namespace) -> int:
    try:
        tables = parse_bpmn(args.bpmn)
    except ParseError as e:
        print(f"Parse error: {e}", file=sys.stderr)
        return 2
    _emit_parse_warnings(tables)
    report = validate(tables)
    hint = None
    if report.parameter_gaps():
        hint = (
            "Hint: rules " + ", ".join(report.parameter_gaps()) +
            " indicate missing BPSim parameters. Generate an Excel template:\n"
            f"  python -m ssot_sim scaffold {args.bpmn} -o params.xlsx\n"
            "Fill the blanks in Excel, then write back into the BPMN:\n"
            f"  python -m ssot_sim apply-params {args.bpmn} params.xlsx -o filled.bpmn"
        )
    print(report.render(hint=hint))
    return 1 if report.is_blocking() else 0


def _cmd_run(args: argparse.Namespace) -> int:
    try:
        tables = parse_bpmn(args.bpmn)
    except ParseError as e:
        print(f"Parse error: {e}", file=sys.stderr)
        return 2

    _emit_parse_warnings(tables)

    report = validate(tables)
    if report.is_blocking():
        print("Validation failed — cannot run simulation:", file=sys.stderr)
        print(report.render(), file=sys.stderr)
        return 1

    model = map_to_abstract(tables, scenario_id=args.scenario)
    if getattr(args, "run_mode", None):
        model.scenario.run_mode = str(args.run_mode).strip().lower()
    if getattr(args, "target_cases", None) is not None:
        model.scenario.target_cases = int(args.target_cases)
    trace = run_executor(model)
    event_log = build_event_log(trace)
    summary = build_summary(event_log)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    event_log_path = out_dir / "event_log.csv"
    summary_path = out_dir / "summary.json"

    event_log.to_csv(event_log_path, index=False, lineterminator="\n")
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")

    # Diagnostic: no cases completed.
    if summary["cases"] == 0 and model.activities:
        total_est = sum(
            a.duration.params.get("mean", a.duration.params.get("value", 0))
            for a in model.activities.values()
        )
        dur = model.scenario.duration
        print(
            f"\n[ПРЕДУПРЕЖДЕНИЕ] Ни один кейс не завершился за {dur:.0f}s.\n"
            f"  Грубая последовательная оценка суммарной длительности активностей:"
            f" ~{total_est:.0f}s.\n"
            f"  Попробуйте увеличить поле 'duration' в листе Scenarios в 3–5 раз"
            f" относительно этой оценки.",
            file=sys.stderr,
        )

    report_path: Path | None = None
    if getattr(args, "report", None):
        from .report import write_report
        report_path = Path(args.report)
        write_report(event_log, summary, report_path)

    _print_run_summary(summary, model, out_dir, report_path)
    return 0


def _cmd_scaffold(args: argparse.Namespace) -> int:
    from .scaffold import find_missing, write_template

    try:
        tables = parse_bpmn(args.bpmn)
    except ParseError as e:
        print(f"Parse error: {e}", file=sys.stderr)
        return 2

    _emit_parse_warnings(tables)

    out_path = Path(args.out)
    write_template(tables, out_path)
    print(f"Scaffold written to: {out_path}")

    missing = find_missing(tables)
    if missing:
        print("\nNeeds your input:")
        for sheet, ids in missing.items():
            print(f"  {sheet}: {len(ids)} item(s)")
            for i in ids[:10]:
                print(f"      - {i}")
            if len(ids) > 10:
                print(f"      ... and {len(ids) - 10} more")
        print(
            "\nFill in the blanks in Excel, then run:\n"
            f"  python -m ssot_sim apply-params {args.bpmn} {out_path} -o <new>.bpmn"
        )
    else:
        print("\nAll parameters already present — the workbook is for review only.")
    return 0


def _cmd_apply_params(args: argparse.Namespace) -> int:
    from .inject import InjectError, apply_params

    try:
        out = apply_params(args.bpmn, args.xlsx, args.out)
    except InjectError as e:
        print(f"Inject error: {e}", file=sys.stderr)
        return 2
    print(f"Updated BPMN written to: {out}")
    return 0


def _cmd_metrics(args: argparse.Namespace) -> int:
    import pandas as pd

    from .metrics import evaluate_against_thresholds

    sim_path = Path(args.event_log)
    ref_path = Path(args.reference)
    if not sim_path.exists():
        print(f"Event log not found: {sim_path}", file=sys.stderr)
        return 2
    if not ref_path.exists():
        print(f"Reference log not found: {ref_path}", file=sys.stderr)
        return 2

    sim_log = pd.read_csv(sim_path)
    ref_log = pd.read_csv(ref_path)
    report = evaluate_against_thresholds(sim_log, ref_log)

    rows = [(name, payload) for name, payload in report.items() if isinstance(payload, dict)]
    name_w = max(len(n) for n, _ in rows)
    print(f"{'Metric'.ljust(name_w)}  Value      Threshold   Status")
    print("-" * (name_w + 34))
    for name, payload in rows:
        value = payload["value"]
        threshold = payload["threshold"]
        direction = payload["direction"]
        status = "PASS" if payload["passed"] else "FAIL"
        v_str = f"{value:.4f}" if value != float("inf") else "  inf"
        print(f"{name.ljust(name_w)}  {v_str:>8}  {direction} {threshold:<6}  {status}")

    overall = "PASS" if report["overall_passed"] else "FAIL"
    print(f"\nOverall: {overall}")

    if args.json:
        out_path = Path(args.json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
        print(f"JSON report : {out_path}")

    return 0 if report["overall_passed"] else 1


def _cmd_gui(_args: argparse.Namespace) -> int:
    from .gui import main as gui_main
    gui_main()
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    import pandas as pd

    from .report import write_report
    from .results import build_summary

    event_log_path = Path(args.event_log)
    if not event_log_path.exists():
        print(f"Event log not found: {event_log_path}", file=sys.stderr)
        return 2

    event_log = pd.read_csv(event_log_path)

    summary: dict | None = None
    if getattr(args, "summary", None):
        summary_path = Path(args.summary)
        if not summary_path.exists():
            print(f"Summary not found: {summary_path}", file=sys.stderr)
            return 2
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    else:
        summary = build_summary(event_log)

    out_path = Path(args.out)
    write_report(event_log, summary, out_path)
    print(f"Excel-отчёт записан: {out_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ssot_sim",
                                description="SSoT BPMN+BPSim -> DES prototype (VKR 2.6)")
    sub = p.add_subparsers(dest="command", required=True)

    pv = sub.add_parser("validate", help="Validate an SSoT BPMN file against Phase 1 rules")
    pv.add_argument("bpmn", type=str, help="Path to the BPMN+BPSim XML artifact")
    pv.set_defaults(func=_cmd_validate)

    pr = sub.add_parser("run", help="Validate and simulate the SSoT BPMN file")
    pr.add_argument("bpmn", type=str)
    pr.add_argument("-o", "--out", type=str, required=True,
                    help="Output directory for event_log.csv and summary.json")
    pr.add_argument("--scenario", type=str, default=None,
                    help="Scenario id to run (defaults to the base scenario)")
    pr.add_argument("--report", type=str, default=None, metavar="XLSX",
                    help="Optional path to write an Excel results report (.xlsx)")
    pr.add_argument(
        "--run-mode",
        type=str,
        choices=["horizon", "ncases", "throughput_until_n"],
        default=None,
        help="Override scenario run mode",
    )
    pr.add_argument(
        "--target-cases",
        type=int,
        default=None,
        help="Target completed cases for ncases/throughput_until_n modes",
    )
    pr.set_defaults(func=_cmd_run)

    psc = sub.add_parser("scaffold",
                         help="Generate an Excel template for missing BPSim parameters")
    psc.add_argument("bpmn", type=str, help="Path to the BPMN file to inspect")
    psc.add_argument("-o", "--out", type=str, required=True,
                     help="Path of the output .xlsx workbook")
    psc.set_defaults(func=_cmd_scaffold)

    pap = sub.add_parser("apply-params",
                         help="Inject parameters from a filled scaffold workbook back into the BPMN")
    pap.add_argument("bpmn", type=str, help="Original BPMN file")
    pap.add_argument("xlsx", type=str, help="Filled scaffold workbook")
    pap.add_argument("-o", "--out", type=str, required=True,
                     help="Output path for the parameterised BPMN")
    pap.set_defaults(func=_cmd_apply_params)

    pm = sub.add_parser("metrics", help="Compare a simulated event log against a reference (CFLS/CTD/WTD/ΔUtil/POSC-approx)")
    pm.add_argument("event_log", type=str, help="Path to the simulated event_log.csv")
    pm.add_argument("--reference", type=str, required=True,
                    help="Path to the reference event log CSV")
    pm.add_argument("--json", type=str, default=None,
                    help="Optional path to write the full report as JSON")
    pm.set_defaults(func=_cmd_metrics)

    pgui = sub.add_parser("gui", help="Открыть графический интерфейс")
    pgui.set_defaults(func=_cmd_gui)

    prep = sub.add_parser("report",
                           help="Generate an Excel results report from an event log")
    prep.add_argument("event_log", type=str, help="Path to event_log.csv")
    prep.add_argument("-o", "--out", type=str, required=True,
                      help="Output path for the Excel report (.xlsx)")
    prep.add_argument("--summary", type=str, default=None,
                      help="Optional path to summary.json (recalculated if omitted)")
    prep.set_defaults(func=_cmd_report)

    return p


def main(argv: list[str] | None = None) -> int:
    # Ensure UTF-8 output on Windows where the default encoding may be CP1252.
    import io
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
