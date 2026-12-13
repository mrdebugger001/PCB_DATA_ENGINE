"""Base helpers for deterministic, component-grounded synthetic circuit generation."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from database.models.entities import ComponentRecord, SyntheticRecord
from database.repositories.registry_repo import RegistryRepository
from src.circuit_ir.schemas import (
    CircuitSpec,
    ComponentIR,
    ConnectionIR,
    NetIR,
    PinIR,
    ProjectIR,
)
from src.config import EngineConfig
from src.skidl_conversion.converter import project_ir_to_skidl
from src.validation.verifier import ProjectVerifier


def component_record_to_ir(ref: str, rec: ComponentRecord, value_override: str | None = None) -> ComponentIR:
    """Convert a verified database ComponentRecord into a ComponentIR."""
    krefs = rec.kicad_refs or {}
    lib_id = f"{krefs.get('symbol_library', 'Device')}:{krefs.get('symbol_id', 'R')}"
    fp_id = f"{krefs.get('footprint_library', '')}:{krefs.get('footprint_id', '')}".strip(":")
    pins = [
        PinIR(
            pin_id=f"{ref}.{pm['pin_number']}",
            pin_number=str(pm["pin_number"]),
            pin_name=str(pm["manufacturer_pin_name"]),
            electrical_type=str(pm.get("electrical_type", "passive")),
            roles=list(pm.get("roles", [])),
            is_power=any(r in {"power_in", "power_out", "ground"} for r in pm.get("roles", [])),
            is_no_connect=("no_connect" in pm.get("roles", [])),
        )
        for pm in (rec.pin_mappings or [])
    ]
    return ComponentIR(
        ref=ref,
        original_identifier=rec.mpn,
        canonical_id=rec.component_id,
        mpn=rec.mpn,
        manufacturer=rec.manufacturer,
        value=value_override or rec.mpn,
        kicad_lib_id=lib_id,
        footprint_id=fp_id,
        package=rec.package_type,
        pins=pins,
    )


class SyntheticPipeline:
    """Runs any synthetic generator, converts to SKiDL, verifies, and records provenance."""

    def __init__(self, config: EngineConfig, repo: RegistryRepository) -> None:
        self.config = config
        self.repo = repo
        self.verifier = ProjectVerifier(config, repo)

    def get_verified_component(self, component_id: str) -> ComponentRecord:
        matches = [c for c in self.repo.search_components(verified_only=True) if c.component_id == component_id]
        if not matches:
            raise KeyError(f"Verified component '{component_id}' not found in registry.")
        return matches[0]

    def finalize_synthetic(
        self,
        ir: ProjectIR,
        generator_name: str,
        generator_version: str,
        seed: int,
        parameters: dict[str, Any],
        subdir: str,
    ) -> tuple[ProjectIR, SyntheticRecord]:
        out_dir = self.config.synthetic_dir / subdir
        out_dir.mkdir(parents=True, exist_ok=True)
        ir_path = out_dir / f"{ir.project_id}.json"
        skidl_path = out_dir / f"{ir.project_id}_skidl.py"

        project_ir_to_skidl(ir, skidl_path)
        val = self.verifier.verify_project(ir)
        ir_path.write_text(ir.model_dump_json(indent=2), encoding="utf-8")

        self.repo.upsert_project({
            "project_id": ir.project_id,
            "project_name": ir.project_name,
            "family_id": ir.family_id,
            "source_id": ir.source_id,
            "component_count": len(ir.components),
            "net_count": len(ir.nets),
            "parser_status": "SYNTHETIC",
            "validation_statuses": val.model_dump(exclude={"reports"}),
            "circuit_ir_path": ir_path.as_posix(),
        })

        syn_rec = SyntheticRecord(
            synthetic_id=ir.project_id,
            parent_project_id=ir.family_id,
            generator_name=generator_name,
            generator_version=generator_version,
            seed=seed,
            parameters=parameters,
            circuit_ir_path=ir_path.as_posix(),
            skidl_path=skidl_path.as_posix(),
            validation_status=val.overall_review_flag,
        )
        self.repo.upsert_synthetic(syn_rec)
        return ir, syn_rec
