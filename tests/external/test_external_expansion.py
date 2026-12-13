"""Automated test suite for PCB_DATA_ENGINE V2 External Expansion (EX-01..EX-10)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.cli.viewer import (
    inspect_dataset_file,
    query_sqlite_table,
    render_database_overview,
    run_readonly_sql,
)
from src.deduplication.cross_source import CrossSourceDeduplicator
from src.external_pipelines.kicad_symbol_catalog import KicadSymbolCatalog
from src.external_pipelines.schgen_runtime import execute_schgen_in_memory, inspect_schgen_ast
from src.external_pipelines.skidl_sandbox import SandboxedSkidlExecutor, inspect_skidl_ast
from src.ingestion.competitor_registry import load_competitor_registry, sync_competitor_sources
from src.ingestion.license_gate import LicenseGate, LicenseGateError
from src.ingestion.pipeline import ADAPTER_REGISTRY, IngestionManager
from src.partitioning.splitter import PartitionManager, assign_split_for_family
from src.synthetic_generation.base import SyntheticPipeline
from src.synthetic_generation.generators import generate_voltage_regulator
from src.validation.pcb_schemagen_verifier import PcbSchemaGenVerifierAdapter, project_ir_to_schemagen_snapshot
from src.validation.spice_runner import SpiceRunner


def test_competitor_registry_schema_and_sync(temp_engine):
    cfg, repo = temp_engine
    yaml_path = cfg.configs_dir / "sources" / "competitor_sources.yaml"
    reg = load_competitor_registry(yaml_path)
    assert len(reg.sources) == 11
    entries = sync_competitor_sources(yaml_path, repo)
    assert len(entries) == 11
    # Verify license gate blocks REVIEW_REQUIRED (pcb_bench_qa) and restricts RESEARCH_ONLY from training
    gate = LicenseGate(cfg.load_licensing_policy())
    pcb_bench = repo.get_source("pcb_bench_qa")
    masala = repo.get_source("masala_chai_status")
    abijah = repo.get_source("abijah_netlist_sft")
    assert pcb_bench is not None and not gate.can_ingest(pcb_bench)
    assert masala is not None and not gate.can_use_for_unrestricted_training(masala)
    assert abijah is not None and gate.can_use_for_unrestricted_training(abijah)
    with pytest.raises(LicenseGateError):
        IngestionManager(cfg, repo).ingest("pcb_bench_qa")


def test_all_required_external_adapters_registered():
    required = {
        "abijah_netlist_sft",
        "schgen_dataset",
        "open_schematics_external",
        "pcb_schemagen_v2",
        "si7li_analog",
        "pcbench_routing",
        "pcbworld_external",
        "pcb_bench_qa",
        "tscircuit_z01",
        "masala_chai_status",
    }
    assert required.issubset(set(ADAPTER_REGISTRY.keys()))


def test_skidl_sandbox_blocks_unsafe_code_and_executes_valid_circuit(temp_engine):
    cfg, _ = temp_engine
    unsafe = "import os\nos.system('echo pwn')\n"
    ast_res = inspect_skidl_ast(unsafe)
    assert ast_res["syntax_ok"] is True
    assert ast_res["safe"] is False

    eval_unsafe = "from skidl import *\neval('1+1')\n"
    assert inspect_skidl_ast(eval_unsafe)["safe"] is False

    safe_code = """from skidl import *
vcc = Net("VCC")
gnd = Net("GND")
r1 = Part("Device", "R", ref="R1", value="10K")
r1[1] += vcc
r1[2] += gnd
generate_netlist()
"""
    with SandboxedSkidlExecutor(cfg.kicad_symbol_dir, timeout_seconds=10.0) as sbx:
        blocked = sbx.execute(unsafe)
        assert blocked["ok"] is False
        res = sbx.execute(safe_code)
        assert res["ok"] is True
        assert len(res["parts"]) == 1
        assert res["parts"][0]["ref"] == "R1"
        assert len(res["nets"]) == 2


def test_schgen_runtime_validates_api_and_generates_kicad_sch(temp_engine, tmp_path: Path):
    cfg, _ = temp_engine
    catalog = KicadSymbolCatalog(Path(cfg.kicad_symbol_dir), Path(cfg.kicad_footprint_dir))
    code = """import os
PROJECT_PATH = os.environ['PROJECT_PATH']
from modules.kicad_sch_interface import *
add_schematic_symbol(symbol_lib="Device", symbol_name="R", pos_x=100.0, pos_y=100.0, reference="R1", value="10K")
add_label(label_pos=[120.0, 100.0], label_text="VIN", label_ref="VIN_0", label_type="input")
connect_pins("VIN_0", "1", "R1", "1")
write_out_all_wires()
"""
    sch_path = tmp_path / "schgen_test.kicad_sch"
    res = execute_schgen_in_memory(code, catalog, sch_out_path=sch_path)
    assert res["valid"] is True
    assert res["kiutils_valid"] is True
    assert res["symbol_count"] == 1
    assert res["spatial_violations"] == []
    assert sch_path.exists()


def test_ngspice_dll_execution_and_classification(temp_engine, tmp_path: Path):
    cfg, _ = temp_engine
    runner = SpiceRunner(cfg.ngspice_path, cfg.ngspice_dll_path)
    if not runner.is_available():
        pytest.skip("KiCad ngspice.dll not present on host")
    cir_ok = tmp_path / "valid_rc.cir"
    cir_ok.write_text("* RC\nV1 in 0 5\nR1 in out 1k\nC1 out 0 100n\n.op\n.end\n", encoding="utf-8")
    res_ok = runner.run_netlist(cir_ok, tmp_path / "ok.log")
    assert res_ok["status"] == "PASS"
    assert res_ok["classification"] == "SIMULATION_PASS"

    cir_bad = tmp_path / "bad.cir"
    cir_bad.write_text("* Bad\nX1 a b MISSING_SUBCKT\n.op\n.end\n", encoding="utf-8")
    res_bad = runner.run_netlist(cir_bad, tmp_path / "bad.log")
    assert res_bad["status"] == "FAIL"
    assert res_bad["classification"] in {"SIMULATION_FAIL", "REQUIRES_REVIEW"}


def test_pcb_schemagen_verifier_snapshot_and_native_comparison(temp_engine):
    cfg, repo = temp_engine
    syn = SyntheticPipeline(cfg, repo)
    ir, _ = generate_voltage_regulator(syn, seed=42)
    snap = project_ir_to_schemagen_snapshot(ir)
    assert len(snap["components"]) == len(ir.components)
    real_repo = Path(__file__).resolve().parent.parent.parent / "data" / "raw" / "external" / "pcb_schemagen" / "repo"
    adapter = PcbSchemaGenVerifierAdapter(real_repo)
    if adapter.is_available():
        comp = adapter.compare_with_native(ir)
        assert comp["native_networkx"]["passed"] is True
        assert comp["pcb_schemagen_v2"]["available"] is True


def test_cross_source_deduplicator_runs_cleanly_on_empty_external(temp_engine):
    cfg, repo = temp_engine
    rep = CrossSourceDeduplicator(cfg, repo).run()
    assert rep["cross_partition_leakage_count"] == 0
    assert "abijah_vs_open_schematics" in rep["cross_source_overlaps"]


def test_partition_manager_prevents_leakage_across_different_families_with_same_graph_fp(temp_engine):
    _, repo = temp_engine
    fam_a = "fam_alpha_distinct_1"
    raw_a = assign_split_for_family(fam_a)
    fam_b = next(f"fam_beta_{i}" for i in range(100) if assign_split_for_family(f"fam_beta_{i}") != raw_a)
    shared_graph = "deadbeef" * 8
    repo.bulk_upsert_projects([
        {
            "project_id": "p_fam_1",
            "project_name": "Board 1",
            "family_id": fam_a,
            "source_id": "synthetic_internal",
            "graph_fingerprint": shared_graph,
            "is_canonical": True,
            "canonical_project_id": "p_fam_1",
        },
        {
            "project_id": "p_fam_2",
            "project_name": "Board 2",
            "family_id": fam_b,
            "source_id": "synthetic_internal",
            "graph_fingerprint": shared_graph,
            "is_canonical": False,
            "canonical_project_id": "p_fam_1",
        },
    ])
    res = PartitionManager(repo).partition_all()
    assert res["cross_partition_leakage_count"] == 0
    assert res["leakage_details"] == {}
    p1 = next(p for p in repo.list_projects() if p.project_id == "p_fam_1")
    p2 = next(p for p in repo.list_projects() if p.project_id == "p_fam_2")
    assert p1.partition_split == p2.partition_split == raw_a


def test_formatted_database_and_dataset_viewer(temp_engine, tmp_path: Path):
    cfg, repo = temp_engine
    syn = SyntheticPipeline(cfg, repo)
    ir, _ = generate_voltage_regulator(syn, seed=7)
    assert ir.project_id
    html_out = tmp_path / "db.html"
    md_out = tmp_path / "db.md"

    text = render_database_overview(cfg, fmt="markdown", save_html=html_out, save_markdown=md_out)
    assert "SQLite Database Tables" in text
    assert html_out.exists()
    assert md_out.exists()

    tbl_md = query_sqlite_table(cfg, "sources", limit=5, fmt="markdown")
    assert "Table: sources" in tbl_md
    with pytest.raises(ValueError):
        query_sqlite_table(cfg, "nonexistent_table_xyz")

    sql_json = json.loads(run_readonly_sql(cfg, "SELECT COUNT(*) AS cnt FROM components", fmt="json"))
    assert sql_json[0]["cnt"] >= 1
    with pytest.raises(ValueError):
        run_readonly_sql(cfg, "DELETE FROM components")

    sample_jsonl = tmp_path / "sample.jsonl"
    sample_jsonl.write_text('{"id": "r1", "val": 42}\n{"id": "r2", "val": 99}\n', encoding="utf-8")
    ds_md = inspect_dataset_file(cfg, str(sample_jsonl), limit=1, fmt="markdown")
    assert "sample.jsonl" in ds_md and "r1" in ds_md and "r2" not in ds_md
