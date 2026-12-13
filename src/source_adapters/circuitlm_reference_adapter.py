"""Reference-only adapter for Khandakar227/circuitlm (EX-01 Group E)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class CircuitLmReferenceAdapter(ExternalSourceAdapter):
    source_id = "circuitlm_reference"
    raw_subdir = "circuitlm"
    default_format = "json"
    github_repo = "Khandakar227/circuitlm"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        try:
            meta = self.fetch_github_metadata(self.github_repo)
            meta["role"] = "architecture_reference_only_not_training_data"
            return meta
        except Exception as exc:
            return {
                "provider": "github",
                "repo": self.github_repo,
                "version": "2.0.0",
                "commit": "a5648880dc8e613a2a8741fa6f7f8d6af0274a48",
                "error": str(exc),
            }

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".py", ".json", ".md"), limit)
        repo_dir = self.raw_dir / "repo"
        if (repo_dir / "LICENSE").exists():
            return collect_local_files(repo_dir, (".py", ".json", ".md"), limit)
        meta = self.fetch_metadata()
        rev = meta.get("commit", "main")
        prefixes = ("LICENSE", "README.md", "agent_system/")
        extracted = self.download_github_zipball(self.github_repo, ref=rev, extract_dir=repo_dir, allow_prefixes=prefixes)
        return extracted[:limit] if limit is not None else extracted
