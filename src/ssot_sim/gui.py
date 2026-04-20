"""Graphical interface for SSoT-sim prototype (VKR 2.6).

    python -m ssot_sim gui
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("SSoT Sim — Прототип (ВКР 2.6)")
        self.geometry("820x640")
        self.resizable(True, True)
        self._running = False

        self.bpmn_var = tk.StringVar()
        self.params_var = tk.StringVar()
        self.filled_var = tk.StringVar()
        self.out_var = tk.StringVar(value="out/")

        self._build_ui()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        PAD = {"padx": 10, "pady": 4}

        # ── Step 1: BPMN file ─────────────────────────────────────────
        f1 = ttk.LabelFrame(self, text="Шаг 1 — BPMN файл", padding=6)
        f1.pack(fill=tk.X, **PAD)

        row = ttk.Frame(f1)
        row.pack(fill=tk.X)
        ttk.Entry(row, textvariable=self.bpmn_var, width=62).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(row, text="Выбрать…", command=self._pick_bpmn).pack(side=tk.LEFT, padx=2)
        ttk.Button(row, text="Проверить модель", command=self._validate,
                   style="Accent.TButton").pack(side=tk.LEFT, padx=2)

        # ── Step 2: Parameters (if needed) ────────────────────────────
        f2 = ttk.LabelFrame(self, text="Шаг 2 — Параметры BPSim (если требуются)", padding=6)
        f2.pack(fill=tk.X, **PAD)

        row2a = ttk.Frame(f2)
        row2a.pack(fill=tk.X)
        ttk.Label(row2a, text="Excel-шаблон:").pack(side=tk.LEFT)
        ttk.Entry(row2a, textvariable=self.params_var, width=44).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        ttk.Button(row2a, text="Создать шаблон", command=self._scaffold).pack(side=tk.LEFT, padx=2)
        ttk.Button(row2a, text="Открыть в Excel ↗", command=self._open_params_excel).pack(side=tk.LEFT, padx=2)

        row2b = ttk.Frame(f2)
        row2b.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(row2b, text="Готовый BPMN:  ").pack(side=tk.LEFT)
        ttk.Entry(row2b, textvariable=self.filled_var, width=44).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        ttk.Button(row2b, text="Записать параметры →", command=self._apply_params).pack(side=tk.LEFT, padx=2)

        # ── Step 3: Run ───────────────────────────────────────────────
        f3 = ttk.LabelFrame(self, text="Шаг 3 — Запуск симуляции", padding=6)
        f3.pack(fill=tk.X, **PAD)

        row3 = ttk.Frame(f3)
        row3.pack(fill=tk.X)
        ttk.Label(row3, text="Папка результатов:").pack(side=tk.LEFT)
        ttk.Entry(row3, textvariable=self.out_var, width=28).pack(side=tk.LEFT, padx=4)
        ttk.Button(row3, text="…", width=3, command=self._pick_outdir).pack(side=tk.LEFT)
        ttk.Button(row3, text="▶  Запустить симуляцию", command=self._run,
                   style="Accent.TButton").pack(side=tk.LEFT, padx=10)
        ttk.Button(row3, text="Открыть отчёт в Excel ↗", command=self._open_report).pack(side=tk.LEFT)

        # ── Progress ──────────────────────────────────────────────────
        self.progress = ttk.Progressbar(self, mode="indeterminate")
        self.progress.pack(fill=tk.X, padx=10, pady=2)

        # ── Log area ──────────────────────────────────────────────────
        f4 = ttk.LabelFrame(self, text="Лог", padding=4)
        f4.pack(fill=tk.BOTH, expand=True, **PAD)

        self.log = scrolledtext.ScrolledText(
            f4, state=tk.DISABLED, font=("Consolas", 9), wrap=tk.WORD)
        self.log.pack(fill=tk.BOTH, expand=True)
        self.log.tag_configure("warn", foreground="#b06000")
        self.log.tag_configure("error", foreground="#cc0000")
        self.log.tag_configure("ok", foreground="#007700")
        self.log.tag_configure("head", font=("Consolas", 9, "bold"))
        self.log.tag_configure("heat_high", background="#ffb3b3")
        self.log.tag_configure("heat_med", background="#ffe0a3")
        self.log.tag_configure("heat_low", background="#d7f5d7")

        # apply a minimal accent style for action buttons
        style = ttk.Style(self)
        style.configure("Accent.TButton", font=("Segoe UI", 9, "bold"))

    # ------------------------------------------------------------------
    # File pickers
    # ------------------------------------------------------------------

    def _pick_bpmn(self):
        p = filedialog.askopenfilename(
            title="Выберите BPMN файл",
            filetypes=[("BPMN files", "*.bpmn"), ("XML files", "*.xml"), ("All", "*.*")],
        )
        if p:
            self.bpmn_var.set(p)
            stem = Path(p).stem
            base = str(Path(p).parent / stem)
            if not self.params_var.get():
                self.params_var.set(base + "_params.xlsx")
            if not self.filled_var.get():
                self.filled_var.set(base + "_filled.bpmn")

    def _pick_outdir(self):
        d = filedialog.askdirectory(title="Папка для результатов")
        if d:
            self.out_var.set(d)

    # ------------------------------------------------------------------
    # Logging helpers
    # ------------------------------------------------------------------

    def _log(self, text: str, tag: str = ""):
        self.log.config(state=tk.NORMAL)
        self.log.insert(tk.END, text + "\n", tag or ())
        self.log.see(tk.END)
        self.log.config(state=tk.DISABLED)

    def _clear(self):
        self.log.config(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.config(state=tk.DISABLED)

    # ------------------------------------------------------------------
    # Thread runner
    # ------------------------------------------------------------------

    def _start(self, fn):
        if self._running:
            self._log("Подождите, уже выполняется операция…", "warn")
            return
        self._running = True
        self.progress.start(12)

        def wrapper():
            try:
                fn()
            except Exception as e:
                self.after(0, self._log, f"[ОШИБКА] {e}", "error")
            finally:
                self._running = False
                self.after(0, self.progress.stop)

        threading.Thread(target=wrapper, daemon=True).start()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _validate(self):
        bpmn = self.bpmn_var.get()
        if not bpmn:
            messagebox.showwarning("", "Сначала выберите BPMN файл")
            return
        self._clear()

        def work():
            from ssot_sim.parser import ParseError, parse_bpmn
            from ssot_sim.validator import validate

            self.after(0, self._log, f"Проверка: {bpmn}\n", "head")
            try:
                tables = parse_bpmn(bpmn)
            except ParseError as e:
                self.after(0, self._log, f"[ОШИБКА ПАРСИНГА] {e}", "error")
                return

            for w in tables.warnings:
                self.after(0, self._log, f"[ПРЕДУПРЕЖДЕНИЕ] {w}", "warn")

            report = validate(tables)
            self.after(0, self._log, report.render())

            if not report.is_blocking():
                self.after(0, self._log, "\n✓ Модель готова к симуляции.", "ok")
            elif report.parameter_gaps():
                self.after(0, self._log,
                           "\n→ Не хватает BPSim-параметров. Нажмите «Создать шаблон».", "warn")

        self._start(work)

    def _scaffold(self):
        bpmn = self.bpmn_var.get()
        if not bpmn:
            messagebox.showwarning("", "Сначала выберите BPMN файл")
            return
        out = self.params_var.get() or str(Path(bpmn).with_suffix("_params.xlsx"))
        self.params_var.set(out)

        def work():
            from ssot_sim.parser import ParseError, parse_bpmn
            from ssot_sim.scaffold import find_missing, write_template

            self.after(0, self._log, f"\nСоздание шаблона: {out}", "head")
            try:
                tables = parse_bpmn(bpmn)
            except ParseError as e:
                self.after(0, self._log, f"[ОШИБКА] {e}", "error")
                return

            for w in tables.warnings:
                self.after(0, self._log, f"[ПРЕДУПРЕЖДЕНИЕ] {w}", "warn")

            write_template(tables, out)
            missing = find_missing(tables)

            if missing:
                total = sum(len(v) for v in missing.values())
                self.after(0, self._log, f"✓ Шаблон создан: {out}", "ok")
                self.after(0, self._log,
                           f"  Нужно заполнить {total} ячеек ({', '.join(missing.keys())})")
                self.after(0, self._log,
                           "→ Откройте файл в Excel, заполните пустые ячейки и сохраните.", "warn")
            else:
                self.after(0, self._log,
                           "✓ Все параметры уже присутствуют — шаблон создан для просмотра.", "ok")

        self._start(work)

    def _open_params_excel(self):
        p = self.params_var.get()
        if not p or not Path(p).exists():
            messagebox.showinfo("", "Сначала создайте шаблон кнопкой «Создать шаблон».")
            return
        subprocess.Popen(["cmd", "/c", "start", "", p], shell=False)

    def _apply_params(self):
        bpmn = self.bpmn_var.get()
        xlsx = self.params_var.get()
        out = self.filled_var.get() or str(Path(bpmn).with_suffix(".filled.bpmn"))
        self.filled_var.set(out)

        if not bpmn or not xlsx:
            messagebox.showwarning("", "Укажите BPMN файл и Excel с параметрами")
            return
        if not Path(xlsx).exists():
            messagebox.showerror("Ошибка", f"Файл не найден:\n{xlsx}")
            return

        def work():
            from ssot_sim.inject import InjectError, apply_params

            self.after(0, self._log, f"\nЗапись параметров: {xlsx} → {out}", "head")
            try:
                apply_params(bpmn, xlsx, out)
            except InjectError as e:
                self.after(0, self._log, f"[ОШИБКА] {e}", "error")
                return
            self.after(0, self._log, f"✓ Готово: {out}", "ok")
            self.after(0, self._log, "→ Нажмите «▶ Запустить симуляцию».", "warn")

        self._start(work)

    def _run(self):
        bpmn = self.filled_var.get() or self.bpmn_var.get()
        if not bpmn:
            messagebox.showwarning("", "Выберите BPMN файл")
            return
        out_dir = self.out_var.get() or "out/"
        report_path = str(Path(out_dir) / "report.xlsx")

        self._clear()

        def work():
            from ssot_sim.executor import run as run_executor
            from ssot_sim.mapper import map_to_abstract
            from ssot_sim.parser import ParseError, parse_bpmn
            from ssot_sim.report import write_report
            from ssot_sim.results import build_event_log, build_summary
            from ssot_sim.validator import validate

            self.after(0, self._log, f"Запуск: {bpmn}", "head")

            try:
                tables = parse_bpmn(bpmn)
            except ParseError as e:
                self.after(0, self._log, f"[ОШИБКА ПАРСИНГА] {e}", "error")
                return

            for w in tables.warnings:
                self.after(0, self._log, f"[ПРЕДУПРЕЖДЕНИЕ] {w}", "warn")

            report = validate(tables)
            if report.is_blocking():
                self.after(0, self._log, "Модель не прошла валидацию:", "error")
                self.after(0, self._log, report.render())
                return

            self.after(0, self._log, "Симуляция запущена…")
            model = map_to_abstract(tables)
            trace = run_executor(model)
            event_log = build_event_log(trace)
            summary = build_summary(event_log)

            out_p = Path(out_dir)
            out_p.mkdir(parents=True, exist_ok=True)
            event_log.to_csv(out_p / "event_log.csv", index=False, lineterminator="\n")
            (out_p / "summary.json").write_text(
                json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
            write_report(event_log, summary, report_path)

            sc = model.scenario
            lines = [
                "",
                "=" * 52,
                f" Сценарий        : {sc.id}  (seed={sc.seed})",
                f" Повторений      : {sc.replications}",
                f" Кейсов завершено: {summary['cases']}",
                "=" * 52,
            ]
            ct = summary.get("cycle_time", {})
            if ct and summary["cases"] > 0:
                lines += [
                    " Время цикла (с):",
                    f"   среднее={ct['mean']:.0f}  медиана={ct['median']:.0f}"
                    f"  p95={ct['p95']:.0f}  мин={ct['min']:.0f}  макс={ct['max']:.0f}",
                ]
            wt = summary.get("waiting_time", {})
            if wt and summary["cases"] > 0:
                lines += [
                    " Время ожидания (с):",
                    f"   среднее={wt['mean']:.0f}  p95={wt['p95']:.0f}",
                ]
            util = summary.get("resource_utilization", {})
            if util:
                lines.append(" Загрузка ресурсов:")
                for rid, u in util.items():
                    lines.append(f"   {rid}: {u * 100:.1f}%")
            throughput = summary.get("throughput", {})
            if throughput:
                lines.append(" Throughput:")
                lines.append(
                    f"   completed={throughput.get('completed_cases', 0)}"
                    f"  rate={throughput.get('cases_per_time_unit', 0):.6f} кейсов/сек"
                )
            lines += [
                "=" * 52,
                f" event_log.csv → {out_p / 'event_log.csv'}",
                f" report.xlsx   → {report_path}",
            ]
            for line in lines:
                self.after(0, self._log, line)

            self.after(0, self._render_heatmap, summary)

            if summary["cases"] == 0 and model.activities:
                total = sum(
                    a.duration.params.get("mean", a.duration.params.get("value", 0))
                    for a in model.activities.values()
                )
                self.after(0, self._log,
                           f"\n[ПРЕДУПРЕЖДЕНИЕ] Ни один кейс не завершился за {sc.duration:.0f}s.", "warn")
                self.after(0, self._log,
                           f"  Суммарная оценка длительностей активностей: ~{total:.0f}s.", "warn")
                self.after(0, self._log,
                           "  Увеличьте поле 'duration' в листе Scenarios (в 3–5 раз).", "warn")
            else:
                self.after(0, self._log, "\n→ Нажмите «Открыть отчёт в Excel».", "ok")

        self._start(work)

    def _open_report(self):
        out = self.out_var.get() or "out/"
        p = Path(out) / "report.xlsx"
        if not p.exists():
            messagebox.showinfo("", "Сначала запустите симуляцию.")
            return
        subprocess.Popen(["cmd", "/c", "start", "", str(p)], shell=False)

    def _render_heatmap(self, summary: dict):
        bottlenecks = summary.get("bottlenecks", [])
        if not bottlenecks:
            return
        self._log("")
        self._log(" Тепловая карта узких мест (MVP)", "head")
        self._log(" activity_id | score | wait_mean | util_proxy")
        top = bottlenecks[:10]
        for row in top:
            score = float(row.get("bottleneck_score", 0.0))
            tag = "heat_low"
            if score >= 0.66:
                tag = "heat_high"
            elif score >= 0.33:
                tag = "heat_med"
            line = (
                f" {row.get('activity_id')} | {score:.3f} | "
                f"{row.get('mean_wait', 0):.2f} | {row.get('utilization_proxy', 0):.3f}"
            )
            self._log(line, tag)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
