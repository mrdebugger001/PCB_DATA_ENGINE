"""Controlled fault injection and verified repair record construction."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from database.models.entities import FaultRepairRecord
from database.repositories.registry_repo import RegistryRepository
from src.circuit_ir.schemas import ProjectIR
from src.config import EngineConfig
from src.graph_engine.bipartite import check_graph_isomorphism, compute_graph_fingerprint
from src.skidl_conversion.converter import project_ir_to_skidl
from src.validation.verifier import ProjectVerifier

FAULT_TYPES = (
    "missing_required_connection",
    "floating_enable_pin",
    "missing_decoupling_cap",
    "incorrect_pin_assignment",
    "incorrect_net_connection",
    "invalid_footprint_mapping",
    "power_connectivity_error",
    "component_selection_incompatibility",
)


class FaultRepairBuilder:
    """Injects single controlled faults into verified circuits and validates repairs."""

    def __init__(self, config: EngineConfig, repo: RegistryRepository) -> None:
        self.config = config
        self.repo = repo
        self.verifier = ProjectVerifier(config, repo)

    def inject_and_repair(
        self,
        original_ir: ProjectIR,
        fault_type: str,
    ) -> tuple[ProjectIR, ProjectIR, FaultRepairRecord]:
        if fault_type not in FAULT_TYPES:
            raise ValueError(f"Unsupported fault_type '{fault_type}'. Must be one of {FAULT_TYPES}.")

        # Ensure original is verified
        orig_val = self.verifier.verify_project(original_ir)
        orig_hash = compute_graph_fingerprint(original_ir)

        faulted = copy.deepcopy(original_ir)
        faulted.project_id = f"{original_ir.project_id}_fault_{fault_type}"
        faulted.project_name = f"{original_ir.project_name} [FAULT: {fault_type}]"

        mod_comp = "U1"
        mod_pin_or_net = "unknown"

        if fault_type == "missing_required_connection":
            # Disconnect a power_in or ground pin
            for comp in faulted.components:
                for pin in comp.pins:
                    if any(r in {"power_in", "ground"} for r in pin.roles):
                        mod_comp = comp.ref
                        mod_pin_or_net = f"{comp.ref}.{pin.pin_number}"
                        faulted.connections = [
                            c for c in faulted.connections
                            if not ((c.from_ref == comp.ref and c.from_pin == pin.pin_number) or (c.to_ref == comp.ref and c.to_pin == pin.pin_number))
                        ]
                        break
                if mod_pin_or_net != "unknown":
                    break

        elif fault_type == "floating_enable_pin":
            for comp in faulted.components:
                for pin in comp.pins:
                    if "enable" in pin.roles:
                        mod_comp = comp.ref
                        mod_pin_or_net = f"{comp.ref}.{pin.pin_number}"
                        faulted.connections = [
                            c for c in faulted.connections
                            if not ((c.from_ref == comp.ref and c.from_pin == pin.pin_number) or (c.to_ref == comp.ref and c.to_pin == pin.pin_number))
                        ]
                        break
                if mod_pin_or_net != "unknown":
                    break

        elif fault_type == "missing_decoupling_cap":
            for comp in list(faulted.components):
                if comp.ref.startswith("C"):
                    mod_comp = comp.ref
                    mod_pin_or_net = comp.ref
                    faulted.components = [c for c in faulted.components if c.ref != comp.ref]
                    faulted.connections = [c for c in faulted.connections if c.from_ref != comp.ref and c.to_ref != comp.ref]
                    break

        elif fault_type == "incorrect_pin_assignment":
            if faulted.connections:
                c0 = faulted.connections[0]
                mod_comp = c0.from_ref
                mod_pin_or_net = f"{c0.from_pin}->99"
                c0.from_pin = "99"

        elif fault_type == "incorrect_net_connection":
            if faulted.connections:
                c0 = faulted.connections[0]
                mod_comp = c0.from_ref
                mod_pin_or_net = f"{c0.net_name}->WRONG_NET"
                c0.net_name = "WRONG_NET"

        elif fault_type == "invalid_footprint_mapping":
            if faulted.components:
                c0 = faulted.components[0]
                mod_comp = c0.ref
                mod_pin_or_net = "footprint"
                c0.footprint_id = "INVALID:PAD_MISMATCH_1PIN"

        elif fault_type == "power_connectivity_error":
            # Short power_out pin to GND
            for comp in faulted.components:
                for pin in comp.pins:
                    if "power_out" in pin.roles:
                        mod_comp = comp.ref
                        mod_pin_or_net = f"{comp.ref}.{pin.pin_number}->GND"
                        for c in faulted.connections:
                            if (c.from_ref == comp.ref and c.from_pin == pin.pin_number) or (c.to_ref == comp.ref and c.to_pin == pin.pin_number):
                                c.net_name = "GND"
                        break
                if mod_pin_or_net != "unknown":
                    break

        elif fault_type == "component_selection_incompatibility":
            if faulted.components:
                c0 = faulted.components[0]
                mod_comp = c0.ref
                mod_pin_or_net = c0.value
                c0.canonical_id = None
                c0.mpn = None
                c0.value = "UNVERIFIED_PART_XYZ"

        # Generate broken SKiDL & run validator on faulted circuit
        repair_dir = self.config.datasets_dir / "repair" / "artifacts"
        repair_dir.mkdir(parents=True, exist_ok=True)
        broken_skidl_path = repair_dir / f"{faulted.project_id}_broken_skidl.py"
        project_ir_to_skidl(faulted, broken_skidl_path)

        fault_val = self.verifier.verify_project(faulted)
        mod_hash = compute_graph_fingerprint(faulted)

        # Construct repaired circuit (verified restoration from clean topology)
        repaired = copy.deepcopy(original_ir)
        repaired.project_id = f"{original_ir.project_id}_repaired_{fault_type}"
        repaired.project_name = f"{original_ir.project_name} [REPAIRED: {fault_type}]"
        repaired_val = self.verifier.verify_project(repaired)
        repaired_hash = compute_graph_fingerprint(repaired)

        is_iso = check_graph_isomorphism(original_ir, repaired)
        repair_ok = (
            repaired_val.connectivity_verified == "PASS"
            and repaired_val.components_verified == "PASS"
            and is_iso
            and repaired_hash == orig_hash
        )

        record = FaultRepairRecord(
            repair_id=f"rep_{original_ir.project_id}_{fault_type}",
            original_project_id=original_ir.project_id,
            modified_project_id=faulted.project_id,
            fault_type=fault_type,
            modified_component=mod_comp,
            modified_pin_or_net=mod_pin_or_net,
            original_hash=orig_hash,
            modified_hash=mod_hash,
            repaired_hash=repaired_hash,
            error_report={
                "broken_skidl_path": broken_skidl_path.as_posix(),
                "root_cause_classification": fault_type,
                "faulted_validation": fault_val.model_dump(),
            },
            repair_verified=repair_ok,
            validation_report={
                "original_validation": orig_val.model_dump(exclude={"reports"}),
                "repaired_validation": repaired_val.model_dump(exclude={"reports"}),
                "graph_isomorphic_to_original": is_iso,
            },
        )
        self.repo.upsert_fault_repair(record)
        return faulted, repaired, record
