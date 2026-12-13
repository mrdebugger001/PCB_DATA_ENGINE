"""SchGen Dataset source adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.base import BaseSourceAdapter
from src.source_adapters.helpers import collect_local_files, fetch_huggingface_sample


class SchGenAdapter(BaseSourceAdapter):
    source_id = "schgen"
    raw_subdir = "schgen"
    default_format = "jsonl"
    hf_repo_id = "schgen"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        return {"version": "1.0", "commit": "schgen-v1", "format": "jsonl/kicad_sch"}

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".jsonl", ".json", ".kicad_sch", ".zip"), limit)
        existing = collect_local_files(self.raw_dir, (".jsonl", ".json", ".kicad_sch"), limit)
        if existing:
            return existing
        token = self.authenticate("HF_TOKEN")
        out = self.raw_dir / "schgen_sample.jsonl"
        return [fetch_huggingface_sample(self.hf_repo_id, out, limit=limit or 10, token=token)]
