"""Tests for KiCad project parsing and component/pin mapping."""

from __future__ import annotations

from pathlib import Path

from scripts.run_e2e_demo import _create_sample_kicad_project
from src.component_registry.ontology import VALID_PIN_ROLES
from src.parsers.kicad_extractor import extract_kicad_project


def test_kicad_project_extraction(tmp_path: Path):
    proj_dir = tmp_path / "sample_proj"
    _create_sample_kicad_project(proj_dir)
    extracted = extract_kicad_project(proj_dir)
    assert extracted.parser_status == "PARSED"
    assert extracted.component_count == 2
    assert extracted.footprint_count == 2
    assert extracted.track_count == 2
    assert extracted.board_width_mm == 40.0
    assert extracted.board_height_mm == 30.0


def test_golden_component_pin_mapping(temp_engine):
    _, repo = temp_engine
    ldos = repo.search_components(category="ldo_regulator", verified_only=True)
    assert len(ldos) >= 4
    ap2112 = [c for c in ldos if "AP2112K" in c.mpn][0]
    assert len(ap2112.pin_mappings) == 5
    for pm in ap2112.pin_mappings:
        for role in pm["roles"]:
            assert role in VALID_PIN_ROLES
