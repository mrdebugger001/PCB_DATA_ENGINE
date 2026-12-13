"""Unified KiCad project extractor orchestrating all 7 KiCad parsers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from src.parsers.bom_parser import parse_bom_file
from src.parsers.netlist_parser import parse_kicad_netlist
from src.parsers.pcb_parser import parse_kicad_pcb
from src.parsers.project_parser import parse_design_rules, parse_kicad_project
from src.parsers.schematic_parser import parse_kicad_schematic


class ExtractedKicadProject(BaseModel):
    project_name: str
    project_dir: str
    source_id: str = "local_golden_kicad"
    original_kicad_version: str = ""
    component_count: int = 0
    net_count: int = 0
    layer_count: int = 0
    footprint_count: int = 0
    track_count: int = 0
    via_count: int = 0
    board_width_mm: float = 0.0
    board_height_mm: float = 0.0
    parser_status: str = "PARSED"
    schematic: dict[str, Any] | None = None
    pcb: dict[str, Any] | None = None
    project_config: dict[str, Any] | None = None
    netlist: dict[str, Any] | None = None
    bom: list[dict[str, Any]] = Field(default_factory=list)
    design_rules: dict[str, Any] | None = None
    errors: list[str] = Field(default_factory=list)


def extract_kicad_project(project_dir: Path, source_id: str = "local_golden_kicad") -> ExtractedKicadProject:
    """Extract all available KiCad engineering files from a project directory."""
    result = ExtractedKicadProject(
        project_name=project_dir.name,
        project_dir=str(project_dir),
        source_id=source_id,
    )

    pro_files = sorted(project_dir.glob("*.kicad_pro"))
    if pro_files:
        result.project_name = pro_files[0].stem
        try:
            result.project_config = parse_kicad_project(pro_files[0])
        except Exception as exc:
            result.errors.append(f"kicad_pro: {exc}")

    sch_files = sorted(project_dir.glob("*.kicad_sch"))
    if sch_files:
        try:
            result.schematic = parse_kicad_schematic(sch_files[0])
            result.original_kicad_version = result.schematic.get("kicad_version", "")
            result.component_count = len(result.schematic.get("symbols", []))
        except Exception as exc:
            result.errors.append(f"kicad_sch: {exc}")

    pcb_files = sorted(project_dir.glob("*.kicad_pcb"))
    if pcb_files:
        try:
            result.pcb = parse_kicad_pcb(pcb_files[0])
            if not result.original_kicad_version:
                result.original_kicad_version = result.pcb.get("kicad_version", "")
            result.layer_count = int(result.pcb.get("copper_layer_count", 0))
            result.footprint_count = len(result.pcb.get("footprints", []))
            result.track_count = len(result.pcb.get("tracks", []))
            result.via_count = len(result.pcb.get("vias", []))
            result.board_width_mm = float(result.pcb.get("width_mm", 0.0))
            result.board_height_mm = float(result.pcb.get("height_mm", 0.0))
            result.net_count = max(result.net_count, len(result.pcb.get("nets", [])))
        except Exception as exc:
            result.errors.append(f"kicad_pcb: {exc}")

    net_files = sorted(project_dir.glob("*.net"))
    if net_files:
        try:
            result.netlist = parse_kicad_netlist(net_files[0])
            result.net_count = max(result.net_count, len(result.netlist.get("nets", [])))
            if result.component_count == 0:
                result.component_count = len(result.netlist.get("components", []))
        except Exception as exc:
            result.errors.append(f"netlist: {exc}")

    bom_files = sorted(list(project_dir.glob("*bom*.csv")) + list(project_dir.glob("*bom*.xml")))
    if bom_files:
        try:
            result.bom = parse_bom_file(bom_files[0])
        except Exception as exc:
            result.errors.append(f"bom: {exc}")

    dru_files = sorted(project_dir.glob("*.kicad_dru"))
    if dru_files:
        try:
            result.design_rules = parse_design_rules(dru_files[0])
        except Exception as exc:
            result.errors.append(f"kicad_dru: {exc}")

    if result.errors:
        result.parser_status = "PARTIAL" if (result.schematic or result.pcb or result.netlist) else "FAILED"
    elif not (result.schematic or result.pcb or result.netlist):
        result.parser_status = "EMPTY"

    return result
