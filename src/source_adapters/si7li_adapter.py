"""Si7li/LTspice analog circuit source adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.base import BaseSourceAdapter
from src.source_adapters.helpers import collect_local_files


class Si7liAdapter(BaseSourceAdapter):
    source_id = "si7li_ltspice"
    raw_subdir = "masala_chai"
    default_format = "asc"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        return {"version": "1.0", "commit": "si7li-v1", "format": "asc/cir/jsonl"}

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        target = local_input if local_input is not None else self.raw_dir
        return collect_local_files(target, (".asc", ".cir", ".net", ".jsonl", ".zip"), limit)
