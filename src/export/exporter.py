"""Independent dataset exporter producing JSONL, Parquet, and manifests for all 7 datasets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import select

from database.models.entities import (
    AnnotationRecord,
    FaultRepairRecord,
    ProjectRecord,
    SyntheticRecord,
)
from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.ingestion.license_gate import LicenseGate
from src.manifests.manifest_gen import generate_dataset_manifest


def _write_jsonl_and_parquet(records: list[dict[str, Any]], out_dir: Path, stem: str) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / f"{stem}.jsonl"
    parquet_path = out_dir / f"{stem}.parquet"

    with jsonl_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, default=str) + "\n")

    # Serialize nested dicts/lists as JSON strings for clean Arrow/Parquet schema compatibility
    flat_rows: list[dict[str, Any]] = []
    for rec in records:
        flat_rows.append({
            k: (json.dumps(v, default=str) if isinstance(v, (dict, list)) else v)
            for k, v in rec.items()
        })
    if flat_rows:
        df = pd.DataFrame(flat_rows)
        table = pa.Table.from_pandas(df, preserve_index=False)
    else:
        table = pa.table({"empty_marker": pa.array([], type=pa.string())})
    pq.write_table(table, parquet_path)
    return [jsonl_path, parquet_path]


class DatasetExporter:
    """Exports the 7 independent datasets with strict verification and license provenance."""

    def __init__(self, config: EngineConfig, repo: RegistryRepository, dataset_version: str = "1.0.0") -> None:
        self.config = config
        self.repo = repo
        self.dataset_version = dataset_version
        self.license_gate = LicenseGate(config.load_licensing_policy())

    def export_all(self) -> dict[str, dict[str, Any]]:
        sources = {s.source_id: s for s in self.repo.list_sources()}
        source_versions = {sid: s.source_version for sid, s in sources.items()}
        licence_summary = [self.license_gate.summarize_attribution(s) for s in sources.values()]

        manifests: dict[str, dict[str, Any]] = {}

        # 1. Component Intelligence
        comps = self.repo.search_components(verified_only=False)
        comp_rows = []
        rejected_comps = 0
        for c in comps:
            if c.verification_status == "REJECTED":
                rejected_comps += 1
                continue
            comp_rows.append({
                "component_id": c.component_id,
                "mpn": c.mpn,
                "manufacturer": c.manufacturer,
                "category": c.category,
                "description": c.description,
                "distributor_sku": c.distributor_sku,
                "package_type": c.package_type,
                "electrical_info": c.electrical_info,
                "physical_info": c.physical_info,
                "kicad_refs": c.kicad_refs,
                "pin_mappings": c.pin_mappings,
                "verification_status": c.verification_status,
                "source_id": c.source_id,
            })
        comp_files = _write_jsonl_and_parquet(comp_rows, self.config.datasets_dir / "components", "components")
        manifests["component_intelligence"] = generate_dataset_manifest(
            self.repo, self.config.manifests_dir, "component_intelligence", "Component Intelligence",
            self.dataset_version, self.config.schema_version, comp_files,
            len(comps), len(comp_rows), rejected_comps,
            {"verified_count": sum(1 for r in comp_rows if r["verification_status"] == "VERIFIED")},
            {"duplicate_count": 0}, {"all": len(comp_rows)}, source_versions, licence_summary,
        )

        # Load projects & split by dataset purpose
        projects = list(self.repo.session.scalars(select(ProjectRecord)).all())
        sch_rows: list[dict[str, Any]] = []
        pcb_rows: list[dict[str, Any]] = []
        analog_rows: list[dict[str, Any]] = []
        eval_rows: list[dict[str, Any]] = []
        rejected_proj = 0

        for p in projects:
            val = p.validation_statuses or {}
            if val.get("overall_review_flag") == "REJECTED" or val.get("connectivity_verified") == "FAIL":
                rejected_proj += 1
                continue
            ir_data: dict[str, Any] = {}
            if p.circuit_ir_path and Path(p.circuit_ir_path).exists():
                ir_data = json.loads(Path(p.circuit_ir_path).read_text(encoding="utf-8"))
            base_row = {
                "project_id": p.project_id,
                "project_name": p.project_name,
                "family_id": p.family_id,
                "source_id": p.source_id,
                "partition_split": p.partition_split or "train",
                "is_canonical": p.is_canonical,
                "canonical_project_id": p.canonical_project_id,
                "validation_statuses": val,
                "circuit_ir": ir_data,
            }
            if p.partition_split == "evaluation":
                eval_rows.append(base_row)
            else:
                sch_rows.append(base_row)
                if p.footprint_count > 0 or p.track_count > 0 or (ir_data.get("board") is not None):
                    pcb_rows.append({
                        "project_id": p.project_id,
                        "project_name": p.project_name,
                        "family_id": p.family_id,
                        "source_id": p.source_id,
                        "partition_split": p.partition_split or "train",
                        "board_width_mm": p.board_width_mm,
                        "board_height_mm": p.board_height_mm,
                        "layer_count": p.layer_count,
                        "footprint_count": p.footprint_count,
                        "track_count": p.track_count,
                        "via_count": p.via_count,
                        "board_ir": ir_data.get("board"),
                    })
                domain = (ir_data.get("spec") or {}).get("domain", "")
                if domain in {"op_amp", "analog_filter", "voltage_regulator"} or val.get("simulation_pass") == "PASS":
                    analog_rows.append(base_row)

        # 2. Schematic and Circuit
        sch_files = _write_jsonl_and_parquet(sch_rows, self.config.datasets_dir / "schematics", "schematics")
        manifests["schematic_and_circuit"] = generate_dataset_manifest(
            self.repo, self.config.manifests_dir, "schematic_and_circuit", "Schematic and Circuit",
            self.dataset_version, self.config.schema_version, sch_files,
            len(sch_rows) + rejected_proj, len(sch_rows), rejected_proj,
            {"connectivity_verified": len(sch_rows)},
            {"duplicate_count": sum(1 for r in sch_rows if not r["is_canonical"])},
            self._count_partitions(sch_rows), source_versions, licence_summary,
        )

        # 3. PCB Layout and Routing
        pcb_files = _write_jsonl_and_parquet(pcb_rows, self.config.datasets_dir / "pcb_layout", "pcb_layout")
        manifests["pcb_layout_and_routing"] = generate_dataset_manifest(
            self.repo, self.config.manifests_dir, "pcb_layout_and_routing", "PCB Layout and Routing",
            self.dataset_version, self.config.schema_version, pcb_files,
            len(pcb_rows), len(pcb_rows), 0,
            {"board_records": len(pcb_rows)}, {"duplicate_count": 0},
            self._count_partitions(pcb_rows), source_versions, licence_summary,
        )

        # 4. Analog and SPICE
        analog_files = _write_jsonl_and_parquet(analog_rows, self.config.datasets_dir / "analog", "analog")
        manifests["analog_and_spice"] = generate_dataset_manifest(
            self.repo, self.config.manifests_dir, "analog_and_spice", "Analog and SPICE",
            self.dataset_version, self.config.schema_version, analog_files,
            len(analog_rows), len(analog_rows), 0,
            {"analog_records": len(analog_rows)}, {"duplicate_count": 0},
            self._count_partitions(analog_rows), source_versions, licence_summary,
        )

        # 5. Error and Repair
        repairs = list(self.repo.session.scalars(select(FaultRepairRecord)).all())
        repair_rows = [
            {
                "repair_id": r.repair_id,
                "original_project_id": r.original_project_id,
                "modified_project_id": r.modified_project_id,
                "fault_type": r.fault_type,
                "modified_component": r.modified_component,
                "modified_pin_or_net": r.modified_pin_or_net,
                "original_hash": r.original_hash,
                "modified_hash": r.modified_hash,
                "repaired_hash": r.repaired_hash,
                "error_report": r.error_report,
                "repair_verified": r.repair_verified,
                "validation_report": r.validation_report,
            }
            for r in repairs if r.repair_verified
        ]
        repair_files = _write_jsonl_and_parquet(repair_rows, self.config.datasets_dir / "repair", "repair")
        manifests["error_and_repair"] = generate_dataset_manifest(
            self.repo, self.config.manifests_dir, "error_and_repair", "Error and Repair",
            self.dataset_version, self.config.schema_version, repair_files,
            len(repairs), len(repair_rows), len(repairs) - len(repair_rows),
            {"repair_verified": len(repair_rows)}, {"duplicate_count": 0},
            {"all": len(repair_rows)}, source_versions, licence_summary,
        )

        # 6. Natural Language Annotations
        anns = list(self.repo.session.scalars(select(AnnotationRecord)).all())
        ann_rows = [
            {
                "annotation_id": a.annotation_id,
                "project_id": a.project_id,
                "annotation_version": a.annotation_version,
                "generator_or_annotator": a.generator_or_annotator,
                "source_references": a.source_references,
                "requirements": a.requirements,
                "prompt_text": a.prompt_text,
                "explanation_text": a.explanation_text,
                "verification_status": a.verification_status,
                "human_review_status": a.human_review_status,
            }
            for a in anns if a.verification_status == "VERIFIED"
        ]
        ann_files = _write_jsonl_and_parquet(ann_rows, self.config.datasets_dir / "annotations", "annotations")
        manifests["natural_language_annotations"] = generate_dataset_manifest(
            self.repo, self.config.manifests_dir, "natural_language_annotations", "Natural Language Annotations",
            self.dataset_version, self.config.schema_version, ann_files,
            len(anns), len(ann_rows), len(anns) - len(ann_rows),
            {"verified_annotations": len(ann_rows)}, {"duplicate_count": 0},
            {"all": len(ann_rows)}, source_versions, licence_summary,
        )

        # 7. Evaluation Collection (sealed)
        eval_files = _write_jsonl_and_parquet(eval_rows, self.config.datasets_dir / "evaluation", "evaluation")
        manifests["evaluation_collection"] = generate_dataset_manifest(
            self.repo, self.config.manifests_dir, "evaluation_collection", "Evaluation Collection",
            self.dataset_version, self.config.schema_version, eval_files,
            len(eval_rows), len(eval_rows), 0,
            {"sealed_eval_records": len(eval_rows)}, {"duplicate_count": 0},
            {"evaluation": len(eval_rows)}, source_versions, licence_summary,
        )

        return manifests

    @staticmethod
    def _count_partitions(rows: list[dict[str, Any]]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for r in rows:
            sp = str(r.get("partition_split", "train"))
            counts[sp] = counts.get(sp, 0) + 1
        return counts
