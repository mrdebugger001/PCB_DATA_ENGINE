"""Canonical CircuitIR Pydantic schemas (13 core entities)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


class PinIR(BaseModel):
    pin_id: str
    pin_number: str
    pin_name: str
    electrical_type: str = "passive"
    roles: list[str] = Field(default_factory=list)
    is_power: bool = False
    is_no_connect: bool = False


class ComponentIR(BaseModel):
    ref: str
    original_identifier: str
    canonical_id: str | None = None
    mpn: str | None = None
    manufacturer: str | None = None
    value: str = ""
    kicad_lib_id: str = ""
    footprint_id: str = ""
    package: str | None = None
    symbol_uuid: str | None = None
    position_mm: tuple[float, float] = (0.0, 0.0)
    rotation_deg: float = 0.0
    original_position: dict[str, Any] = Field(default_factory=dict)
    pins: list[PinIR] = Field(default_factory=list)
    properties: dict[str, Any] = Field(default_factory=dict)


class NetIR(BaseModel):
    net_id: str
    net_name: str
    original_net_name: str
    net_class: str = "Default"
    is_power_net: bool = False
    is_ground_net: bool = False


class ConnectionIR(BaseModel):
    connection_id: str
    net_id: str
    net_name: str
    from_ref: str
    from_pin: str
    to_ref: str
    to_pin: str
    electrical_relation: str = "signal"


class FootprintIR(BaseModel):
    ref: str
    footprint_id: str
    layer: str = "F.Cu"
    position_mm: tuple[float, float] = (0.0, 0.0)
    rotation_deg: float = 0.0
    original_coords: dict[str, Any] = Field(default_factory=dict)
    pad_count: int = 0
    pad_numbers: list[str] = Field(default_factory=list)
    bbox_mm: tuple[float, float, float, float] | None = None


class LayerIR(BaseModel):
    layer_id: int
    name: str
    layer_type: str = "signal"
    copper_thickness_um: float | None = None


class TrackIR(BaseModel):
    track_id: str
    net_name: str
    layer: str
    start_mm: tuple[float, float]
    end_mm: tuple[float, float]
    width_mm: float
    original_coords: dict[str, Any] = Field(default_factory=dict)


class ViaIR(BaseModel):
    via_id: str
    net_name: str
    position_mm: tuple[float, float]
    size_mm: float
    drill_mm: float
    layers: tuple[str, str] = ("F.Cu", "B.Cu")
    original_coords: dict[str, Any] = Field(default_factory=dict)


class DesignRulesIR(BaseModel):
    min_clearance_mm: float = 0.2
    min_track_width_mm: float = 0.2
    min_via_diameter_mm: float = 0.6
    min_via_drill_mm: float = 0.3
    copper_to_edge_mm: float = 0.3
    raw_rules: dict[str, Any] = Field(default_factory=dict)


class BoardIR(BaseModel):
    origin_mm: tuple[float, float] = (0.0, 0.0)
    width_mm: float = 0.0
    height_mm: float = 0.0
    outline_mm: list[tuple[float, float]] = Field(default_factory=list)
    layers: list[LayerIR] = Field(default_factory=list)
    footprints: list[FootprintIR] = Field(default_factory=list)
    tracks: list[TrackIR] = Field(default_factory=list)
    vias: list[ViaIR] = Field(default_factory=list)
    design_rules: DesignRulesIR = Field(default_factory=DesignRulesIR)


class CircuitSpec(BaseModel):
    domain: str = "embedded_general"
    supply_voltages: list[str] = Field(default_factory=list)
    interfaces: list[str] = Field(default_factory=list)
    functional_blocks: list[str] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)


class ValidationIR(BaseModel):
    file_valid: str = "UNCHECKED"
    parser_valid: str = "UNCHECKED"
    components_verified: str = "UNCHECKED"
    connectivity_verified: str = "UNCHECKED"
    erc_pass: str = "UNCHECKED"
    drc_pass: str = "UNCHECKED"
    simulation_pass: str = "UNCHECKED"
    routing_complete: str = "UNCHECKED"
    manufacturing_export_valid: str = "UNCHECKED"
    overall_review_flag: str = "NEEDS_REVIEW"
    reports: dict[str, Any] = Field(default_factory=dict)


class ProjectIR(BaseModel):
    project_id: str
    project_name: str
    family_id: str
    source_id: str
    source_licence: str = ""
    original_kicad_version: str | None = None
    software_version: str = "0.1.0"
    schema_version: str = "1.0.0"
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    spec: CircuitSpec = Field(default_factory=CircuitSpec)
    components: list[ComponentIR] = Field(default_factory=list)
    nets: list[NetIR] = Field(default_factory=list)
    connections: list[ConnectionIR] = Field(default_factory=list)
    board: BoardIR | None = None
    validation: ValidationIR = Field(default_factory=ValidationIR)
    provenance: dict[str, Any] = Field(default_factory=dict)
