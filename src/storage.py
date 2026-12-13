"""Immutable artifact storage and SHA-256 deduplication."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from database.models.entities import ArtifactRecord
from database.repositories.registry_repo import RegistryRepository


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file in chunks."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_bytes_sha256(data: bytes) -> str:
    """Compute SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


class ArtifactStore:
    """Manages immutable original files and generated artifacts."""

    def __init__(self, artifacts_root: Path, repo: RegistryRepository) -> None:
        self.artifacts_root = artifacts_root
        self.repo = repo
        self.artifacts_root.mkdir(parents=True, exist_ok=True)

    def store_immutable_file(
        self,
        source_file: Path,
        source_id: str,
        category_subdir: str = "original_projects",
        detected_format: str | None = None,
        licence_info: str = "",
        repo_commit: str | None = None,
        original_relative_path: str | None = None,
    ) -> ArtifactRecord:
        """Copy a file into immutable storage by SHA-256 and register it."""
        if not source_file.exists():
            raise FileNotFoundError(f"Source file not found: {source_file}")

        sha = compute_sha256(source_file)
        existing = self.repo.get_artifact_by_sha256(sha)
        if existing is not None:
            return existing

        dest_dir = self.artifacts_root / category_subdir / sha[:2]
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / f"{sha}_{source_file.name}"
        if not dest_path.exists():
            shutil.copy2(source_file, dest_path)

        fmt = detected_format or source_file.suffix.lstrip(".").lower() or "unknown"
        rel_path = original_relative_path or source_file.name
        artifact = ArtifactRecord(
            artifact_id=f"art_{sha[:16]}",
            sha256=sha,
            original_filename=source_file.name,
            original_relative_path=rel_path,
            source_id=source_id,
            repo_commit=repo_commit,
            file_size=source_file.stat().st_size,
            detected_format=fmt,
            licence_info=licence_info,
            storage_path=dest_path.as_posix(),
        )
        return self.repo.add_artifact(artifact)
