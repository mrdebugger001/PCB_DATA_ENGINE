# PCB Data Engine project memory

Reviewed 2026-12-13. Runtime checks and test results refer to the 2026-12-12 project review and startup. Saved corpus and training metrics refer to their originating reports.

The workspace contains two independent Python 3.12 virtual environments on Windows. Run commands from the owning engine folder because both packages use the top-level name `src`. The workspace root [project memory](../PROJECT_CONTEXT_MEMORY.md) describes the connection between the engines.

## Role and current state

Owns the component registry, circuit and board verification, and the versioned dataset exports consumed by the sibling training engine. See the [training engine memory](../PCB_LLM_TRAINING_ENGINE/PROJECT_MEMORY.md).

The entry point is `pcb-engine` in `src/cli/main.py`. Its commands cover initialization, ingestion, export, external-source synchronization/acquisition/expansion and read-only inspection (`db-summary`, `db-table`, `db-query`, `dataset-view`, `db-web`). The main configuration object is `src/config.py`; source and license policy live under `configs/`.

1. **Acquire and gate sources.** `src/ingestion/pipeline.py` dispatches legacy and V2 external adapters in `src/source_adapters/`. The V2 registry in `configs/sources/competitor_sources.yaml` describes 11 external sources, revisions, licenses and usage status. `src/ingestion/license_gate.py` applies `configs/licenses/licensing_policy.yaml`. `REVIEW_REQUIRED` is blocked from ingestion and training, while research-only and conditional sources have separate restrictions. Preserve the source's attribution and status in exports.
2. **Parse and normalize.** `src/parsers/` reads KiCad projects, schematics, boards, netlists, BOMs and libraries. `src/component_registry/` and `database/` hold component intelligence and pin mappings. `src/circuit_ir/schemas.py` and `src/board_ir/schemas.py` define the structured records that downstream checks consume. `src/normalization/` standardizes inputs.
3. **Generate and verify.** `src/synthetic_generation/` builds pilot circuits. `src/design_blocks/`, `src/board_generators/`, `src/board_synthetic/`, `src/power_tree/`, `src/signal_integrity/`, `src/board_schematic/`, `src/board_layout/` and `src/board_verification/` build and check board systems. Validation combines graph connectivity, SKiDL execution, KiCad ERC/DRC and SPICE where applicable. `scripts/compile_skidl_to_kicad.py` provides the SKiDL-to-KiCad compilation path used by the web UI.
4. **Partition and export.** `src/deduplication/`, `src/partitioning/`, `src/manifests/`, `src/export/`, `src/board_export/` and `src/external_pipelines/` handle fingerprints, family-level split isolation, manifests and JSONL/Parquet datasets. The independent evaluation collection and sealed board benchmark must stay outside training data.

**Observed database:** `database/pcb_data_engine.db` is about 82.3 MB. Read-only SQLite queries found 22 sources, 952 components, 4,262 projects, 4,171 annotations, 5,278 artifacts, 68,411 external lineage rows, 199 synthetic records, 23 dataset manifest rows and 3 legacy fault-repair rows. The V3 fault-repair export has 4 rows, so these are separate counts and should not be combined casually.

**Reported dataset state:** `reports/overall_dataset_quality_report.json` records 7 original exported dataset families, 4,256 schematic/circuit records, 952 components, 4,171 annotations, 6 isolated evaluation records and zero cross-partition leakage at its 2026-12-09 generation time. The V2 expansion report records 3,971 verified unique SKiDL examples, of which 3,131 fit an exact 1,536-token cap, plus 3,965 netlist JSON records, 1,727 canonical schematic-API examples, 48,511 nonduplicate analog/SPICE records and 345 routing records. These are different dataset views and processing stages, so their counts are not additive.

**V3 board manifest:** `data/datasets/v3_boards/abae_v3_manifest.json` records 182 clean boards from 186 candidates, with 146 training and 36 validation boards across 34 family groups. It records 5 sealed evaluation boards, 4 fault-repair pairs, zero cross-family partition leakage and zero sealed leakage. Datasets cover advanced/communication/mixed-signal/programmer boards, power trees, signal maps, integrated schematics/layouts, verification, faults and Tasks A–G. The saved completion report separately says 176 synthetic boards passed and 12 V3 components plus 18 design blocks were seeded.

## Runtime

- **Observed:** Windows, Python 3.12.10, `uv` 0.13.15, and two `.venv` environments. `pyproject.toml` and `uv.lock` live in each engine. `uv sync --locked --check --extra dev` found no changes needed. The data environment has 80 compatible packages and the training environment 66.
- **Observed:** Data-side key packages include Pydantic 2, SQLAlchemy, PyArrow, datasets, NetworkX, SKiDL 3.0.0, kiutils, Typer and pytest. Training-side packages include PyTorch 2.11.0+cu128, Transformers 5.27.0, PEFT 0.22.0, TRL 1.20.0, Accelerate 1.16.0 and bitsandbytes 0.50.2.
- **Observed:** KiCad CLI 10.0.8, 223 symbol libraries, 155 footprint libraries and `ngspice.dll` are present in `tools/KiCad/10.0`. The normal system installer required administrator access. Source defaults and YAML paths were updated to the workspace copy on 2026-12-12. Older reports and `PCB_DATA_ENGINE/PROJECT_MEMORY.md` still mention the former `C:/Program Files/KiCad/10.0` location and KiCad 10.0.6.
- **Practical constraint:** Several paths in code and saved reports are absolute Windows paths. Moving this workspace requires updating KiCad defaults and any generated absolute paths. `ngspice.dll` is available. A standalone `ngspice.exe` or `ngspice_con.exe` was not found in the KiCad bin directory during setup.

The last full data engine check passed 29 tests in 38.71 seconds with workspace KiCad.


## Contracts to preserve

- Treat `ProjectIR` in `src/circuit_ir/schemas.py` as the circuit interchange format. Trace changes through components and their pins, named nets, explicit connections, optional layout and validation. An imported row with components and no connections is insufficient evidence of a wired circuit.
- Treat `BoardSystemIR` in `src/board_ir/schemas.py` as the board interchange format. It combines `BoardSpec`, power tree, thermal budget, signal map, architecture, component selection, layout constraints and validation. Keep component references, KiCad symbol pin numbers, footprint pad numbers and net labels consistent when converting representations.
- `src/graph_engine/bipartite.py` checks connectivity independently of KiCad. `src/validation/verifier.py` handles circuit validation. `src/board_verification/verifier.py` combines circuit, power, signal, physical, analog and prototype evidence for boards. Preserve the distinction between PASS, FAIL and UNCHECKED. The circuit SPICE runner can use the bundled DLL. The board verifier has a separate executable lookup for its analog check. Bench testing and human review need their own evidence.
- `src/board_schematic/hierarchical.py` produces the nine-sheet hierarchy and netlist parity check. `src/board_layout/placement_routing.py` handles footprints, placement, routing and manufacturing output. When changing the generators or reusable blocks, inspect the resulting ERC, DRC, connectivity parity and generated KiCad files together.
- Circuit dedup begins with `src/deduplication/dedup.py`. Cross-source matching is in `cross_source.py`. Grouped split assignment is in `src/partitioning/splitter.py`. V3 board export fingerprints power, signals, connectivity, BOM, layout and prompt. Preserve family-level isolation when adding variants. Maintain source revisions, licensing, lineage and SHA-256 manifests alongside dataset changes.
- SchGen schematic API examples, SKiDL, wire netlists, raw PCB geometry, analog SPICE and verifier benchmarks have different schemas and eligibility rules. Follow each processor in `src/external_pipelines/` and the associated export policy before mixing sources. Do not add sealed evaluation material to train or validation.
- V3 task IDs live in `src/board_export/tasks.py`. A is board specification, B power tree and thermal budget, C signal map, D circuit IR and SKiDL, E schematic hierarchy, F layout constraints and G design review and repair. Board export can fall back to estimated token counts. The Phase 21 training curriculum applies the pinned tokenizer with its chat template.

## Entry points and side effects

Run these PowerShell commands from this engine folder.

```powershell
.\.venv\Scripts\pcb-engine.exe --help
.\.venv\Scripts\pcb-engine.exe db-summary
.\.venv\Scripts\pcb-engine.exe db-query "SELECT COUNT(*) FROM projects"
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=short
uv sync --locked --check --extra dev
```

| Entry point | Purpose and writes |
| --- | --- |
| `scripts/run_e2e_demo.py` | Demo circuit workflow and fixtures. Read the script before running against persisted data. |
| `scripts/build_pilot_corpus.py` | Builds the local pilot corpus and exports used by the original training path. |
| `scripts/run_external_expansion.py` | External acquire, process and export workflow. Supports `--skip-acquisition`, `--post-process-only`, `--skidl-target` and `--max-seq-len`. Processing modes can still rewrite reports and exports. |
| `scripts/run_abae_v3_pipeline.py` | Generates and verifies board variants, writes board artifacts, exports datasets and reports. Use `--compact` for fewer variants and `--workers` to control KiCad concurrency. It still uses the project output locations. |
| `scripts/compile_skidl_to_kicad.py` | Compiler invoked by Studio with an explicit output directory. It handles generated SKiDL and emits KiCad files, previews and JSON status. Keep its invocation and output format compatible with the sibling UI. |

## Troubleshooting and source locations

| Change or symptom | Start here |
| --- | --- |
| Ingestion rejected or interrupted | `configs/sources/`, `configs/licenses/licensing_policy.yaml`, `src/ingestion/`, adapter checkpoint and source ingestion reports |
| Wrong pin, footprint or component metadata | `src/component_registry/`, `src/design_blocks/`, `src/parsers/`, installed KiCad symbol and footprint libraries |
| Missing marks in a training export | Inspect corpus eligibility, parser and verifier evidence, family split, `configs/exports/export_policy.yaml`, JSONL and manifest |
| KiCad missing after moving checkout | `src/config.py`, parser and validation YAML, schematic/layout/compiler defaults, and sibling Phase 21 evaluator. Several defaults still embed absolute workspace paths. |
| SPICE remains UNCHECKED | Check both the CLI and DLL paths and read the relevant runner. The presence of the DLL alone does not satisfy the board verifier's standalone executable lookup. |
| Integration behavior changed | `tests/conftest.py` creates temporary SQLite and config fixtures. Use `tests/external/`, `tests/validation/` and `tests/v3_boards/` for focused regressions. |

## Evidence and handoff

Read `DATASET_EXPANSION_REPORT.md` for the historical V2 import and quality breakdown, `ABAE_V3_COMPLETION_REPORT.md` for board generation milestones, and `IMPLEMENTATION_REPORT.md` for the original pipeline. For current artifact counts start with read-only SQLite queries and the actual manifests. The V3 manifest and the historical compact report cover different runs. Prefer the expanded manifest for current V3 export counts. When updating this file, date the change and point to the command, report or manifest that supports it.

