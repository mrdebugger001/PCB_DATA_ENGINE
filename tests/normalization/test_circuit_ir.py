"""Tests for CircuitIR construction and normalization."""

from __future__ import annotations

from pathlib import Path

from scripts.run_e2e_demo import _create_sample_kicad_project
from src.normalization.normalizer import CircuitNormalizer
from src.parsers.kicad_extractor import extract_kicad_project


def test_circuit_ir_normalization(temp_engine, tmp_path: Path):
    cfg, repo = temp_engine
    proj_dir = tmp_path / "sample_proj"
    _create_sample_kicad_project(proj_dir)
    extracted = extract_kicad_project(proj_dir)

    norm = CircuitNormalizer(repo, cfg.processed_dir / "circuit_ir")
    ir = norm.from_extracted_kicad(extracted, project_id="test_proj_001")
    assert ir.project_id == "test_proj_001"
    assert len(ir.components) == 2
    assert ir.components[0].canonical_id == "RES-10K-0603"
    assert ir.board is not None
    assert ir.board.width_mm == 40.0
    assert (cfg.processed_dir / "circuit_ir" / "test_proj_001.json").exists()
