"""Competitor and external source registry loader, validator, and DB synchronizer (EX-01)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from database.repositories.registry_repo import RegistryRepository

AllowedSourceStatus = Literal[
    "APPROVED",
    "APPROVED_WITH_CONDITIONS",
    "REVIEW_REQUIRED",
    "RESEARCH_ONLY",
    "REJECTED",
]

REQUIRED_REGISTRY_FIELDS: tuple[str, ...] = (
    "source_id",
    "source_name",
    "source_url",
    "source_type",
    "dataset_revision",
    "reported_sample_count",
    "actual_imported_count",
    "license",
    "upstream_license",
    "commercial_usage_status",
    "redistribution_status",
    "modality",
    "intended_task",
    "source_family",
    "ingestion_status",
    "last_imported",
    "import_version",
)


class CompetitorSourceEntry(BaseModel):
    """Schema enforcing all 17 EX-01 fields and valid source statuses."""

    source_id: str
    source_name: str
    source_url: str
    source_type: str
    dataset_revision: str
    reported_sample_count: int = Field(ge=0)
    actual_imported_count: int = Field(default=0, ge=0)
    license: str
    upstream_license: str
    commercial_usage_status: str
    redistribution_status: str
    modality: list[str] | str
    intended_task: list[str] | str
    source_family: str
    ingestion_status: AllowedSourceStatus
    last_imported: str | None = None
    import_version: str = "2.0.0"
    raw_subdir: str | None = None
    notes: str = ""

    def to_source_record_dict(self) -> dict[str, Any]:
        """Map competitor source entry to SQLAlchemy SourceRecord columns."""
        comm_ok = self.commercial_usage_status in {"APPROVED", "APPROVED_WITH_CONDITIONS"}
        redist_ok = self.redistribution_status in {"APPROVED", "APPROVED_WITH_CONDITIONS"}
        category = (
            self.intended_task[0]
            if isinstance(self.intended_task, list) and self.intended_task
            else str(self.intended_task)
        )
        return {
            "source_id": self.source_id,
            "dataset_name": self.source_name,
            "original_url": self.source_url,
            "source_organization": self.source_name.split("/")[0] if "/" in self.source_name else self.source_name,
            "dataset_category": category,
            "licence_type": self.license,
            "commercial_use_permission": comm_ok,
            "redistribution_permission": redist_ok,
            "attribution_requirements": f"Upstream: {self.upstream_license} | {self.notes}".strip(" |"),
            "licensing_status": self.ingestion_status,
            "source_version": self.import_version,
            "source_commit": self.dataset_revision,
            "imported_records": self.actual_imported_count,
        }


class CompetitorSourceRegistry(BaseModel):
    """Validated collection of EX-01 competitor and external sources."""

    version: str
    policy_reference: str
    allowed_statuses: list[AllowedSourceStatus]
    sources: list[CompetitorSourceEntry]


def load_competitor_registry(yaml_path: Path) -> CompetitorSourceRegistry:
    """Load and validate configs/sources/competitor_sources.yaml."""
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    for idx, entry in enumerate(raw.get("sources", [])):
        missing = [f for f in REQUIRED_REGISTRY_FIELDS if f not in entry]
        if missing:
            raise ValueError(f"Source entry #{idx} ({entry.get('source_id')}) missing required fields: {missing}")
    return CompetitorSourceRegistry.model_validate(raw)


def sync_competitor_sources(
    yaml_path: Path,
    repo: RegistryRepository,
) -> list[CompetitorSourceEntry]:
    """Validate and sync all competitor sources into the database SourceRecord table."""
    registry = load_competitor_registry(yaml_path)
    for entry in registry.sources:
        repo.upsert_source(entry.to_source_record_dict())
    return registry.sources


def update_competitor_import_counts(
    yaml_path: Path,
    source_id: str,
    actual_imported_count: int,
    dataset_revision: str | None = None,
) -> None:
    """Persist actual imported count and timestamp back into competitor_sources.yaml."""
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    now = datetime.now(timezone.utc).isoformat()
    for src in data.get("sources", []):
        if src.get("source_id") == source_id:
            src["actual_imported_count"] = int(actual_imported_count)
            src["last_imported"] = now
            if dataset_revision:
                src["dataset_revision"] = dataset_revision
            break
    yaml_path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
