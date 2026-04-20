# ssot-sim — BPMN+BPSim → DES prototype (VKR Chapter 2.6)

Research MVP that turns an SSoT BPMN 2.0.2 artifact (with nested BPSim 2.0
and four custom `ssot-ext` extensions) into an executable SimPy model,
produces a process-mining-compatible event log and a scenario summary.

Pipeline stages (one module each):

1. `parser.py` — BPMN-XML → tabular model (`activities`, `gateways`,
   `events`, `flows`, `resources`, `scenarios`, `documents`, `manual_actions`)
2. `validator.py` — Phase 1 rule set (see list below)
3. `mapper.py` — tables → platform-independent `AbstractModel`
4. `instantiator.py` — `AbstractModel` + SimPy env → runtime
5. `executor.py` — run replications, collect traces
6. `results.py` — traces → `event_log.csv` + `summary.json`

## Install

```
cd C:/Users/smirn/Documents/prototype
pip install -e .[dev]
```

Target runtime: Python 3.12+ (works on 3.11 in compatibility mode).
Dependencies: simpy, pandas, numpy, lxml, scipy, openpyxl, pytest.

## CLI

```
python -m ssot_sim validate     samples/procurement.bpmn
python -m ssot_sim run          samples/procurement.bpmn -o out/
python -m ssot_sim run          samples/procurement.bpmn -o out/ --scenario Scenario_Base
python -m ssot_sim run          samples/mvp_minimal.bpmn -o out/mvp_minimal --report out/mvp_minimal/report.xlsx
python -m ssot_sim run          samples/mvp_minimal.bpmn -o out/mvp_tp --run-mode throughput_until_n --target-cases 100
python -m ssot_sim scaffold     samples/CAPEX.bpmn -o capex_params.xlsx
python -m ssot_sim apply-params samples/CAPEX.bpmn capex_params.xlsx -o samples/CAPEX_filled.bpmn
python -m ssot_sim metrics      out/event_log.csv --reference reference.csv
```

### Workflow for a fresh BPMN exported from a modeller

When a model has no BPSim parameters yet (R15/R16/R21 fail), use the
Excel-based scaffolding loop:

1. `scaffold` — generates a multi-sheet `*.xlsx`
   (Activities · XOR_Branches · ArrivalSources · Resources · Scenarios).
   Cells already known are pre-filled, the rest are blank with comments
   explaining the allowed distribution names.
2. Open the workbook in Excel, fill the missing cells.
3. `apply-params` — re-emits a new BPMN file with `<bpsim:BPSimData>`
   injected into the root `<bpmn:extensionElements>`. The original BPMN
   is **not** modified.
4. `validate` and then `run` on the new BPMN.

Output files in `out/`:
- `event_log.csv` — sorted by (replication, case_id, start_time, activity_id)
- `summary.json` — cycle/waiting times, throughput, per-resource utilisation,
  manual actions, documents, bottleneck ranking
- `report.xlsx` (optional) — summary, event log, activities, resources,
  bottlenecks heatmap sheet, artifacts sheet

Exit code: 0 on success, 1 on blocking validation failure, 2 on parse error.

## Phase 1 validator coverage

Blocking (implemented): R1, R2, R3, R4, R15, R16, R17, R21, R22, R23.
Warning-only: R5, R7, R9, R10, R18, R25.
Planned for Phase 3 (reported as `SKIPPED`): R6, R11, R12, R13, R14, R26.

See `src/ssot_sim/validator.py` for exact rule semantics.

## Tests

```
python -m pytest -q
```

`tests/test_pipeline.py` also asserts byte-identical `event_log.csv`
between two runs with the same seed.

Additional MVP tests:
- `tests/test_mvp_e2e.py` — minimal demo, 100 runs, full pipeline.
- `tests/test_modes.py` — `ncases` and `throughput_until_n`.
- `tests/test_documents_manual.py` — documents/manual actions extraction.
- `tests/test_heatmap.py` — bottleneck summary + Excel heatmap sheets.

## MVP limitations (Phase 3 work)

- Parallel split → collapses to first branch; proper AND-tokens are not
  simulated.
- OR-join runtime activation is not implemented; `ORJoinActivation` is
  parsed and stored only.
- LIFO resource policy falls back to FIFO.
- Boundary events, multi-instance activities, loops are out of scope.
- `conditionExpression` support in routing is limited to literal
  true/false expressions in this MVP.
- `ncases`/`throughput_until_n` treat document/manual semantics as
  analytical outputs, not as full executable document lifecycle logic.
