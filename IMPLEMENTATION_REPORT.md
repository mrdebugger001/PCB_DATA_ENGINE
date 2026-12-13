# PCB_DATA_ENGINE — Implementation Report

**Project:** Autonomous PCB Design AI — Phase-Wise Dataset Collection and Construction System  
**Location:** `d:\pcb ds\PCB_DATA_ENGINE\`  
**Python / Environment:** Python 3.12.10 managed via `uv` (`pyproject.toml`, `uv.lock`, `.venv/`)  
**Status:** Phases 0–11 Implemented & Verified (`11/11` pytest tests passing, E2E demo passing)

---

## 1. Project Overview

`PCB_DATA_ENGINE` is a modular, reproducible electronic-design dataset engineering pipeline. It collects raw electronic design data from heterogeneous sources, normalizes them into a canonical **Circuit Intermediate Representation (`CircuitIR`)**, validates electrical and physical correctness deterministically, generates parametric synthetic circuits, constructs controlled fault-and-repair pairs, attaches grounded natural-language annotations, deduplicates and partitions by project family, and exports **7 independent, versioned datasets** in JSONL, Parquet, and original artifact formats.

Model training and fine-tuning are intentionally outside the scope of this system; the system's sole responsibility is producing clean, traceable, independently verified datasets.

---

## 2. Repository Structure

```text
PCB_DATA_ENGINE/
├── configs/                    # Phase 0: Scope, source registry, licensing, parser, validation, export configs
├── data/
│   ├── raw/                    # Immutable raw source downloads/imports
│   ├── staging/                # Extracted archives and ingestion resume checkpoints
│   ├── processed/              # Normalized CircuitIR JSONs and extracted datasheet JSONs
│   ├── datasets/               # Final 7 independent exported datasets (JSONL + Parquet)
│   ├── synthetic/              # Generated synthetic CircuitIR + SKiDL scripts
│   └── artifacts/              # Immutable SHA-256-indexed originals, reconstructed SKiDL, ERC/DRC reports
├── database/
│   ├── models/                 # SQLAlchemy 2.0 ORM models (SQLite & PostgreSQL compatible)
│   └── repositories/           # RegistryRepository data access layer
├── src/
│   ├── cli/                    # Typer CLI (`init`, `ingest`, `export`)
│   ├── ingestion/              # LicenseGate + IngestionManager
│   ├── source_adapters/        # 10 independent source adapters
│   ├── component_registry/     # Pin-role ontology, 60-component golden library, searchable registry
│   ├── datasheet_extraction/   # Page-grounded PDF datasheet extractor
│   ├── parsers/                # 7 KiCad parsers + unified project extractor
│   ├── circuit_ir/             # 13 canonical Pydantic CircuitIR schemas
│   ├── normalization/          # Component & CircuitIR normalizers
│   ├── graph_engine/           # NetworkX bipartite graph builder, connectivity verifier, isomorphism
│   ├── validation/             # KiCad CLI ERC/DRC runner, ngspice runner, ProjectVerifier
│   ├── skidl_conversion/       # CircuitIR -> SKiDL Python script generator
│   ├── synthetic_generation/   # 7 deterministic parametric circuit generators
│   ├── fault_injection/        # 8-category controlled fault injector & verified repair builder
│   ├── annotation/             # Grounded requirements, NL prompt, and explanation generator
│   ├── deduplication/          # SHA-256, netlist/graph fingerprint, topology, and prompt dedup
│   ├── partitioning/           # 80/10/10 family-grouped splitter + sealed evaluation split
│   ├── export/                 # 7-dataset JSONL + Parquet exporter
│   └── manifests/              # Dataset manifest generator + 12-report quality suite
├── scripts/                    # `run_e2e_demo.py` full pipeline demonstration
├── tests/                      # 11 automated pytest tests across 7 test suites
├── manifests/                  # Exported dataset manifests with SHA-256 hashes
├── reports/                    # 12 generated JSON quality reports
└── logs/                       # Per-adapter ingestion logs
```

---

## 3. Phase-by-Phase Implementation Details

### Phase 0 — Dataset Specification & Source Planning
- **`configs/generation/dataset_scope.yaml`**: Defines the 10 prioritized low-voltage embedded domains (MCUs, sensors, regulators, op-amps, analog filters, comm interfaces, USB/connectors, dev boards, digital logic, 2-layer PCBs), excluded domains (advanced RF, DDR, mains AC, industrial power), and the 7 independent datasets.
- **`configs/licenses/licensing_policy.yaml`**: Defines enforcement rules for `APPROVED`, `APPROVED_WITH_CONDITIONS`, `RESEARCH_ONLY`, `REVIEW_REQUIRED`, and `REJECTED`.
- **`configs/sources/source_registry.json`**: Registers 12 sources (`open_schematics`, `kicad_netlist`, `kicad_libraries`, `lcsc_components`, `schgen`, `pcb_schema_gen`, `pcbworld`, `masala_chai`, `pcb_bench`, `si7li_ltspice`, `tscircuit_routing`, `local_golden_kicad`) with URLs, licenses, permissions, and import counters.

### Phase 1 — Infrastructure & Storage
- **Database (`database/models/entities.py`, `database/models/base.py`)**: SQLAlchemy 2.0 ORM with 8 tables: `sources`, `artifacts`, `projects`, `components`, `synthetic_records`, `fault_repairs`, `annotations`, and `dataset_manifests`. Configured for SQLite initially (`database/pcb_data_engine.db`) and compatible with PostgreSQL.
- **Immutable Artifact Store (`src/storage.py`)**: Computes SHA-256 hashes for all imported files, deduplicates identical binaries, and stores immutable copies under `data/artifacts/<category>/<sha_prefix>/` without ever mutating originals.

### Phase 2 — Automated Data Source Collection
- **License Gating (`src/ingestion/license_gate.py`)**: Blocks `REVIEW_REQUIRED` (e.g., `lcsc_components`) and `REJECTED` sources from ingestion or downstream reuse.
- **10 Independent Adapters (`src/source_adapters/`)**:
  - `openschematics_adapter.py`, `kicad_netlist_adapter.py`, `schgen_adapter.py`, `pcbworld_adapter.py`, `pcb_bench_adapter.py`, `masala_chai_adapter.py`, `si7li_adapter.py`, `tscircuit_adapter.py`, `kicad_library_adapter.py`, `lcsc_adapter.py`.
  - Each inherits `BaseSourceAdapter` (`src/source_adapters/base.py`) supporting connection checks, env-var authentication, metadata retrieval, local/HuggingFace acquisition, archive extraction, SHA-256 tracking, duplicate avoidance, checkpoint resume (`data/staging/checkpoints/`), and structured `ImportSummary` output.

### Phase 3 — Component & Datasheet Collection
- **Pin-Role Ontology (`src/component_registry/ontology.py`)**: 27 standardized pin roles (`power_in`, `power_out`, `ground`, `analog_input`, `i2c_sda`, `i2c_scl`, `uart_tx`, `uart_rx`, `enable`, `reset`, `usb_dp`, etc.).
- **Golden Component Library (`src/component_registry/golden_library.py`)**: 60 verified components across all 15 prioritized categories (resistors, capacitors, inductors, diodes, LEDs, MOSFETs, BJTs, LDOs, switching regulators, op-amps, MCUs, sensor ICs, USB connectors, ESD protection, pin headers) with MPNs, KiCad 10 symbol/footprint references, and pin-to-pad mappings.
- **Datasheet Extractor (`src/datasheet_extraction/extractor.py`)**: Uses `pypdf` to extract voltage ranges, decoupling guidance, pin tables, and package mentions with exact page numbers, storing the original PDF as an immutable artifact and explicitly listing `unverified_fields` rather than guessing.

### Phase 4 — KiCad Project Extraction
- **7 Separate Parsers (`src/parsers/`)**:
  - `schematic_parser.py` (`.kicad_sch` via `kiutils`)
  - `pcb_parser.py` (`.kicad_pcb` via `kiutils`, normalizing all coordinates to millimetres)
  - `symbol_lib_parser.py` (`.kicad_sym`)
  - `footprint_lib_parser.py` (`.kicad_mod`)
  - `project_parser.py` (`.kicad_pro`, `.kicad_dru`)
  - `netlist_parser.py` (`.net` S-expressions)
  - `bom_parser.py` (`.csv`, `.xml`)
- **Unified Extractor (`src/parsers/kicad_extractor.py`)**: Aggregates all parsed data and board/project metadata into `ExtractedKicadProject`.

### Phase 5 — CircuitIR & Normalization
- **Canonical Schemas (`src/circuit_ir/schemas.py`)**: Defines all 13 core Pydantic entities: `ProjectIR`, `CircuitSpec`, `ComponentIR`, `PinIR`, `NetIR`, `ConnectionIR`, `FootprintIR`, `BoardIR`, `LayerIR`, `TrackIR`, `ViaIR`, `DesignRulesIR`, and `ValidationIR`.
- **Normalizers (`src/normalization/`)**: Maps component values/MPNs to canonical IDs while preserving original identifiers, builds `Component -> Pin -> Net -> Pin -> Component` connections, and normalizes board geometry to mm.

### Phase 6 — Deterministic Verification Engine
- **Graph Engine (`src/graph_engine/bipartite.py`)**: Builds NetworkX component-net bipartite graphs; checks floating pins, missing required power/ground/enable/reset connections, power-role incompatibilities, unexpected power/ground shorts, and graph isomorphism (`nx.is_isomorphic`).
- **KiCad CLI Integration (`src/validation/kicad_cli.py`)**: Invokes `C:/Program Files/KiCad/10.0/bin/kicad-cli.exe` (`sch erc --format json` and `pcb drc --format json`) and parses violation counts, severities, and categories.
- **SPICE Runner (`src/validation/spice_runner.py`)**: Invokes `ngspice` in batch mode when available; honestly reports `UNCHECKED` if `ngspice` is not on `PATH`.
- **Multi-Status Verifier (`src/validation/verifier.py`)**: Populates independent `ValidationIR` fields (`file_valid`, `parser_valid`, `components_verified`, `connectivity_verified`, `erc_pass`, `drc_pass`, `simulation_pass`, `routing_complete`) without masking missing checks.
- **SKiDL Conversion (`src/skidl_conversion/converter.py`)**: Converts `ProjectIR` into reproducible SKiDL Python scripts.

### Phase 7 — Synthetic Dataset Generation
- **7 Deterministic Generators (`src/synthetic_generation/generators.py`)**:
  1. `generate_voltage_regulator`
  2. `generate_opamp_circuit`
  3. `generate_analog_filter` (with exact $f_c = \frac{1}{2\pi R C}$ calculation)
  4. `generate_sensor_breakout`
  5. `generate_mcu_module`
  6. `generate_power_supply_block`
  7. `generate_comm_interface`
- Every generator resolves components against verified `ComponentRecord`s, outputs `ProjectIR` + SKiDL, and runs `ProjectVerifier`.

### Phase 8 — Fault & Repair Dataset Construction
- **Fault Injector & Repair Builder (`src/fault_injection/injector.py`)**: Supports all 8 fault categories (`missing_required_connection`, `floating_enable_pin`, `missing_decoupling_cap`, `incorrect_pin_assignment`, `incorrect_net_connection`, `invalid_footprint_mapping`, `power_connectivity_error`, `component_selection_incompatibility`). Generates broken SKiDL, captures faulted validation reports, and verifies repaired circuits via `ProjectVerifier` and graph isomorphism.

### Phase 9 — Dataset Annotation & Enrichment
- **Grounded Annotator (`src/annotation/annotator.py`)**: Produces structured requirements, natural-language prompts preserving exact component values/MPNs, and auditable engineering explanations with `AnnotationRecord` provenance.

### Phase 10 — Deduplication, Partitioning & Export
- **Deduplication (`src/deduplication/dedup.py`)**: SHA-256 file hashes, netlist fingerprints, graph fingerprints, component topology Jaccard similarity, and prompt deduplication. Groups duplicates under a canonical record while retaining all source records.
- **Grouped Partitioning (`src/partitioning/splitter.py`)**: Deterministic 80/10/10 `train`/`validation`/`test` split grouped by `family_id`, plus a sealed `evaluation` split, with cross-partition leakage detection.
- **7 Independent Dataset Exports (`src/export/exporter.py`, `src/manifests/manifest_gen.py`)**: Exports JSONL, Parquet, and SHA-256 manifests for:
  1. `component_intelligence` (`data/datasets/components/`)
  2. `schematic_and_circuit` (`data/datasets/schematics/`)
  3. `pcb_layout_and_routing` (`data/datasets/pcb_layout/`)
  4. `analog_and_spice` (`data/datasets/analog/`)
  5. `error_and_repair` (`data/datasets/repair/`)
  6. `natural_language_annotations` (`data/datasets/annotations/`)
  7. `evaluation_collection` (`data/datasets/evaluation/`)

### Phase 11 — Automated Testing, E2E Demo & Quality Reports
- **E2E Demo (`scripts/run_e2e_demo.py`)**: Successfully executed end-to-end (60 golden components, 3 source types ingested, KiCad CLI ERC `PASS` & DRC `FAIL` on minimal test PCB, 7 synthetic circuits, 1 verified fault/repair, 7 exported datasets, 12 reports).
- **12 Quality Reports (`reports/`)**: `source_ingestion_report.json`, `component_coverage_report.json`, `datasheet_completeness_report.json`, `project_parsing_report.json`, `erc_drc_report.json`, `graph_verification_report.json`, `synthetic_generation_report.json`, `repair_verification_report.json`, `dataset_duplication_report.json`, `licensing_report.json`, `dataset_partition_report.json`, and `overall_dataset_quality_report.json`.
- **Automated Test Suite (`tests/`)**: `11 passed in 22.88s` via `pytest -v`.

---

## 4. How to Run

From `d:\pcb ds\PCB_DATA_ENGINE`:

```powershell
# Run the full end-to-end pipeline demonstration
$env:PYTHONPATH="."; .venv\Scripts\python.exe scripts/run_e2e_demo.py

# Run the automated test suite
.venv\Scripts\python.exe -m pytest -v

# Use the CLI
.venv\Scripts\python.exe -m src.cli.main --help
```
