"""Pydantic schemas for verified component intelligence records."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from src.component_registry.ontology import PinRole


class ElectricalInfo(BaseModel):
    operating_voltage: str | None = None
    absolute_max_ratings: dict[str, Any] = Field(default_factory=dict)
    current_rating: str | None = None
    power_rating: str | None = None
    tolerance: str | None = None
    temperature_range: str | None = None
    characteristics: dict[str, Any] = Field(default_factory=dict)


class PhysicalInfo(BaseModel):
    package_dimensions_mm: str | None = None
    pin_count: int
    pad_count: int
    pin_pitch_mm: float | None = None
    footprint_id: str | None = None
    has_thermal_pad: bool = False


class KicadReference(BaseModel):
    symbol_library: str
    symbol_id: str
    footprint_library: str
    footprint_id: str


class PinMapping(BaseModel):
    pin_number: str
    pad_number: str
    manufacturer_pin_name: str
    roles: list[PinRole] = Field(default_factory=list)
    electrical_type: str = "passive"


class ComponentSpec(BaseModel):
    component_id: str
    manufacturer: str
    mpn: str
    category: str
    description: str
    distributor_sku: str | None = None
    package_type: str
    electrical_info: ElectricalInfo
    physical_info: PhysicalInfo
    kicad_refs: KicadReference
    pin_mappings: list[PinMapping] = Field(default_factory=list)
    datasheet_url: str | None = None
    datasheet_artifact_id: str | None = None
    datasheet_revision: str | None = None
    extraction_source: str = "golden_library"
    verification_status: str = "VERIFIED"
    source_id: str = "local_golden_kicad"
