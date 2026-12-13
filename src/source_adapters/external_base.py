"""Resumable streaming external acquisition base adapter (EX-02)."""

from __future__ import annotations

import json
import os
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.source_adapters.base import BaseSourceAdapter, ImportSummary
from src.storage import compute_sha256


class ExternalSourceAdapter(BaseSourceAdapter):
    """Base adapter implementing EX-02 resumable streaming, hashing, license manifests, and reporting."""

    use_external_raw: bool = True
    github_repo: str | None = None
    hf_repo_id: str | None = None

    def __init__(self, config: EngineConfig, repo: RegistryRepository) -> None:
        super().__init__(config, repo)

    @property
    def raw_dir(self) -> Path:
        base = self.config.external_raw_dir if self.use_external_raw else self.config.raw_dir
        target = base / (self.raw_subdir or self.source_id)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _http_headers(self, token_env_var: str | None = None) -> dict[str, str]:
        headers = {"User-Agent": "PCB-Data-Engine/2.0"}
        tok = self.authenticate(token_env_var) if token_env_var else None
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        return headers

    def fetch_hf_metadata(self, repo_id: str) -> dict[str, Any]:
        """Retrieve Hugging Face dataset metadata without downloading full shards."""
        from huggingface_hub import HfApi

        token = self.authenticate("HF_TOKEN")
        api = HfApi(token=token)
        info = api.dataset_info(repo_id, files_metadata=True)
        files = [
            {"filename": s.rfilename, "size": s.size}
            for s in (info.siblings or [])
        ]
        card = getattr(info, "card_data", None)
        card_license = getattr(card, "license", None) if card else None
        return {
            "provider": "huggingface",
            "repo_id": repo_id,
            "version": "2.0.0",
            "commit": getattr(info, "sha", None) or "unknown",
            "license": card_license,
            "file_count": len(files),
            "total_bytes": sum(f["size"] or 0 for f in files),
            "files": files,
        }

    def fetch_github_metadata(self, owner_repo: str) -> dict[str, Any]:
        """Retrieve GitHub repository metadata and HEAD commit SHA."""
        headers = self._http_headers("GITHUB_TOKEN")
        with httpx.Client(timeout=30.0, follow_redirects=True, headers=headers) as client:
            r = client.get(f"https://api.github.com/repos/{owner_repo}")
            r.raise_for_status()
            data = r.json()
            branch = data.get("default_branch", "main")
            cr = client.get(f"https://api.github.com/repos/{owner_repo}/commits/{branch}")
            commit_sha = cr.json().get("sha") if cr.status_code == 200 else branch
        return {
            "provider": "github",
            "repo": owner_repo,
            "version": "2.0.0",
            "commit": commit_sha,
            "default_branch": branch,
            "license": (data.get("license") or {}).get("spdx_id"),
            "size_kb": data.get("size", 0),
        }

    def stream_download_resumable(
        self,
        url: str,
        dest_path: Path,
        token_env_var: str | None = None,
        expected_size: int | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Stream a remote file to disk with .part resume and SHA-256 verification."""
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        if dest_path.exists() and not force:
            if expected_size is None or dest_path.stat().st_size == expected_size:
                return {
                    "path": dest_path,
                    "url": url,
                    "sha256": compute_sha256(dest_path),
                    "size_bytes": dest_path.stat().st_size,
                    "resumed": False,
                    "skipped_existing": True,
                }

        part_path = dest_path.with_suffix(dest_path.suffix + ".part")
        existing_bytes = part_path.stat().st_size if part_path.exists() and not force else 0
        headers = self._http_headers(token_env_var)
        if existing_bytes > 0:
            headers["Range"] = f"bytes={existing_bytes}-"

        resumed = False
        with httpx.Client(timeout=120.0, follow_redirects=True) as client:
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code == 416 and existing_bytes > 0 and expected_size == existing_bytes:
                    part_path.replace(dest_path)
                    return {
                        "path": dest_path,
                        "url": url,
                        "sha256": compute_sha256(dest_path),
                        "size_bytes": dest_path.stat().st_size,
                        "resumed": True,
                        "skipped_existing": False,
                    }
                resp.raise_for_status()
                mode = "ab" if (resp.status_code == 206 and existing_bytes > 0) else "wb"
                resumed = mode == "ab"
                with part_path.open(mode) as fh:
                    for chunk in resp.iter_bytes(chunk_size=131072):
                        if chunk:
                            fh.write(chunk)

        if expected_size is not None and part_path.stat().st_size != expected_size:
            raise IOError(
                f"Downloaded size mismatch for {dest_path.name}: "
                f"got {part_path.stat().st_size}, expected {expected_size}"
            )
        part_path.replace(dest_path)
        return {
            "path": dest_path,
            "url": url,
            "sha256": compute_sha256(dest_path),
            "size_bytes": dest_path.stat().st_size,
            "resumed": resumed,
            "skipped_existing": False,
        }

    def download_hf_file(
        self,
        repo_id: str,
        filename: str,
        revision: str = "main",
        expected_size: int | None = None,
    ) -> dict[str, Any]:
        """Download a single Hugging Face dataset file via resumable HTTPS streaming."""
        url = f"https://huggingface.co/datasets/{repo_id}/resolve/{revision}/{filename}"
        dest = self.raw_dir / filename
        return self.stream_download_resumable(url, dest, token_env_var="HF_TOKEN", expected_size=expected_size)

    def download_github_zipball(
        self,
        owner_repo: str,
        ref: str = "main",
        extract_dir: Path | None = None,
        allow_prefixes: tuple[str, ...] | None = None,
    ) -> list[Path]:
        """Download a GitHub repository zipball safely and selectively extract permitted paths."""
        zip_path = self.raw_dir / f"{owner_repo.replace('/', '_')}_{ref[:12]}.zip"
        url = f"https://api.github.com/repos/{owner_repo}/zipball/{ref}"
        self.stream_download_resumable(url, zip_path, token_env_var="GITHUB_TOKEN")

        target_root = extract_dir or (self.raw_dir / "repo")
        target_root.mkdir(parents=True, exist_ok=True)
        extracted: list[Path] = []
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                parts = Path(member.filename).parts
                rel_parts = parts[1:] if len(parts) > 1 else parts
                rel_path = Path(*rel_parts)
                rel_posix = rel_path.as_posix()
                if ".." in rel_parts:
                    continue
                if allow_prefixes and not any(rel_posix.startswith(p) or rel_posix == p for p in allow_prefixes):
                    continue
                dest = target_root / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.exists():
                    with zf.open(member, "r") as src_fh, dest.open("wb") as dst_fh:
                        shutil.copyfileobj(src_fh, dst_fh)
                extracted.append(dest)
        return extracted

    def write_license_and_ingestion_metadata(
        self,
        source_meta: dict[str, Any],
        acquired_files: list[Path],
        summary: ImportSummary,
    ) -> None:
        """Attach immutable license metadata and detailed ingestion report in raw_dir."""
        source = self.repo.get_source(self.source_id)
        lic_payload = {
            "source_id": self.source_id,
            "dataset_name": source.dataset_name if source else self.source_id,
            "original_url": source.original_url if source else "",
            "licence_type": source.licence_type if source else "",
            "licensing_status": source.licensing_status if source else "",
            "attribution_requirements": source.attribution_requirements if source else "",
            "source_commit": summary.source_commit,
            "attached_at": datetime.now(timezone.utc).isoformat(),
            "remote_metadata": source_meta,
        }
        (self.raw_dir / "license_metadata.json").write_text(
            json.dumps(lic_payload, indent=2, default=str),
            encoding="utf-8",
        )
        rep_payload = {
            "summary": summary.model_dump(),
            "files": [
                {
                    "relative_path": f.relative_to(self.raw_dir).as_posix() if f.is_relative_to(self.raw_dir) else f.name,
                    "size_bytes": f.stat().st_size if f.exists() else 0,
                    "sha256": compute_sha256(f) if f.exists() else "",
                }
                for f in acquired_files
            ],
        }
        (self.raw_dir / "ingestion_report.json").write_text(
            json.dumps(rep_payload, indent=2, default=str),
            encoding="utf-8",
        )

    def run_import(
        self,
        local_input: Path | None = None,
        limit: int | None = None,
        resume: bool = True,
    ) -> ImportSummary:
        """Execute full resumable ingestion while preserving nested relative paths under raw_dir."""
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
        processed_paths = set(ckpt.get("processed_paths", []))
        for file_path in files:
            if file_path.name in {"license_metadata.json", "ingestion_report.json"}:
                continue
            summary.imported_count += 1
            try:
                sha = compute_sha256(file_path)
                if sha in processed_hashes or self.repo.get_artifact_by_sha256(sha) is not None:
                    summary.skipped_duplicates += 1
                    continue

                if file_path.resolve().is_relative_to(self.raw_dir.resolve()):
                    raw_copy = file_path
                    rel_name = file_path.relative_to(self.raw_dir).as_posix()
                else:
                    rel_name = file_path.name
                    raw_copy = self.raw_dir / rel_name
                    raw_copy.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(file_path, raw_copy)

                artifact = self.store.store_immutable_file(
                    source_file=raw_copy,
                    source_id=self.source_id,
                    category_subdir="original_projects",
                    detected_format=file_path.suffix.lstrip(".").lower() or self.default_format,
                    licence_info=f"{source.licence_type} | {source.attribution_requirements}",
                    repo_commit=summary.source_commit,
                    original_relative_path=rel_name,
                )
                summary.artifact_ids.append(artifact.artifact_id)
                summary.accepted_count += 1
                processed_hashes.add(sha)
                processed_paths.add(rel_name)
            except Exception as exc:
                self.logger.error("Failed importing %s: %s", file_path, exc)
                summary.rejected_count += 1
                summary.errors.append(f"{file_path.name}: {exc}")

        self.save_checkpoint({
            "source_commit": summary.source_commit,
            "processed_hashes": sorted(processed_hashes),
            "processed_paths": sorted(processed_paths),
        })
        self.write_license_and_ingestion_metadata(meta, files, summary)
        self.repo.update_source_stats(
            source_id=self.source_id,
            imported=summary.imported_count,
            accepted=summary.accepted_count,
            rejected=summary.rejected_count,
            status="IMPORTED" if not summary.errors else "IMPORTED_WITH_ERRORS",
            commit=summary.source_commit,
        )
        return summary
