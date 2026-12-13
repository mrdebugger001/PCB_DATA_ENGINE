"""Open-Schematics source adapter (KiCad schematic collection)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.base import BaseSourceAdapter
from src.source_adapters.helpers import collect_local_files, fetch_huggingface_sample


class OpenSchematicsAdapter(BaseSourceAdapter):
    source_id = "open_schematics"
    raw_subdir = "open_schematics"
    default_format = "kicad_sch"
    hf_repo_id = "b-d-e/Open-Schematics"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        return {"version": "1.0", "commit": "hf-open-schematics", "format": "kicad_sch/jsonl"}

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".kicad_sch", ".kicad_pcb", ".kicad_pro", ".jsonl", ".zip"), limit)
        existing = collect_local_files(self.raw_dir, (".kicad_sch", ".kicad_pcb", ".kicad_pro", ".jsonl"), limit)
        if existing:
            return existing
        token = self.authenticate("HF_TOKEN")
        out = self.raw_dir / "open_schematics_sample.jsonl"
        return [fetch_huggingface_sample(self.hf_repo_id, out, limit=limit or 10, token=token)]
