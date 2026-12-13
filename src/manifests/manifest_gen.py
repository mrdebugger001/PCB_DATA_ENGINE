"""Manifest generator for independent versioned datasets."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from database.models.entities import DatasetManifestRecord
from database.repositories.registry_repo import RegistryRepository
from src.storage import compute_sha256


def generate_dataset_manifest(
    repo: RegistryRepository,
    manifests_dir: Path,
    dataset_id: str,
    dataset_name: str,
    dataset_version: str,
    schema_version: str,
    exported_files: list[Path],
    record_count: int,
    accepted_count: int,
    rejected_count: int,
    validation_coverage: dict[str, Any],
    duplicate_statistics: dict[str, Any],
    partition_counts: dict[str, int],
    source_versions: dict[str, str],
    source_licence_summary: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build, write, and persist a complete dataset manifest with SHA-256 hashes."""
    manifests_dir.mkdir(parents=True, exist_ok=True)
    sha256_hashes = {
        p.name: compute_sha256(p)
        for p in exported_files
        if p.exists() and p.is_file()
    }
    manifest = {
        "dataset_id": dataset_id,
        "dataset_name": dataset_name,
        "dataset_version": dataset_version,
        "creation_date": datetime.now(timezone.utc).isoformat(),
        "source_versions": source_versions,
        "source_licence_summary": source_licence_summary,
        "record_count": record_count,
        "accepted_count": accepted_count,
        "rejected_count": rejected_count,
        "validation_coverage": validation_coverage,
        "duplicate_statistics": duplicate_statistics,
        "partition_counts": partition_counts,
        "schema_version": schema_version,
        "sha256_hashes": sha256_hashes,
    }
    manifest_path = manifests_dir / f"{dataset_id}_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    repo.add_manifest(
        DatasetManifestRecord(
            manifest_id=f"man_{dataset_id}_{dataset_version}",
            dataset_id=dataset_id,
            dataset_name=dataset_name,
            dataset_version=dataset_version,
            manifest_json=manifest,
            manifest_path=manifest_path.as_posix(),
        )
    )
    return manifest
