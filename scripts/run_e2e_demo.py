"""Phase 11.1 End-to-End Pipeline Demonstration Script."""

from __future__ import annotations

import json
from pathlib import Path

from database.models.base import get_session_factory, init_db
from database.repositories.registry_repo import RegistryRepository
from src.annotation.annotator import CircuitAnnotator
from src.component_registry.registry import ComponentRegistryService
from src.config import EngineConfig
from src.datasheet_extraction.extractor import DatasheetExtractor
from src.deduplication.dedup import DeduplicationEngine
from src.export.exporter import DatasetExporter
from src.fault_injection.injector import FaultRepairBuilder
from src.ingestion.pipeline import IngestionManager
from src.manifests.reports import generate_all_reports
from src.normalization.normalizer import CircuitNormalizer
from src.parsers.kicad_extractor import extract_kicad_project
from src.partitioning.splitter import PartitionManager
from src.skidl_conversion.converter import project_ir_to_skidl
from src.storage import ArtifactStore
from src.synthetic_generation.base import SyntheticPipeline
from src.synthetic_generation.generators import (
    generate_analog_filter,
    generate_comm_interface,
    generate_mcu_module,
    generate_opamp_circuit,
    generate_power_supply_block,
    generate_sensor_breakout,
    generate_voltage_regulator,
)
from src.validation.verifier import ProjectVerifier


def _create_sample_kicad_project(proj_dir: Path) -> tuple[Path, Path, Path]:
    """Create a valid minimal KiCad 10 project (pro, sch, pcb, net, bom) for E2E verification."""
    proj_dir.mkdir(parents=True, exist_ok=True)
    pro_path = proj_dir / "sample_ldo_board.kicad_pro"
    sch_path = proj_dir / "sample_ldo_board.kicad_sch"
    pcb_path = proj_dir / "sample_ldo_board.kicad_pcb"
    net_path = proj_dir / "sample_ldo_board.net"
    bom_path = proj_dir / "sample_ldo_board_bom.csv"

    pro_path.write_text(json.dumps({"meta": {"filename": "sample_ldo_board.kicad_pro", "version": 1}}), encoding="utf-8")

    sch_path.write_text(
        """(kicad_sch (version 20231120) (generator "eeschema") (generator_version "8.0")
  (uuid "11111111-1111-4111-8111-111111111111")
  (paper "A4")
  (lib_symbols
    (symbol "Device:R" (pin_numbers hide) (pin_names (offset 0)) (in_bom yes) (on_board yes)
      (property "Reference" "R" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
      (property "Value" "R" (at 0 0 90) (effects (font (size 1.27 1.27))))
      (symbol "R_0_1"
        (rectangle (start -1.016 -2.54) (end 1.016 2.54) (stroke (width 0.254) (type default)) (fill (type none)))
      )
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
      )
    )
  )
  (symbol (lib_id "Device:R") (at 100 100 0) (unit 1) (in_bom yes) (on_board yes) (dnp no)
    (uuid "22222222-2222-4222-8222-222222222222")
    (property "Reference" "R1" (at 102 100 0) (effects (font (size 1.27 1.27))))
    (property "Value" "10k" (at 102 102 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 100 100 0) (effects (font (size 1.27 1.27)) hide))
    (pin "1" (uuid "33333333-3333-4333-8333-333333333331"))
    (pin "2" (uuid "33333333-3333-4333-8333-333333333332"))
  )
  (symbol (lib_id "Device:R") (at 120 100 0) (unit 1) (in_bom yes) (on_board yes) (dnp no)
    (uuid "44444444-4444-4444-8444-444444444444")
    (property "Reference" "R2" (at 122 100 0) (effects (font (size 1.27 1.27))))
    (property "Value" "10k" (at 122 102 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 120 100 0) (effects (font (size 1.27 1.27)) hide))
    (pin "1" (uuid "55555555-5555-4555-8555-555555555551"))
    (pin "2" (uuid "55555555-5555-4555-8555-555555555552"))
  )
  (wire (pts (xy 100 96.19) (xy 120 96.19)) (stroke (width 0) (type default)) (uuid "66666666-6666-4666-8666-666666666661"))
  (wire (pts (xy 100 103.81) (xy 120 103.81)) (stroke (width 0) (type default)) (uuid "66666666-6666-4666-8666-666666666662"))
)
""",
        encoding="utf-8",
    )

    pcb_path.write_text(
        """(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    (31 "B.Cu" signal)
    (44 "Edge.Cuts" user)
  )
  (setup (pad_to_mask_clearance 0.05))
  (net 0 "")
  (net 1 "VCC_3V3")
  (net 2 "GND")
  (gr_line (start 100 100) (end 140 100) (stroke (width 0.1) (type default)) (layer "Edge.Cuts") (uuid "aaaa0001-0000-4000-8000-000000000001"))
  (gr_line (start 140 100) (end 140 130) (stroke (width 0.1) (type default)) (layer "Edge.Cuts") (uuid "aaaa0001-0000-4000-8000-000000000002"))
  (gr_line (start 140 130) (end 100 130) (stroke (width 0.1) (type default)) (layer "Edge.Cuts") (uuid "aaaa0001-0000-4000-8000-000000000003"))
  (gr_line (start 100 130) (end 100 100) (stroke (width 0.1) (type default)) (layer "Edge.Cuts") (uuid "aaaa0001-0000-4000-8000-000000000004"))
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "bbbb0001-0000-4000-8000-000000000001") (at 110 115)
    (property "Reference" "R1" (at 0 -1.43 0) (layer "F.SilkS") (uuid "bbbb0002-0000-4000-8000-000000000001"))
    (property "Value" "10k" (at 0 1.43 0) (layer "F.Fab") (uuid "bbbb0003-0000-4000-8000-000000000001"))
    (pad "1" smd roundrect (at -0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (net 1 "VCC_3V3"))
    (pad "2" smd roundrect (at 0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (net 2 "GND"))
  )
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "cccc0001-0000-4000-8000-000000000001") (at 125 115)
    (property "Reference" "R2" (at 0 -1.43 0) (layer "F.SilkS") (uuid "cccc0002-0000-4000-8000-000000000001"))
    (property "Value" "10k" (at 0 1.43 0) (layer "F.Fab") (uuid "cccc0003-0000-4000-8000-000000000001"))
    (pad "1" smd roundrect (at -0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (net 1 "VCC_3V3"))
    (pad "2" smd roundrect (at 0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (net 2 "GND"))
  )
  (segment (start 109.175 115) (end 124.175 115) (width 0.25) (layer "F.Cu") (net 1) (uuid "dddd0001-0000-4000-8000-000000000001"))
  (segment (start 110.825 115) (end 125.825 115) (width 0.25) (layer "B.Cu") (net 2) (uuid "dddd0002-0000-4000-8000-000000000002"))
)
""",
        encoding="utf-8",
    )

    net_path.write_text(
        """(export (version "E")
  (components
    (comp (ref "R1") (value "10k"))
    (comp (ref "R2") (value "10k"))
  )
  (nets
    (net (code "1") (name "VCC_3V3")
      (node (ref "R1") (pin "1"))
      (node (ref "R2") (pin "1"))
    )
    (net (code "2") (name "GND")
      (node (ref "R1") (pin "2"))
      (node (ref "R2") (pin "2"))
    )
  )
)
""",
        encoding="utf-8",
    )

    bom_path.write_text("Reference,Value,Footprint\nR1,10k,Resistor_SMD:R_0603_1608Metric\nR2,10k,Resistor_SMD:R_0603_1608Metric\n", encoding="utf-8")
    return pro_path, sch_path, pcb_path


def run_demo() -> dict[str, object]:
    cfg = EngineConfig()
    cfg.ensure_directories()
    engine = init_db(cfg.database_url)
    session = get_session_factory(engine)()
    repo = RegistryRepository(session)

    # Phase 0 & 1: Sync source registry & seed 60 golden components
    repo.sync_sources_from_registry(cfg.load_source_registry())
    comps = ComponentRegistryService(repo).seed_golden_library()

    # Phase 2: Demonstrate 3 source types (KiCad project, HF/JSONL dataset, KiCad library)
    sample_dir = cfg.raw_dir / "open_schematics" / "sample_ldo_board"
    pro_path, sch_path, pcb_path = _create_sample_kicad_project(sample_dir)

    # Create a small local JSONL for kicad_netlist & pcb_bench evaluation
    nl_jsonl = cfg.raw_dir / "kicad_netlist" / "sample_netlists.jsonl"
    nl_jsonl.parent.mkdir(parents=True, exist_ok=True)
    nl_jsonl.write_text(json.dumps({"project": "sample_divider", "nets": ["VIN", "VOUT", "GND"]}) + "\n", encoding="utf-8")

    mgr = IngestionManager(cfg, repo)
    s_kicad = mgr.ingest("open_schematics", local_input=sample_dir)
    s_nl = mgr.ingest("kicad_netlist", local_input=nl_jsonl)
    s_lib = mgr.ingest("kicad_libraries", limit=2)

    # Phase 3: Datasheet extraction (create a minimal valid PDF or skip if none; let's build a minimal 1-page PDF)
    ds_dir = cfg.raw_dir / "datasheets"
    ds_dir.mkdir(parents=True, exist_ok=True)
    ds_pdf = ds_dir / "AMS1117_sample.pdf"
    ds_pdf.write_bytes(
        b"%PDF-1.4\n1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n"
        b"4 0 obj<< /Length 73 >>stream\nBT /F1 12 Tf 72 720 Td (AMS1117 4.75V to 12V SOT-223 10uF decoupling capacitor) Tj ET\nendstream\nendobj\n"
        b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n"
        b"xref\n0 6\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n0000000241 00000 n \n0000000364 00000 n \n"
        b"trailer<< /Size 6 /Root 1 0 R >>\nstartxref\n434\n%%EOF\n"
    )
    ds_extractor = DatasheetExtractor(ArtifactStore(cfg.artifacts_dir, repo), cfg.processed_dir / "component_records")
    ds_data = ds_extractor.extract_from_pdf(ds_pdf, mpn="AMS1117-3.3", metadata={"package": "SOT-223"})

    # Phase 4, 5, 6: Extract, Normalize, Verify original KiCad project + SKiDL reconstruction
    extracted = extract_kicad_project(sample_dir, source_id="open_schematics")
    normalizer = CircuitNormalizer(repo, cfg.processed_dir / "circuit_ir")
    kicad_ir = normalizer.from_extracted_kicad(extracted, project_id="proj_sample_ldo_board", family_id="family_kicad_sample", source_licence="Apache-2.0")
    verifier = ProjectVerifier(cfg, repo)
    kicad_val = verifier.verify_project(kicad_ir, sch_path=sch_path, pcb_path=pcb_path)
    (cfg.processed_dir / "circuit_ir" / f"{kicad_ir.project_id}.json").write_text(kicad_ir.model_dump_json(indent=2), encoding="utf-8")
    repo.upsert_project({
        "project_id": kicad_ir.project_id,
        "project_name": kicad_ir.project_name,
        "family_id": kicad_ir.family_id,
        "source_id": kicad_ir.source_id,
        "original_kicad_version": kicad_ir.original_kicad_version,
        "component_count": len(kicad_ir.components),
        "net_count": len(kicad_ir.nets),
        "layer_count": extracted.layer_count,
        "footprint_count": extracted.footprint_count,
        "track_count": extracted.track_count,
        "via_count": extracted.via_count,
        "board_width_mm": extracted.board_width_mm,
        "board_height_mm": extracted.board_height_mm,
        "parser_status": extracted.parser_status,
        "validation_statuses": kicad_val.model_dump(exclude={"reports"}),
        "circuit_ir_path": (cfg.processed_dir / "circuit_ir" / f"{kicad_ir.project_id}.json").as_posix(),
    })
    project_ir_to_skidl(kicad_ir, cfg.artifacts_dir / "reconstructed_projects" / f"{kicad_ir.project_id}_skidl.py")

    # Evaluation benchmark project (sealed)
    eval_ir = normalizer.from_generic_dict({
        "project_id": "eval_bench_001",
        "project_name": "Evaluation Benchmark Divider",
        "family_id": "evaluation_benchmark",
        "source_id": "pcb_bench",
        "source_licence": "Apache-2.0",
        "spec": {"domain": "analog_filter"},
        "components": [
            {"ref": "R1", "canonical_id": "RES-10K-0603", "mpn": "RC0603FR-0710KL", "value": "10k", "pins": [{"pin_id": "R1.1", "pin_number": "1", "pin_name": "1"}, {"pin_id": "R1.2", "pin_number": "2", "pin_name": "2"}]},
            {"ref": "C1", "canonical_id": "CAP-100N-0603", "mpn": "GRM188R71H104KA93D", "value": "100nF", "pins": [{"pin_id": "C1.1", "pin_number": "1", "pin_name": "1"}, {"pin_id": "C1.2", "pin_number": "2", "pin_name": "2"}]},
        ],
        "nets": [{"net_name": "VIN"}, {"net_name": "VOUT"}, {"net_name": "GND"}],
        "connections": [
            {"connection_id": "c1", "net_id": "net_1", "net_name": "VIN", "from_ref": "R1", "from_pin": "1", "to_ref": "R1", "to_pin": "1"},
            {"connection_id": "c2", "net_id": "net_2", "net_name": "VOUT", "from_ref": "R1", "from_pin": "2", "to_ref": "C1", "to_pin": "1"},
            {"connection_id": "c3", "net_id": "net_3", "net_name": "GND", "from_ref": "C1", "from_pin": "2", "to_ref": "C1", "to_pin": "2"},
        ],
    })
    eval_val = verifier.verify_project(eval_ir)
    eval_ir_path = cfg.processed_dir / "circuit_ir" / f"{eval_ir.project_id}.json"
    eval_ir_path.write_text(eval_ir.model_dump_json(indent=2), encoding="utf-8")
    repo.upsert_project({
        "project_id": eval_ir.project_id,
        "project_name": eval_ir.project_name,
        "family_id": eval_ir.family_id,
        "source_id": eval_ir.source_id,
        "component_count": len(eval_ir.components),
        "net_count": len(eval_ir.nets),
        "parser_status": "PARSED",
        "validation_statuses": eval_val.model_dump(exclude={"reports"}),
        "circuit_ir_path": eval_ir_path.as_posix(),
    })

    # Phase 7: Run all 7 synthetic generators
    syn = SyntheticPipeline(cfg, repo)
    syn_irs = [
        generate_voltage_regulator(syn, seed=42)[0],
        generate_opamp_circuit(syn, seed=42)[0],
        generate_analog_filter(syn, seed=42)[0],
        generate_sensor_breakout(syn, seed=42)[0],
        generate_mcu_module(syn, seed=42)[0],
        generate_power_supply_block(syn, seed=42)[0],
        generate_comm_interface(syn, seed=42)[0],
    ]

    # Phase 8: Fault injection & verified repair
    fr_builder = FaultRepairBuilder(cfg, repo)
    _, _, repair_rec = fr_builder.inject_and_repair(syn_irs[0], "floating_enable_pin")

    # Phase 9: Annotations
    annotator = CircuitAnnotator(repo)
    all_irs = [kicad_ir, eval_ir, *syn_irs]
    for ir in all_irs:
        annotator.annotate(ir)

    # Phase 10: Deduplication, Partitioning, Export
    dedup_stats = DeduplicationEngine(repo).deduplicate_projects(all_irs)
    part_stats = PartitionManager(repo).partition_all()
    manifests = DatasetExporter(cfg, repo).export_all()

    # Phase 11.3: Generate all 12 reports
    reports = generate_all_reports(
        cfg, repo, manifests, dedup_stats, part_stats,
        datasheet_stats={"count": 1, "mpn": ds_data.mpn, "pages": ds_data.page_count},
    )

    return {
        "golden_components": len(comps),
        "ingested": [s_kicad.accepted_count, s_nl.accepted_count, s_lib.accepted_count],
        "kicad_erc": kicad_val.erc_pass,
        "kicad_drc": kicad_val.drc_pass,
        "synthetic_count": len(syn_irs),
        "repair_verified": repair_rec.repair_verified,
        "datasets_exported": list(manifests.keys()),
        "reports_generated": len(reports),
    }


if __name__ == "__main__":
    summary = run_demo()
    print(json.dumps(summary, indent=2))
