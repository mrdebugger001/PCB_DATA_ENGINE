"""PCB-Bench evaluation dataset source adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.base import BaseSourceAdapter
from src.source_adapters.helpers import collect_local_files


class PcbBenchAdapter(BaseSourceAdapter):
    source_id = "pcb_bench"
    raw_subdir = "pcb_bench"
    default_format = "jsonl"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        return {"version": "1.0", "commit": "pcb-bench-v1", "format": "jsonl/json"}

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        target = local_input if local_input is not None else self.raw_dir
        return collect_local_files(target, (".jsonl", ".json", ".parquet", ".zip"), limit)
