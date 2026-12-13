"""Comprehensive test suite for PCB_DATA_ENGINE V3 — Project Code: ABAE (BCX-01 through BCX-12)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.board_export import (
    SHORT_CONTEXT_LIMIT,
    TASK_IDS,
    V3_BOARD_DATASETS,
    build_board_training_tasks,
    compute_board_fingerprints,
    export_v3_board_datasets,
)
from src.board_generators.controllers import (
    generate_advanced_mcu_controller,
    generate_communication_controller,
    generate_low_voltage_actuator_controller,
    generate_mixed_signal_controller,
)
from src.board_generators.programmers import (
    generate_fpga_programmer_adapter,
    generate_isp_spi_programmer,
    generate_jtag_programmer,
    generate_swd_debugger,
    generate_usb_uart_programmer,
)
from src.board_ir.schemas import (
    BoardSystemIR,
    BoardValidationIR,
    PowerSourceIR,
)
from src.board_layout import compute_ipc2221_trace_width_mm, export_manufacturing_outputs, generate_board_pcb
from src.board_schematic import HIERARCHY_SECTIONS, generate_hierarchical_schematic, verify_schematic_netlist_parity
from src.board_synthetic import (
    generate_board_fault_repair_pairs,
    generate_expanded_board_corpus,
    generate_synthetic_board_variations,
)
from src.board_verification import BoardVerifier
from src.circuit_ir.schemas import ComponentIR, PinIR
from database.models.base import get_session_factory, init_db
from database.repositories.registry_repo import RegistryRepository
from src.component_registry.registry import ComponentRegistryService
from src.design_blocks import DesignBlockLibrary, seed_v3_components
from src.power_tree.engine import build_power_tree_graph, validate_power_tree
from src.signal_integrity.engine import INTERFACE_TEMPLATES, validate_signals


def test_bcx01_safety_rejects_over_24v_source() -> None:
    """BCX-01: Must enforce <=24V DC safety ceiling."""
    with pytest.raises(ValueError, match="24V DC limit"):
        PowerSourceIR(
            source_id="src_hv",
            source_type="external_header",
            nominal_voltage_v=24.0,
            min_voltage_v=20.0,
            max_voltage_v=36.0,
            max_current_a=1.0,
        )


def test_bcx02_v3_components_and_golden_design_blocks(tmp_path: Path) -> None:
    """BCX-02: Seed V3 parts into SQLite registry and materialize indexed golden design blocks."""
    engine = init_db(f"sqlite:///{tmp_path / 'v3.db'}")
    sf = get_session_factory(engine)
    with sf() as session:
        reg = ComponentRegistryService(RegistryRepository(session))
        seeded = seed_v3_components(reg)
        assert seeded == 12

    lib = DesignBlockLibrary(tmp_path / "blocks")
    blocks = lib.materialize_all()
    assert len(blocks) >= 16
    assert (tmp_path / "blocks" / "index.json").exists()
    usb_blocks = lib.search(interface="USB2.0")
    assert len(usb_blocks) >= 1
    assert usb_blocks[0]["connectivity_passed"] is True


def test_bcx03_power_tree_positive_and_negative_missing_decoupling() -> None:
    """BCX-03: Detect missing decoupling capacitor without silently promoting failed power tree."""
    brd = generate_advanced_mcu_controller("test_pt_ok")
    g = build_power_tree_graph(brd)
    assert g.number_of_nodes() > 0
    assert validate_power_tree(brd)["passed"] is True

    faulted = brd.model_copy(deep=True)
    for r in faulted.power_tree.rails:
        if r.net_name == "VCC_3V3":
            r.decoupling_refs = []
    res_bad = validate_power_tree(faulted)
    assert res_bad["passed"] is False
    assert res_bad["decoupling_ok"] is False


def test_bcx04_signal_integrity_and_swd_vtref_backfeed_negative() -> None:
    """BCX-04: Validate all 11 interface templates and catch unsafe SWD VTREF power_out violation."""
    assert len(INTERFACE_TEMPLATES) == 11
    swd = generate_swd_debugger("test_swd_ok")
    assert validate_signals(swd)["passed"] is True

    unsafe = swd.model_copy(deep=True)
    for c in unsafe.components:
        if c.ref == "J_DBG":
            for p in c.pins:
                if p.pin_name == "VTREF":
                    p.roles = ["power_out"]
    res_bad = validate_signals(unsafe)
    assert res_bad["passed"] is False
    assert res_bad["logic_level_compat"] == "FAIL"
    assert res_bad["direction_checks"] == "FAIL"


def test_bcx04_incompatible_logic_level_detected() -> None:
    """BCX-04: Detect 5V logic domain driving 3.3V-limited signal without level translator."""
    brd = generate_communication_controller("test_lvl_bad", comm_type="CAN")
    bad = brd.model_copy(deep=True)
    bad.signal_map.signals[0].logic_domain_v = 5.0
    bad.signal_map.signals[0].vmax_v = 3.6
    res = validate_signals(bad)
    assert res["passed"] is False
    assert res["logic_level_compat"] == "FAIL"


def test_bcx05_bcx06_all_nine_generators_instantiate() -> None:
    """BCX-05 & BCX-06: Instantiate all 4 controllers + 5 programmers cleanly."""
    boards: list[BoardSystemIR] = [
        generate_advanced_mcu_controller("g_mcu"),
        generate_communication_controller("g_can", comm_type="CAN"),
        generate_communication_controller("g_rs485", comm_type="RS485"),
        generate_mixed_signal_controller("g_mixed"),
        generate_low_voltage_actuator_controller("g_act"),
        generate_usb_uart_programmer("g_uart"),
        generate_swd_debugger("g_swd"),
        generate_jtag_programmer("g_jtag"),
        generate_isp_spi_programmer("g_isp"),
        generate_fpga_programmer_adapter("g_fpga"),
    ]
    assert len(boards) == 10
    for b in boards:
        assert b.power_tree.budgets
        assert len(b.components) >= 12


def test_bcx07_bcx08_bcx09_end_to_end_schematic_pcb_verification(tmp_path: Path) -> None:
    """BCX-07, BCX-08, BCX-09: Generate 9-sheet hierarchical sch, routed PCB, Gerbers, and verify Levels 1–6."""
    assert len(HIERARCHY_SECTIONS) == 9
    assert compute_ipc2221_trace_width_mm(1.0, is_power=True) >= 0.25

    for idx, brd in enumerate([
        generate_communication_controller("e2e_can", comm_type="CAN"),
        generate_swd_debugger("e2e_swd"),
        generate_mixed_signal_controller("e2e_mixed"),
    ]):
        bdir = tmp_path / brd.board_id
        sch = generate_hierarchical_schematic(brd, bdir)
        assert Path(sch["root_schematic"]).exists()
        assert len(sch["subsheets"]) == 9
        assert Path(sch["skidl_file"]).exists()

        pcb = generate_board_pcb(brd, bdir)
        assert Path(pcb["pcb_path"]).exists()
        assert pcb["footprint_count"] == len(brd.components)
        expected_layers = 4 if brd.board_family == "mixed_signal_controller" else 2
        assert pcb["copper_layers"] == expected_layers

        mfg = export_manufacturing_outputs(brd, Path(pcb["pcb_path"]), bdir / "mfg")
        assert Path(mfg["bom_csv"]).exists()

        verifier = BoardVerifier()
        bv: BoardValidationIR = verifier.verify(
            brd,
            sch_path=Path(sch["root_schematic"]),
            pcb_path=Path(pcb["pcb_path"]),
            report_dir=bdir / "reports",
        )
        assert bv.level2_power["power_tree_complete"] == "PASS"
        assert bv.level3_signal["logic_level_compat"] == "PASS"
        assert bv.level4_physical["collisions"] == "PASS"
        assert bv.level4_physical["layers"] == "PASS"
        assert bv.level6_prototype["bench_tested"] == "UNCHECKED"
        assert bv.level6_prototype["human_reviewed"] == "UNCHECKED"

        if verifier.kicad_cli.is_available():
            parity = verify_schematic_netlist_parity(Path(sch["root_schematic"]), brd, verifier.kicad_cli.kicad_cli_path)
            assert parity["status"] == "PASS"
            assert bv.level1_circuit["erc"] == "PASS"
            assert bv.level4_physical["drc"] == "PASS"
            assert bv.level4_physical["routing_complete"] == "PASS"
            assert bv.overall_status == "PASS"


def test_bcx10_bcx11_bcx12_synthetic_lineage_tasks_and_export(tmp_path: Path) -> None:
    """BCX-10, BCX-11, BCX-12: Verify synthetic lineage, 7 SFT tasks, token split, 12 datasets & zero sealed leakage."""
    synth = generate_synthetic_board_variations(variations_per_family=5, base_seed=77)
    assert len(synth) == 35
    for v in synth:
        assert v.parent_board_id is not None
        assert "variant_fingerprint" in v.provenance
        assert validate_power_tree(v)["passed"] is True
        assert validate_signals(v)["passed"] is True

    fault_pairs = generate_board_fault_repair_pairs()
    assert len(fault_pairs) >= 4
    for fp in fault_pairs:
        assert fp["faulted_passed"] is False
        assert fp["repaired_passed"] is True

    fps = compute_board_fingerprints(synth[0])
    assert len(fps) == 6

    tasks = build_board_training_tasks(synth[:4], fault_repair_pairs=fault_pairs)
    assert tuple(tasks.keys()) == TASK_IDS
    for tid, recs in tasks.items():
        assert len(recs) >= 4
        for r in recs:
            assert r["context_bucket"] in {"short_context", "long_context"}
            if r["token_count"] <= SHORT_CONTEXT_LIMIT:
                assert r["context_bucket"] == "short_context"
            else:
                assert r["context_bucket"] == "long_context"

    sealed = [generate_fpga_programmer_adapter("sealed_fpga_test", target_fpga_family="Efinix_Trion", seed=555)]
    sealed[0].description = "[SEALED TEST] " + sealed[0].description

    manifest = export_v3_board_datasets(
        train_boards=synth[:6],
        sealed_benchmark_boards=sealed,
        fault_repair_pairs=fault_pairs,
        output_root=tmp_path / "v3_boards",
    )
    assert tuple(manifest["datasets"].keys()) == V3_BOARD_DATASETS
    assert manifest["cross_partition_leakage"] == 0
    assert (tmp_path / "v3_boards" / "abae_v3_manifest.json").exists()
    for ds_name in V3_BOARD_DATASETS:
        m_path = Path(manifest["datasets"][ds_name]["manifest_path"])
        assert m_path.exists()
        m_data = json.loads(m_path.read_text(encoding="utf-8"))
        assert "jsonl" in m_data["artifacts"] and "parquet" in m_data["artifacts"]


def test_p21_2_expanded_corpus_diversity_and_family_partition_isolation() -> None:
    """P21.2: Verify expanded corpus >= 150 electrically distinct boards with zero cross-partition family leakage."""
    from src.board_export.exporter import _deduplicate_boards

    corpus = generate_expanded_board_corpus(base_seed=1000)
    dedup, rep = _deduplicate_boards(corpus)
    assert rep["unique_kept"] >= 150
    fams: dict[str, set[str]] = {}
    for b in dedup:
        assert validate_power_tree(b)["passed"] is True
        assert validate_signals(b)["passed"] is True
        fid = b.parent_board_id or b.board_family
        fams.setdefault(fid, set()).add(str(b.provenance.get("partition", "train")))
    assert all(len(parts) == 1 for parts in fams.values())
    assert any("validation" in parts for parts in fams.values())
