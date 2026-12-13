"""Database ORM entities for PCB_DATA_ENGINE."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SourceRecord(Base):
    """Registered external or local dataset source with licensing metadata."""

    __tablename__ = "sources"

    source_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    dataset_name: Mapped[str] = mapped_column(String(256), nullable=False)
    original_url: Mapped[str] = mapped_column(String(512), nullable=False)
    source_organization: Mapped[str] = mapped_column(String(256), nullable=False)
    dataset_category: Mapped[str] = mapped_column(String(128), nullable=False)
    licence_type: Mapped[str] = mapped_column(String(128), nullable=False)
    commercial_use_permission: Mapped[bool] = mapped_column(Boolean, default=False)
    redistribution_permission: Mapped[bool] = mapped_column(Boolean, default=False)
    attribution_requirements: Mapped[str] = mapped_column(Text, default="")
    licensing_status: Mapped[str] = mapped_column(String(64), nullable=False, default="REVIEW_REQUIRED")
    download_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_version: Mapped[str] = mapped_column(String(128), default="1.0")
    source_commit: Mapped[str | None] = mapped_column(String(128), nullable=True)
    imported_records: Mapped[int] = mapped_column(Integer, default=0)
    accepted_records: Mapped[int] = mapped_column(Integer, default=0)
    rejected_records: Mapped[int] = mapped_column(Integer, default=0)
    import_status: Mapped[str] = mapped_column(String(64), default="REGISTERED")


class ArtifactRecord(Base):
    """Immutable original or generated artifact referenced by SHA-256."""

    __tablename__ = "artifacts"

    artifact_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(256), nullable=False)
    original_relative_path: Mapped[str] = mapped_column(String(512), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), ForeignKey("sources.source_id"), nullable=False)
    repo_commit: Mapped[str | None] = mapped_column(String(128), nullable=True)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    detected_format: Mapped[str] = mapped_column(String(64), nullable=False)
    import_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    licence_info: Mapped[str] = mapped_column(Text, default="")
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)


class ProjectRecord(Base):
    """Normalized electronic design project record."""

    __tablename__ = "projects"

    project_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    project_name: Mapped[str] = mapped_column(String(256), nullable=False)
    family_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), ForeignKey("sources.source_id"), nullable=False)
    artifact_id: Mapped[str | None] = mapped_column(String(128), ForeignKey("artifacts.artifact_id"), nullable=True)
    original_kicad_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    component_count: Mapped[int] = mapped_column(Integer, default=0)
    net_count: Mapped[int] = mapped_column(Integer, default=0)
    layer_count: Mapped[int] = mapped_column(Integer, default=0)
    footprint_count: Mapped[int] = mapped_column(Integer, default=0)
    track_count: Mapped[int] = mapped_column(Integer, default=0)
    via_count: Mapped[int] = mapped_column(Integer, default=0)
    board_width_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    board_height_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    parser_status: Mapped[str] = mapped_column(String(64), default="PENDING")
    validation_statuses: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    circuit_ir_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    netlist_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    graph_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    partition_split: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_canonical: Mapped[bool] = mapped_column(Boolean, default=True)
    canonical_project_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    software_version: Mapped[str] = mapped_column(String(32), default="0.1.0")
    schema_version: Mapped[str] = mapped_column(String(32), default="1.0.0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class ComponentRecord(Base):
    """Verified electronic component specification and KiCad mapping."""

    __tablename__ = "components"

    component_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    mpn: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    manufacturer: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    distributor_sku: Mapped[str | None] = mapped_column(String(128), nullable=True)
    package_type: Mapped[str] = mapped_column(String(64), nullable=False)
    electrical_info: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    physical_info: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    kicad_refs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    pin_mappings: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    datasheet_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    datasheet_artifact_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    datasheet_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extraction_source: Mapped[str] = mapped_column(String(128), default="manual_golden")
    verification_status: Mapped[str] = mapped_column(String(64), default="UNVERIFIED")
    source_id: Mapped[str] = mapped_column(String(128), default="local_golden_kicad")


class SyntheticRecord(Base):
    """Reproducible synthetic circuit generation record."""

    __tablename__ = "synthetic_records"

    synthetic_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    parent_project_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    generator_name: Mapped[str] = mapped_column(String(128), nullable=False)
    generator_version: Mapped[str] = mapped_column(String(32), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    circuit_ir_path: Mapped[str] = mapped_column(String(512), nullable=False)
    skidl_path: Mapped[str] = mapped_column(String(512), nullable=False)
    validation_status: Mapped[str] = mapped_column(String(64), default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class FaultRepairRecord(Base):
    """Controlled fault injection and verified repair record."""

    __tablename__ = "fault_repairs"

    repair_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    original_project_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    modified_project_id: Mapped[str] = mapped_column(String(128), nullable=False)
    fault_type: Mapped[str] = mapped_column(String(128), nullable=False)
    modified_component: Mapped[str] = mapped_column(String(128), nullable=False)
    modified_pin_or_net: Mapped[str] = mapped_column(String(128), nullable=False)
    original_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    modified_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    repaired_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_report: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    repair_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    validation_report: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AnnotationRecord(Base):
    """Grounded natural-language requirements and engineering explanations."""

    __tablename__ = "annotations"

    annotation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    annotation_version: Mapped[str] = mapped_column(String(32), default="1.0.0")
    generator_or_annotator: Mapped[str] = mapped_column(String(128), nullable=False)
    source_references: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    requirements: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    explanation_text: Mapped[str] = mapped_column(Text, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(64), default="VERIFIED")
    human_review_status: Mapped[str] = mapped_column(String(64), default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class DatasetManifestRecord(Base):
    """Persisted manifest metadata for exported datasets."""

    __tablename__ = "dataset_manifests"

    manifest_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    dataset_name: Mapped[str] = mapped_column(String(256), nullable=False)
    dataset_version: Mapped[str] = mapped_column(String(64), nullable=False)
    creation_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    manifest_path: Mapped[str] = mapped_column(String(512), nullable=False)


class ExternalLineageRecord(Base):
    """Full source-to-export lineage and cross-source deduplication mapping (EX-09)."""

    __tablename__ = "external_lineage"

    lineage_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    record_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    canonical_record_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    target_dataset: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    original_project: Mapped[str] = mapped_column(String(256), default="")
    original_repository: Mapped[str] = mapped_column(String(512), default="")
    source_commit: Mapped[str] = mapped_column(String(128), default="")
    original_license: Mapped[str] = mapped_column(String(256), default="")
    upstream_dataset_id: Mapped[str] = mapped_column(String(256), default="")
    raw_file_hash: Mapped[str] = mapped_column(String(64), index=True, default="")
    netlist_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    graph_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    prompt_hash: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    quality_class: Mapped[str] = mapped_column(String(32), default="C")
    verification_status: Mapped[str] = mapped_column(String(64), default="UNCHECKED")
    is_duplicate: Mapped[bool] = mapped_column(Boolean, default=False)
    duplicate_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    partition_split: Mapped[str] = mapped_column(String(32), default="train")
    import_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
