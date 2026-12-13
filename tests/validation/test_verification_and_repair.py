"""Tests for graph equivalence, ERC/DRC integration, SPICE runner, and fault/repair."""

from __future__ import annotations

from pathlib import Path

from scripts.run_e2e_demo import _create_sample_kicad_project
from src.fault_injection.injector import FaultRepairBuilder
from src.graph_engine.bipartite import check_graph_isomorphism
from src.synthetic_generation.base import SyntheticPipeline
from src.synthetic_generation.generators import generate_voltage_regulator
from src.validation.kicad_cli import KicadCliRunner
from src.validation.spice_runner import SpiceRunner


def test_kicad_cli_erc_and_drc(temp_engine, tmp_path: Path):
    cfg, _ = temp_engine
    proj_dir = tmp_path / "sample_proj"
    _, sch_path, pcb_path = _create_sample_kicad_project(proj_dir)
    runner = KicadCliRunner(cfg.kicad_cli_path)
    if runner.is_available():
        erc = runner.run_erc(sch_path, tmp_path / "erc.json")
        drc = runner.run_drc(pcb_path, tmp_path / "drc.json")
        assert erc["status"] in {"PASS", "FAIL"}
        assert drc["status"] in {"PASS", "FAIL"}


def test_spice_runner_handles_missing_ngspice_honestly(tmp_path: Path):
    cir = tmp_path / "rc.cir"
    cir.write_text("* RC\nV1 in 0 5\nR1 in out 1k\nC1 out 0 100n\n.op\n.end\n", encoding="utf-8")
    runner = SpiceRunner("nonexistent_ngspice_bin")
    res = runner.run_netlist(cir, tmp_path / "sim.log")
    assert res["status"] == "UNCHECKED"


def test_synthetic_reproducibility_and_fault_repair(temp_engine):
    cfg, repo = temp_engine
    syn = SyntheticPipeline(cfg, repo)
    ir1, _ = generate_voltage_regulator(syn, seed=99)
    ir2, _ = generate_voltage_regulator(syn, seed=99)
    assert check_graph_isomorphism(ir1, ir2)

    fr = FaultRepairBuilder(cfg, repo)
    faulted, repaired, rec = fr.inject_and_repair(ir1, "floating_enable_pin")
    assert faulted.project_id != repaired.project_id
    assert rec.repair_verified is True
    assert check_graph_isomorphism(ir1, repaired)
