"""Grounded circuit requirement and natural-language annotation generator."""

from __future__ import annotations

from typing import Any

from database.models.entities import AnnotationRecord
from database.repositories.registry_repo import RegistryRepository
from src.circuit_ir.schemas import ProjectIR


class CircuitAnnotator:
    """Produces grounded requirements, NL prompts, and auditable explanations from verified CircuitIR."""

    def __init__(self, repo: RegistryRepository, annotation_version: str = "1.0.0") -> None:
        self.repo = repo
        self.annotation_version = annotation_version

    def annotate(self, ir: ProjectIR) -> AnnotationRecord:
        comp_reqs = [
            {
                "ref": c.ref,
                "value": c.value,
                "mpn": c.mpn or "UNSPECIFIED",
                "package": c.package or "UNSPECIFIED",
                "canonical_id": c.canonical_id,
            }
            for c in ir.components
        ]
        power_nets = [n.net_name for n in ir.nets if n.is_power_net]
        signal_nets = [n.net_name for n in ir.nets if not n.is_power_net]

        board_limits: dict[str, Any] = {}
        if ir.board is not None:
            board_limits = {
                "width_mm": ir.board.width_mm,
                "height_mm": ir.board.height_mm,
                "copper_layers": sum(1 for lyr in ir.board.layers if ".Cu" in lyr.name),
            }
        else:
            board_limits = {"status": "schematic_only_no_board_layout"}

        requirements = {
            "intended_circuit_function": ir.project_name,
            "domain": ir.spec.domain,
            "required_power_supply": power_nets or ["UNSPECIFIED"],
            "functional_blocks": ir.spec.functional_blocks or [ir.spec.domain],
            "component_requirements": comp_reqs,
            "input_output_interfaces": ir.spec.interfaces or signal_nets[:5],
            "electrical_constraints": ir.spec.constraints,
            "board_limitations": board_limits,
        }

        parts_summary = ", ".join(
            f"{c.ref} ({c.mpn or c.value}, {c.package or 'SMD'})" for c in ir.components
        )
        power_str = ", ".join(power_nets) if power_nets else "unspecified power rails"
        prompt_text = (
            f"Design a {ir.spec.domain.replace('_', ' ')} circuit '{ir.project_name}' "
            f"operating on power rails [{power_str}] using verified components: {parts_summary}. "
            f"Preserve exact component values and connect {len(ir.nets)} nets across {len(ir.connections)} pin-to-pin links."
        )

        explanation_text = (
            f"Circuit '{ir.project_name}' (ID: {ir.project_id}) implements {ir.spec.domain} with "
            f"{len(ir.components)} components and {len(ir.nets)} nets. "
            f"Power rails: {power_str}. Key signal nets: {', '.join(signal_nets[:8]) or 'none'}. "
            f"Validation status: connectivity={ir.validation.connectivity_verified}, "
            f"components={ir.validation.components_verified}, erc={ir.validation.erc_pass}."
        )

        record = AnnotationRecord(
            annotation_id=f"ann_{ir.project_id}",
            project_id=ir.project_id,
            annotation_version=self.annotation_version,
            generator_or_annotator="deterministic_grounded_annotator_v1",
            source_references={
                "source_id": ir.source_id,
                "source_licence": ir.source_licence,
                "schema_version": ir.schema_version,
            },
            requirements=requirements,
            prompt_text=prompt_text,
            explanation_text=explanation_text,
            verification_status="VERIFIED" if ir.validation.connectivity_verified == "PASS" else "NEEDS_REVIEW",
            human_review_status="PENDING",
        )
        return self.repo.upsert_annotation(record)
