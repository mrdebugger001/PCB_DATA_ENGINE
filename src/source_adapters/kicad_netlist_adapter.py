"""KiCad Netlist SFT source adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.base import BaseSourceAdapter
from src.source_adapters.helpers import collect_local_files, fetch_huggingface_sample


class KicadNetlistAdapter(BaseSourceAdapter):
    source_id = "kicad_netlist"
    raw_subdir = "kicad_netlist"
    default_format = "jsonl"
    hf_repo_id = "kicad-netlist-sft"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        return {"version": "1.0", "commit": "hf-kicad-netlist-sft", "format": "jsonl/net"}

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".jsonl", ".parquet", ".net", ".py", ".zip"), limit)
        existing = collect_local_files(self.raw_dir, (".jsonl", ".parquet", ".net", ".py"), limit)
        if existing:
            return existing
        token = self.authenticate("HF_TOKEN")
        out = self.raw_dir / "kicad_netlist_sample.jsonl"
        return [fetch_huggingface_sample(self.hf_repo_id, out, limit=limit or 10, token=token)]
