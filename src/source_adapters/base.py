"""Base source adapter with checkpointing, SHA-256 tracking, and immutable preservation."""

from __future__ import annotations

import json
import logging
import os
import shutil
import zipfile
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from database.models.entities import SourceRecord
from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.ingestion.license_gate import LicenseGate
from src.storage import ArtifactStore, compute_sha256


class ImportSummary(BaseModel):
    """Structured summary produced by every source adapter run."""

    source_id: str
    dataset_name: str
    source_version: str
    source_commit: str | None = None
    imported_count: int = 0
    accepted_count: int = 0
    rejected_count: int = 0
    skipped_duplicates: int = 0
    artifact_ids: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    resumed_from_checkpoint: bool = False
    completed_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class BaseSourceAdapter(ABC):
    """Abstract base class for independent data-source connectors."""

    source_id: str = ""
    raw_subdir: str = ""
    default_format: str = "unknown"

    def __init__(self, config: EngineConfig, repo: RegistryRepository) -> None:
        self.config = config
        self.repo = repo
        self.store = ArtifactStore(config.artifacts_dir, repo)
        self.license_gate = LicenseGate(config.load_licensing_policy())
        self.logger = logging.getLogger(f"adapter.{self.source_id}")
        self._configure_logger()

    def _configure_logger(self) -> None:
        if not self.logger.handlers:
            self.config.logs_dir.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(self.config.logs_dir / f"ingestion_{self.source_id}.log", encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
            self.logger.addHandler(handler)
            self.logger.setLevel(logging.INFO)

    @property
    def raw_dir(self) -> Path:
        target = self.config.raw_dir / (self.raw_subdir or self.source_id)
        target.mkdir(parents=True, exist_ok=True)
        return target

    @property
    def checkpoint_path(self) -> Path:
        ckpt_dir = self.config.staging_dir / "checkpoints"
        ckpt_dir.mkdir(parents=True, exist_ok=True)
        return ckpt_dir / f"{self.source_id}_checkpoint.json"

    def load_checkpoint(self) -> dict[str, Any]:
        if self.checkpoint_path.exists():
            with self.checkpoint_path.open("r", encoding="utf-8") as fh:
                return json.load(fh)
        return {"processed_hashes": [], "processed_paths": []}

    def save_checkpoint(self, state: dict[str, Any]) -> None:
        with self.checkpoint_path.open("w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2)

    def authenticate(self, token_env_var: str | None = None) -> str | None:
        """Retrieve legitimate authentication token from environment if configured."""
        if token_env_var:
            return os.environ.get(token_env_var)
        return None

    @abstractmethod
    def connect(self) -> bool:
        """Verify source availability or local staging path."""

    @abstractmethod
    def fetch_metadata(self) -> dict[str, Any]:
        """Retrieve dataset metadata (version, commit, license, row counts)."""

    @abstractmethod
    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        """Download or import raw files into raw_dir without modifying originals."""

    def extract_archives(self, paths: list[Path]) -> list[Path]:
        """Extract zip archives into staging/extracted and return resulting files."""
        extracted: list[Path] = []
        extract_root = self.config.staging_dir / "extracted" / self.source_id
        extract_root.mkdir(parents=True, exist_ok=True)
        for p in paths:
            if p.suffix.lower() == ".zip" and zipfile.is_zipfile(p):
                with zipfile.ZipFile(p, "r") as zf:
                    zf.extractall(extract_root / p.stem)
                for item in (extract_root / p.stem).rglob("*"):
                    if item.is_file():
                        extracted.append(item)
            else:
                extracted.append(p)
        return extracted

    def run_import(
        self,
        local_input: Path | None = None,
        limit: int | None = None,
        resume: bool = True,
    ) -> ImportSummary:
        """Execute the full 12-step ingestion lifecycle with license gating & resume."""
        source = self.repo.get_source(self.source_id)
        if source is None:
            raise KeyError(f"Source '{self.source_id}' is not registered in source_registry.")

        self.license_gate.require_ingestion_allowed(source)

        if not self.connect():
            raise ConnectionError(f"Failed to connect to source '{self.source_id}'.")

        meta = self.fetch_metadata()
        ckpt = self.load_checkpoint() if resume else {"processed_hashes": [], "processed_paths": []}
        resumed = bool(resume and ckpt.get("processed_hashes"))

        acquired = self.acquire_files(local_input=local_input, limit=limit)
        files = self.extract_archives(acquired)

        summary = ImportSummary(
            source_id=self.source_id,
            dataset_name=source.dataset_name,
            source_version=str(meta.get("version", source.source_version)),
            source_commit=meta.get("commit", source.source_commit),
            resumed_from_checkpoint=resumed,
        )

        processed_hashes = set(ckpt.get("processed_hashes", []))
        for file_path in files:
            summary.imported_count += 1
            try:
                sha = compute_sha256(file_path)
                if sha in processed_hashes or self.repo.get_artifact_by_sha256(sha) is not None:
                    summary.skipped_duplicates += 1
                    continue

                # Copy immutable original to raw_dir if it came from outside raw_dir
                raw_copy = self.raw_dir / file_path.name
                if file_path.resolve() != raw_copy.resolve():
                    shutil.copy2(file_path, raw_copy)

                artifact = self.store.store_immutable_file(
                    source_file=raw_copy,
                    source_id=self.source_id,
                    category_subdir="original_projects",
                    detected_format=file_path.suffix.lstrip(".").lower() or self.default_format,
                    licence_info=f"{source.licence_type} | {source.attribution_requirements}",
                    repo_commit=summary.source_commit,
                    original_relative_path=file_path.name,
                )
                summary.artifact_ids.append(artifact.artifact_id)
                summary.accepted_count += 1
                processed_hashes.add(sha)
            except Exception as exc:
                self.logger.error("Failed importing %s: %s", file_path, exc)
                summary.rejected_count += 1
                summary.errors.append(f"{file_path.name}: {exc}")

        self.save_checkpoint({"processed_hashes": sorted(processed_hashes)})
        self.repo.update_source_stats(
            source_id=self.source_id,
            imported=summary.imported_count,
            accepted=summary.accepted_count,
            rejected=summary.rejected_count,
            status="IMPORTED" if not summary.errors else "IMPORTED_WITH_ERRORS",
            commit=summary.source_commit,
        )
        return summary
