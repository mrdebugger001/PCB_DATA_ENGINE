"""tscircuit routing datasets source adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.base import BaseSourceAdapter
from src.source_adapters.helpers import collect_local_files


class TscircuitAdapter(BaseSourceAdapter):
    source_id = "tscircuit_routing"
    raw_subdir = "pcbworld"
    default_format = "json"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        return {"version": "1.0", "commit": "tscircuit-v1", "format": "json/jsonl"}

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        target = local_input if local_input is not None else self.raw_dir
        return collect_local_files(target, (".json", ".jsonl", ".tsx", ".zip"), limit)
