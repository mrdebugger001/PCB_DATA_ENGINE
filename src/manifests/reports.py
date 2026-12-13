"""Phase 11.3: Generates all 12 final pipeline quality reports."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from database.models.entities import (
    AnnotationRecord,
    ArtifactRecord,
    ComponentRecord,
    FaultRepairRecord,
    ProjectRecord,
    SourceRecord,
    SyntheticRecord,
)
from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig


def generate_all_reports(
    config: EngineConfig,
    repo: RegistryRepository,
    manifests: dict[str, dict[str, Any]],
    dedup_stats: dict[str, Any],
    partition_stats: dict[str, Any],
    datasheet_stats: dict[str, Any] | None = None,
) -> dict[str, Path]:
    """Write all 12 Phase 11.3 structured JSON reports to reports/."""
    config.reports_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat()

    sources = repo.list_sources()
    comps = list(repo.session.scalars(select(ComponentRecord)).all())
    projects = list(repo.session.scalars(select(ProjectRecord)).all())
    synthetics = list(repo.session.scalars(select(SyntheticRecord)).all())
    repairs = list(repo.session.scalars(select(FaultRepairRecord)).all())
    anns = list(repo.session.scalars(select(AnnotationRecord)).all())
    artifacts = list(repo.session.scalars(select(ArtifactRecord)).all())

    reports_payloads: dict[str, dict[str, Any]] = {
        "source_ingestion_report": {
            "generated_at": now,
            "total_sources": len(sources),
            "total_artifacts": len(artifacts),
            "sources": [
                {
                    "source_id": s.source_id,
                    "import_status": s.import_status,
                    "imported": s.imported_records,
                    "accepted": s.accepted_records,
                    "rejected": s.rejected_records,
                }
                for s in sources
            ],
        },
        "component_coverage_report": {
            "generated_at": now,
            "total_components": len(comps),
            "verified_components": sum(1 for c in comps if c.verification_status == "VERIFIED"),
            "categories": _count_attr([c.category for c in comps]),
        },
        "datasheet_completeness_report": {
            "generated_at": now,
            "datasheets_processed": datasheet_stats or {"count": 0},
        },
        "project_parsing_report": {
            "generated_at": now,
            "total_projects": len(projects),
            "parser_statuses": _count_attr([p.parser_status for p in projects]),
        },
        "erc_drc_report": {
            "generated_at": now,
            "erc_statuses": _count_attr([(p.validation_statuses or {}).get("erc_pass", "UNCHECKED") for p in projects]),
            "drc_statuses": _count_attr([(p.validation_statuses or {}).get("drc_pass", "UNCHECKED") for p in projects]),
        },
        "graph_verification_report": {
            "generated_at": now,
            "connectivity_statuses": _count_attr([(p.validation_statuses or {}).get("connectivity_verified", "UNCHECKED") for p in projects]),
        },
        "synthetic_generation_report": {
            "generated_at": now,
            "total_synthetic": len(synthetics),
            "generators": _count_attr([s.generator_name for s in synthetics]),
            "validation_statuses": _count_attr([s.validation_status for s in synthetics]),
        },
        "repair_verification_report": {
            "generated_at": now,
            "total_repairs": len(repairs),
            "verified_repairs": sum(1 for r in repairs if r.repair_verified),
            "fault_types": _count_attr([r.fault_type for r in repairs]),
        },
        "dataset_duplication_report": {
            "generated_at": now,
            **dedup_stats,
        },
        "licensing_report": {
            "generated_at": now,
            "licensing_statuses": _count_attr([s.licensing_status for s in sources]),
            "blocked_sources": [s.source_id for s in sources if s.licensing_status in {"REVIEW_REQUIRED", "REJECTED"}],
        },
        "dataset_partition_report": {
            "generated_at": now,
            **partition_stats,
        },
        "overall_dataset_quality_report": {
            "generated_at": now,
            "datasets_exported": len(manifests),
            "dataset_record_counts": {k: v["record_count"] for k, v in manifests.items()},
            "annotations_count": len(anns),
            "cross_partition_leakage": partition_stats.get("cross_partition_leakage_count", 0),
        },
    }

    written: dict[str, Path] = {}
    for name, payload in reports_payloads.items():
        path = config.reports_dir / f"{name}.json"
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        written[name] = path
    return written


def _count_attr(items: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return counts
