# ssot-sim — BPMN+BPSim → DES prototype (VKR Chapter 2.6)

Research prototype that turns an SSoT BPMN 2.0.2 artifact (with nested
BPSim 2.0 and custom `ssot-ext` extensions) into an executable SimPy model,
produces a process-mining-compatible event log and a scenario summary.

Pipeline stages (one module each):

1. `parser.py` — BPMN-XML → tabular model (`activities`, `gateways`,
   `events`, `flows`, `resources`, `scenarios`, `documents`, `manual_actions`)
2. `validator.py` — blocking/warning rule set (including Phase 3 checks)
3. `mapper.py` — tables → platform-independent `AbstractModel`
4. `instantiator.py` — `AbstractModel` + SimPy env → runtime
5. `executor.py` — run replications, collect traces
6. `results.py` — traces → `event_log.csv` + `summary.json`

## Install

### Prerequisites

- Python `3.12+`
- `python3-venv` (virtual environments)
- `pip`

Ubuntu/WSL setup:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
```

### Create and activate virtual environment

From project root:

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
```

After activation your prompt should start with `(venv)`.

### Install project dependencies

```bash
pip install -e .[dev]
```

Target runtime: Python 3.12+ (works on 3.11 in compatibility mode).
Dependencies: simpy, pandas, numpy, lxml, scipy, openpyxl, pytest.

### Verify installation

```bash
python -m ssot_sim --help
python -m pytest -q
```

### Daily startup (new terminal)

```bash
cd /home/dasha/Prototype
source venv/bin/activate
```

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

## Quick start (end-to-end)

1. Validate BPMN:

```bash
python -m ssot_sim validate samples/procurement.bpmn
```

2. Run simulation:

```bash
python -m ssot_sim run samples/procurement.bpmn -o out/procurement
```

3. Generate Excel report (optional):

```bash
python -m ssot_sim run samples/procurement.bpmn -o out/procurement --report out/procurement/report.xlsx
```

4. Expected artifacts:

- `out/procurement/event_log.csv`
- `out/procurement/summary.json`
- `out/procurement/report.xlsx` (if `--report` was used)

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
  and includes Phase 3 runtime columns:
  `token_id`, `loop_iteration`, `mi_index`, `boundary_event_id`
- `summary.json` — cycle/waiting times, throughput, per-resource utilisation,
  manual actions, documents, bottleneck ranking, and
  `parallelism.max_concurrent_tokens`
- `report.xlsx` (optional) — summary, event log, activities, resources,
  bottlenecks heatmap sheet, artifacts sheet

Exit code: 0 on success, 1 on blocking validation failure, 2 on parse error.

## Validator coverage

Blocking: R1, R2, R3, R4, R8, R11, R12, R13, R14, R15, R16, R17, R19, R20, R21, R22, R23, R24.

Warning-only: R5, R7, R9, R10, R18, R25.

Expert-review: R6.

External integration status: R26.

Notes:
- `R6` uses expert sign-off metadata (`ValidationMetadata.AtomicityReview`).
- `R26` expects external verification metadata (`FormalVerificationStatus`,
  optional `FormalVerificationTool`).
- `R24` enforces collaboration policy: supported subset is limited, unsupported
  multi-process/message-flow models are blocked.

See `src/ssot_sim/validator.py` for exact rule semantics.

## Tests

```
python -m pytest -q
```

`tests/test_pipeline.py` also asserts byte-identical `event_log.csv`
between two runs with the same seed.

Key tests:
- `tests/test_mvp_e2e.py` — minimal demo, 100 runs, full pipeline.
- `tests/test_modes.py` — `ncases` and `throughput_until_n`.
- `tests/test_documents_manual.py` — documents/manual actions extraction.
- `tests/test_heatmap.py` — bottleneck summary + Excel heatmap sheets.
- `tests/test_phase3_runtime.py` — OR-join/boundary/MI/loop runtime checks.
- `tests/test_validator.py` — validator checks including R8/R19/R20.
- `tests/test_collaboration_policy.py` — collaboration profile + R24 behavior.
- `tests/test_condition_eval.py` — safe condition-expression evaluator.
- `tests/test_runtime_conditions.py` — runtime condition routing behavior.
- `tests/test_runtime_hardening.py` — loop guard, MI, FIFO/LIFO/priority checks.
- `tests/test_metrics.py` — includes POSC approximation and threshold evaluation.

## Current limitations

- `conditionExpression` supports a safe subset only:
  boolean literals, comparisons, and context lookups (`case.*`, `scenario.*`,
  `context.*`). Unsupported expressions are rejected.
- Collaboration subset is intentionally limited. Supported: single executable
  process semantics (with optional lightweight collaboration wrapper and no
  executable message-flow coupling). Unsupported collaboration structures are
  blocked by validator rule `R24`.
- OR-join is supported only for constrained `ORJoinActivation` forms (`any(...)`,
  `all(...)`, `|`, `,` lists matching gateway predecessors).
- Parallel MI combined with interrupting boundary events is outside supported
  runtime subset and is blocked by validator.
- `ncases`/`throughput_until_n` treat document/manual semantics as
  analytical outputs, not as full executable document lifecycle logic.

## Metrics note

`POSC` in CLI/metrics output is a **POSC approximation** based on precedence-pair
distribution overlap, not a strict implementation of Leemans et al. (2025).

## Phase 3 sample

Use `samples/phase3_constructs.bpmn` to exercise:
- inclusive split/join + `ssot:ORJoinActivation`
- boundary timer event (interrupting/non-interrupting handling path)
- multi-instance activity and bounded loop activity
- metadata-driven checks for R6 and R26
