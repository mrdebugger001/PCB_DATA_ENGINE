"""JLCPCB/LCSC component catalogue source adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.base import BaseSourceAdapter
from src.source_adapters.helpers import collect_local_files


class LcscAdapter(BaseSourceAdapter):
    source_id = "lcsc_components"
    raw_subdir = "components"
    default_format = "csv"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        return {"version": "catalog", "commit": "lcsc-catalog", "format": "csv/json"}

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        target = local_input if local_input is not None else self.raw_dir
        return collect_local_files(target, (".csv", ".json", ".jsonl", ".zip"), limit)
