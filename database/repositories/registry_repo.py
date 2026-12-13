"""Repository helpers for interacting with PCB_DATA_ENGINE database."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.entities import (
    AnnotationRecord,
    ArtifactRecord,
    ComponentRecord,
    DatasetManifestRecord,
    ExternalLineageRecord,
    FaultRepairRecord,
    ProjectRecord,
    SourceRecord,
    SyntheticRecord,
)


class RegistryRepository:
    """Data access layer for sources, artifacts, projects, and derived datasets."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert_source(self, data: dict[str, Any]) -> SourceRecord:
        record = self.session.get(SourceRecord, data["source_id"])
        if record is None:
            record = SourceRecord(**data)
            self.session.add(record)
        else:
            for key, value in data.items():
                if hasattr(record, key):
                    setattr(record, key, value)
        self.session.commit()
        self.session.refresh(record)
        return record

    def get_source(self, source_id: str) -> SourceRecord | None:
        return self.session.get(SourceRecord, source_id)

    def list_sources(self) -> list[SourceRecord]:
        return list(self.session.scalars(select(SourceRecord)).all())

    def sync_sources_from_registry(self, registry_data: dict[str, Any]) -> list[SourceRecord]:
        synced: list[SourceRecord] = []
        allowed_fields = {c.name for c in SourceRecord.__table__.columns}
        for src in registry_data.get("sources", []):
            filtered = {k: v for k, v in src.items() if k in allowed_fields}
            synced.append(self.upsert_source(filtered))
        return synced

    def update_source_stats(
        self,
        source_id: str,
        imported: int = 0,
        accepted: int = 0,
        rejected: int = 0,
        status: str = "IMPORTED",
        commit: str | None = None,
    ) -> SourceRecord | None:
        record = self.get_source(source_id)
        if record is None:
            return None
        record.imported_records = imported
        record.accepted_records = accepted
        record.rejected_records = rejected
        record.import_status = status
        record.download_date = datetime.now(timezone.utc)
        if commit is not None:
            record.source_commit = commit
        self.session.commit()
        self.session.refresh(record)
        return record

    def get_artifact_by_sha256(self, sha256: str) -> ArtifactRecord | None:
        stmt = select(ArtifactRecord).where(ArtifactRecord.sha256 == sha256)
        return self.session.scalars(stmt).first()

    def add_artifact(self, record: ArtifactRecord) -> ArtifactRecord:
        existing = self.session.get(ArtifactRecord, record.artifact_id)
        if existing is not None:
            return existing
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def upsert_project(self, data: dict[str, Any]) -> ProjectRecord:
        record = self.session.get(ProjectRecord, data["project_id"])
        if record is None:
            record = ProjectRecord(**data)
            self.session.add(record)
        else:
            for key, value in data.items():
                if hasattr(record, key):
                    setattr(record, key, value)
        self.session.commit()
        self.session.refresh(record)
        return record

    def list_projects(self) -> list[ProjectRecord]:
        return list(self.session.scalars(select(ProjectRecord)).all())

    def upsert_component(self, data: dict[str, Any]) -> ComponentRecord:
        record = self.session.get(ComponentRecord, data["component_id"])
        if record is None:
            record = ComponentRecord(**data)
            self.session.add(record)
        else:
            for key, value in data.items():
                if hasattr(record, key):
                    setattr(record, key, value)
        self.session.commit()
        self.session.refresh(record)
        return record

    def search_components(
        self,
        category: str | None = None,
        mpn_query: str | None = None,
        verified_only: bool = False,
    ) -> list[ComponentRecord]:
        stmt = select(ComponentRecord)
        if category:
            stmt = stmt.where(ComponentRecord.category == category)
        if mpn_query:
            stmt = stmt.where(ComponentRecord.mpn.ilike(f"%{mpn_query}%"))
        if verified_only:
            stmt = stmt.where(ComponentRecord.verification_status == "VERIFIED")
        return list(self.session.scalars(stmt).all())

    def upsert_synthetic(self, record: SyntheticRecord) -> SyntheticRecord:
        existing = self.session.get(SyntheticRecord, record.synthetic_id)
        if existing is None:
            self.session.add(record)
            self.session.commit()
            self.session.refresh(record)
            return record
        return existing

    def upsert_fault_repair(self, record: FaultRepairRecord) -> FaultRepairRecord:
        existing = self.session.get(FaultRepairRecord, record.repair_id)
        if existing is None:
            self.session.add(record)
            self.session.commit()
            self.session.refresh(record)
            return record
        return existing

    def upsert_annotation(self, record: AnnotationRecord) -> AnnotationRecord:
        existing = self.session.get(AnnotationRecord, record.annotation_id)
        if existing is None:
            self.session.add(record)
            self.session.commit()
            self.session.refresh(record)
            return record
        return existing

    def add_manifest(self, record: DatasetManifestRecord) -> DatasetManifestRecord:
        existing = self.session.get(DatasetManifestRecord, record.manifest_id)
        if existing is None:
            self.session.add(record)
            self.session.commit()
            self.session.refresh(record)
            return record
        return existing

    def bulk_upsert_projects(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        deduped = {d["project_id"]: d for d in rows}
        for data in deduped.values():
            record = self.session.get(ProjectRecord, data["project_id"])
            if record is None:
                self.session.add(ProjectRecord(**data))
            else:
                for key, value in data.items():
                    if hasattr(record, key):
                        setattr(record, key, value)
        self.session.commit()
        return len(deduped)

    def bulk_upsert_annotations(self, rows: list[AnnotationRecord]) -> int:
        if not rows:
            return 0
        deduped = {r.annotation_id: r for r in rows}
        for rec in deduped.values():
            existing = self.session.get(AnnotationRecord, rec.annotation_id)
            if existing is None:
                self.session.add(rec)
        self.session.commit()
        return len(deduped)

    def upsert_lineage(self, data: dict[str, Any]) -> ExternalLineageRecord:
        record = self.session.get(ExternalLineageRecord, data["lineage_id"])
        if record is None:
            record = ExternalLineageRecord(**data)
            self.session.add(record)
        else:
            for key, value in data.items():
                if hasattr(record, key):
                    setattr(record, key, value)
        self.session.commit()
        self.session.refresh(record)
        return record

    def bulk_upsert_lineage(self, rows: list[dict[str, Any]]) -> int:
        """Batch-insert/update lineage rows in one commit for streaming performance."""
        if not rows:
            return 0
        deduped = {d["lineage_id"]: d for d in rows}
        for data in deduped.values():
            record = self.session.get(ExternalLineageRecord, data["lineage_id"])
            if record is None:
                self.session.add(ExternalLineageRecord(**data))
            else:
                for key, value in data.items():
                    if hasattr(record, key):
                        setattr(record, key, value)
        self.session.commit()
        return len(deduped)

    def list_lineage(self, target_dataset: str | None = None) -> list[ExternalLineageRecord]:
        stmt = select(ExternalLineageRecord)
        if target_dataset:
            stmt = stmt.where(ExternalLineageRecord.target_dataset == target_dataset)
        return list(self.session.scalars(stmt).all())
