# PCB_DATA_ENGINE V2 — External Dataset Integration, Expansion & Inspection Report

**Status:** Complete (No LLM training launched automatically, per policy)  
**Environment:** Windows 11 x64 | Python 3.12.10 | KiCad 10.0.6 (`kicad-cli.exe` + `ngspice.dll`) | CPU-only streaming/batch processing (16 GB RAM, RTX 4060 8 GB VRAM readiness preserved)  
**Test Suite Verification:** `20 passed in 72.56s` (`.\.venv\Scripts\python.exe -m pytest -v`)

---

## 1. Executive Summary

`PCB_DATA_ENGINE` was extended non-destructively (keeping Phases 0–11 operational) across **EX-01 through EX-10**, plus formatted SQLite/dataset table inspection tooling:

- **11 competitor & external sources** registered in `configs/sources/competitor_sources.yaml` with full provenance, upstream/repository licenses, commit revisions, and governance states (`APPROVED`, `APPROVED_WITH_CONDITIONS`, `RESEARCH_ONLY`, `REVIEW_REQUIRED`).
- **3,971 verified unique prompt-to-SKiDL examples** exported into `data/datasets/external/skidl_generation/` (`410` Class A, `3,561` Class B), comprising `3,965` sandbox-verified Abijah examples and `6` connectivity-verified non-duplicate Open-Schematics examples (`57,323` lower-confidence/excess records excluded from the verified training set).
- **Exact Qwen3 BPE sequence filtering** (`unsloth/DeepSeek-R1-0528-Qwen3-8B-bnb-4bit`) enforced without code truncation:
  - **`3,131` verified unique SKiDL examples** fit strictly within `<= 1,536` Qwen3 tokens (`min=146`, `p50=755`, `p95=1,433`, `max=1,536`, `0` over limit) in `skidl_generation_rtx4060_1536`.
  - **`840` verified unique longer SKiDL examples** preserved untruncated in `skidl_generation_long_context`.
- **Independent collections cleanly separated by modality and license:**
  - JSON netlists (`3,965` accepted / `57,329` rejected), Component Tool-Use (`285` contract-verified), SchGen Python KiCad Schematic API (`8,220` valid API / `1,727` canonical unique / `6,493` duplicates / `200` rejected), Analog/SPICE (`48,511` non-duplicate accepted / `7,276` duplicates rejected), PCB Routing (`345`), Routing Vision sample (`50`), Open-Schematics (`104` accepted in external dataset; `98` core projects synced), PCBSchemaGen_v2 benchmarks (`227` isolated dev/sealed tasks), and **Component Intelligence DB expanded from `60` to `952` entries** (`+892` KG entries).
- **Zero data or split leakage:** `cross_partition_leakage = 0` across all `4,262` core DB projects (`3,444` families) and `68,411` `external_lineage` rows; `0` prompt overlap with sealed benchmarks.
- **Database & dataset table inspection added:** Installed `tabulate==0.10.0`, `sqlite-web==0.8.2`, and explicitly declared `rich>=14.0` in `pyproject.toml`, adding `db-summary`, `db-table`, `db-query`, `dataset-view`, and `db-web` CLI commands plus `reports/database_overview.html` and `reports/database_overview.md`.

---

## 2. Source Registry & License Governance (EX-01 & EX-02)

| `source_id` | Source | Status | License / Terms | Acquired / Processed Summary |
| :--- | :--- | :--- | :--- | :--- |
| `abijah_netlist_sft` | `AbijahKaj/kicad-netlist-sft-dataset` | `APPROVED` | `Apache-2.0` | 263.57 MiB parquet (`100,179` raw rows); `3,965` Class A/B SKiDL accepted + `285` tool-use |
| `schgen` | `microsoft/SchGen_dataset` | `APPROVED` | `MIT` | `8,420` raw JSONL rows -> `8,220` API valid (`200` rejected) -> `1,727` canonical unique (`6,493` dups) |
| `open_schematics_external` | `bshada/open-schematics` | `APPROVED_WITH_CONDITIONS` | `CC-BY-4.0` / Mixed Open Hardware | Selective scan (`9,350` rows, avoided 317 GB); `3,139` candidates -> `2,276` Abijah overlap + `5` netlist dups skipped, `754` parse failed -> `104` accepted (`6` connectivity-verified Class A) |
| `pcb_schemagen_v2` | `HZou9/PCBSchemaGen_v2` | `APPROVED_WITH_CONDITIONS` | `MIT` data / `PolyForm-NC-1.0.0` code | `227` isolated eval tasks (`62` PCBBench + `165` OSE-165), KG enriched `+892` components |
| `si7li_analog` | `Si7li/ltspice-spice-circuits` | `APPROVED` | `MIT` | `53,000` train + `2,790` test raw (`55,787` parsed, `3` parse failed); `48,511` non-dup (`7,276` dups); `838` ngspice simulated |
| `masala_chai_status` | `Masala-CHAI` | `RESEARCH_ONLY` | `MIT` code / Textbook images blocked | Confirmed full 7,500 corpus unreleased; `0` textbook images ingested |
| `pcbench_routing` | `PCBench` | `APPROVED_WITH_CONDITIONS` | `MIT` repo / Per-board open licenses | `300` boards parsed (`0` errors) into `pcb_routing` |
| `pcbworld_external` | `PCBWorld` | `APPROVED_WITH_CONDITIONS` | `BSD-3-Clause` (GPLv3 excluded) | `8` configs + `37` fixtures (`45` items) merged into `pcb_routing` (`345` total) |
| `pcb_bench_qa` | `PCB-Bench` | `REVIEW_REQUIRED` | Unspecified (`No LICENSE` file; OSHWHub) | **Blocked by `LicenseGateError`** (`0` records imported; `license_audit.json` saved) |
| `tscircuit_z01` | `tscircuit/zero-obstacle-high-density-z01` | `APPROVED_WITH_CONDITIONS` | `MIT` | Deferred 13.7 GB bulk download; `40` train + `10` test stratified streaming sample (`50` total) |
| `circuitlm_reference` | `CircuitLM` | `RESEARCH_ONLY` | `MIT` | `39` reference files archived; excluded from training |

---

## 3. Verified Additions vs. Rejections Across Collections (EX-03 .. EX-10)

### 3.1 External Collections (`data/datasets/external/` & `manifests/external/`)

| Collection (`dataset_id`) | Evaluated Input | Added / Accepted | Rejected / Excluded | Partition Breakdown |
| :--- | ---: | ---: | ---: | :--- |
| `external_skidl_generation` | 61,294 (of 100,179 Abijah + OSCH) | **3,971** (`3,131` <= 1536 Qwen3 tokens, `840` long context) | 57,323 (Class C / unverified / excess) | `train: 3,191`, `validation: 422`, `test: 358` |
| `external_netlist_json` | 61,294 | **3,965** (`599` netlist-connectivity verified) | 57,329 | `train: 3,187`, `validation: 420`, `test: 358` |
| `external_component_tool_use` | 285 | **285** (contract verified) | 0 | `all: 285` |
| `external_schematic_api_generation` | 8,420 (8,220 valid) | **1,727** (canonical unique) | 6,493 duplicates (+200 execution failures) | `train: 1,375`, `validation: 194`, `test: 158` |
| `external_open_schematics` | 3,139 candidates | **104** (JSONL/Parquet; `98` synced to DB) | 2,276 Abijah repo overlaps + 5 netlist dups + 754 parse errors | `train: 104` (external); `train: 72 / val: 10 / test: 16` (DB projects) |
| `external_analog_spice` | 55,790 (`55,787` parsed) | **48,511** (`238` unique `SIMULATION_PASS`, `469` unique `SIMULATION_FAIL`, `4,794` unavailable, `43,010` review) | 7,276 internal duplicates (+3 parse errors) | `train: 46,276`, `test: 2,235` |
| `external_pcb_routing` | 345 (`300` PCBench + `45` PCBWorld) | **345** (`337` board geometry records) | 0 | `all: 345` |
| `external_pcb_routing_vision` | 50 stratified sample | **50** | 0 | `train: 40`, `test: 10` |
| `external_benchmarks_pcb_schemagen` | 227 tasks | **227** | 0 | `dev_benchmark: 73`, `sealed_evaluation: 154` |

### 3.2 Synchronized Core Collections (`data/datasets/` & `reports/overall_dataset_quality_report.json`)

| Core Dataset | Total Rows | Accepted | Rejected | Notes |
| :--- | ---: | ---: | ---: | :--- |
| `component_intelligence` | **952** | 952 | 0 | Expanded from `60` golden parts via `PCBSchemaGen_v2` KG (`924` VERIFIED, `28` NEEDS_REVIEW) |
| `schematic_and_circuit` | **4,256** | 4,159 | 97 | `train: 3,321`, `validation: 447`, `test: 391` |
| `natural_language_annotations` | **4,171** | 4,079 | 92 | Includes `3,965` preserved Abijah SFT prompts + grounded annotations |
| `analog_and_spice` | **97** | 97 | 0 | Core synthetic + local analog circuits |
| `pcb_layout_and_routing` | **1** | 1 | 0 | Core layout record (external routing kept separate) |
| `error_and_repair` | **3** | 3 | 0 | Core fault-injection & repair pairs |
| `evaluation_collection` | **6** | 6 | 0 | `evaluation: 6` (isolated from training splits) |

### 3.3 Exact Qwen3 BPE Token Distributions (`reports/token_length_distribution_report.json`)

| Collection | Count | Min | P50 | P95 | Max | `<= 1536` | `> 1536` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `skidl_generation` | 3,971 | 146 | 933 | 2,168 | 15,169 | 3,131 | 840 |
| `skidl_generation_rtx4060_1536` | **3,131** | 146 | 755 | 1,433 | **1,536** | **3,131** | **0** |
| `netlist_json` | 3,965 | 133 | 1,719 | 4,652 | 29,204 | 1,759 | 2,206 |
| `schematic_api_generation` | 1,727 | 1,356 | 2,157 | 4,783 | 12,501 | 127 | 1,600 |
| `component_tool_use` | 285 | 128 | 3,274 | 4,331 | 5,334 | 12 | 273 |

---

## 4. Deduplication, Partition Isolation & Verifier Comparison (EX-06 & EX-09)

From `reports/cross_source_dedup_report.json` and `reports/overall_dataset_quality_report.json`:
- **Lineage records tracked:** `68,411` (`15,674` unique canonical records, `52,737` duplicate records preserved with canonical links).
- **Pre-ingestion duplicate prevention:** `2,276` Abijah repository overlaps and `5` netlist overlaps filtered before ingesting Open-Schematics; `7,276` Si7li internal duplicates flagged.
- **Post-dedup residual cross-source overlap:** `0` across Abijah vs. Open-Schematics, Abijah vs. Si7li, SchGen vs. Open-Schematics, PCBWorld vs. PCBench, Existing PCB_DATA_ENGINE vs. External, and **0 prompt overlaps with `PCBSchemaGen_v2` benchmarks**.
- **Cross-partition leakage:** **`0`** across both external lineage and SQLite `projects` (`PartitionManager.partition_all()` enforces both family-level and `graph_fingerprint` grouping).
- **PCBSchemaGen_v2 Side-by-Side Verifier Audit:** `reports/verifier_comparison_report.json` compared native NetworkX verification vs. `PCBSchemaGen_v2` (`L1/L1b/L2/L3/L4`) on `7` circuits (`5` full agreements; `2` additional L1b/L2 role/template findings flagged cleanly without replacing native verifiers).

---

## 5. Formatted Database & Dataset Table Viewer Guide

Installed packages in `.venv` (`pyproject.toml`): `rich==15.0.0` (`rich>=14.0`), `tabulate==0.10.0` (`tabulate>=0.9.0`), `sqlite-web==0.8.2` (`sqlite-web>=0.8.0`).

### CLI Commands (`D:\pcb ds\PCB_DATA_ENGINE\.venv\Scripts\python.exe -m src.cli.main ...`)
- **Full formatted DB & dataset dashboard (Terminal / HTML / Markdown):**
  ```powershell
  .\.venv\Scripts\python.exe -m src.cli.main db-summary
  .\.venv\Scripts\python.exe -m src.cli.main db-summary --save-html reports\database_overview.html --save-markdown reports\database_overview.md
  ```
- **Inspect any SQLite table (`sources`, `projects`, `components`, `external_lineage`, `annotations`, `dataset_manifests`, `artifacts`, `fault_repairs`, `synthetic_records`):**
  ```powershell
  .\.venv\Scripts\python.exe -m src.cli.main db-table projects --limit 25 --columns "project_id,source_id,partition_split,component_count,net_count"
  ```
- **Run any read-only SQL `SELECT` query as a formatted table (`--format rich|markdown|grid|csv|json`):**
  ```powershell
  .\.venv\Scripts\python.exe -m src.cli.main db-query "SELECT target_dataset, COUNT(*) AS rows FROM external_lineage GROUP BY target_dataset"
  ```
- **Stream-inspect any Parquet or JSONL dataset (`skidl_rtx4060`, `skidl`, `netlist_json`, `schgen`, `tool_use`, `analog_spice`, `routing`, `routing_vision`, `open_schematics`, `pcbbench`, `ose165`, `components`, `schematics`):**
  ```powershell
  .\.venv\Scripts\python.exe -m src.cli.main dataset-view skidl_rtx4060 --limit 10 --columns "sample_id,quality_class,partition_split,qwen3_tokens,repo_identity"
  ```
- **Interactive Web Browser UI (Read-Only `sqlite-web`):**
  ```powershell
  .\.venv\Scripts\python.exe -m src.cli.main db-web --port 8080 --readonly --browser
  ```

### Static Visual Snapshots Already Generated
- Formatted HTML Dashboard: `reports/database_overview.html`
- Formatted Markdown Tables: `reports/database_overview.md`

---

## 6. Verification & Resumability

- **Automated Tests (`pytest`):** `20 passed in 72.56s` (`.\.venv\Scripts\python.exe -m pytest -v`) covering Phases 0–11 regressions plus `competitor_sources.yaml` licensing/gating, all 10 external adapters, isolated SKiDL sandbox, SchGen runtime, KiCad `ngspice.dll` execution, `PCBSchemaGen_v2` comparison, cross-source deduplication, cross-family shared-fingerprint leak prevention, and read-only SQLite/Parquet viewer safety.
- **CLI Sanity Check:** `.\.venv\Scripts\python.exe -m src.cli.main --help` passes with exit code `0`.
- **Resumable Execution:** Full pipeline in `scripts/run_external_expansion.py` (`--skip-acquisition`, `--post-process-only`) preserves download checkpoints and immutable raw archives under `data/raw/external/`.
- **Hardware & Training Safety:** GPU left idle during dataset work; Ollama models and `PCB_LLM_TRAINING_ENGINE` left untouched; no LLM training run started automatically.
