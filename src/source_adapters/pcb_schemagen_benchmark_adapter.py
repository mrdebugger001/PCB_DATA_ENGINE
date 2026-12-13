"""External adapter for HZou9/PCBSchemaGen_v2 benchmarks, KG, and verifier (EX-02 / EX-06)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class PcbSchemaGenBenchmarkAdapter(ExternalSourceAdapter):
    source_id = "pcb_schemagen_v2"
    raw_subdir = "pcb_schemagen"
    default_format = "json"
    github_repo = "HZou9/PCBSchemaGen_v2"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        try:
            meta = self.fetch_github_metadata(self.github_repo)
            meta["code_license"] = "PolyForm-Noncommercial-1.0.0"
            meta["data_license"] = "MIT (LICENSE-DATA)"
            return meta
        except Exception as exc:
            return {
                "provider": "github",
                "repo": self.github_repo,
                "version": "2.0.0",
                "commit": "a4bf0b6925479c9ebe3b6e334315e7fc5dc38809",
                "error": str(exc),
            }

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".json", ".tsv", ".yaml", ".py", ".md", ".txt"), limit)

        repo_dir = self.raw_dir / "repo"
        if repo_dir.exists() and any(repo_dir.rglob("benchmark.tsv")):
            files = collect_local_files(repo_dir, (".json", ".tsv", ".yaml", ".py", ".md"), limit)
            return [f for f in files if f.name not in {"license_metadata.json", "ingestion_report.json"}]

        meta = self.fetch_metadata()
        rev = meta.get("commit", "main")
        prefixes = (
            "LICENSE",
            "LICENSE-DATA",
            "README.md",
            "CHANGELOG.md",
            "component.json",
            "kg.json",
            "kg_component.json",
            "benchmarks/",
            "kg/",
            "framework/",
        )
        extracted = self.download_github_zipball(self.github_repo, ref=rev, extract_dir=repo_dir, allow_prefixes=prefixes)
        return extracted[:limit] if limit is not None else extracted
