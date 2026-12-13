"""Official KiCad symbol & footprint libraries source adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.base import BaseSourceAdapter
from src.source_adapters.helpers import collect_local_files


class KicadLibraryAdapter(BaseSourceAdapter):
    source_id = "kicad_libraries"
    raw_subdir = "components"
    default_format = "kicad_sym"
    default_kicad_sym_dir = Path("D:/pcb ds/tools/KiCad/10.0/share/kicad/symbols")

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        return {"version": "10.0", "commit": "kicad-10.0-official", "format": "kicad_sym/kicad_mod"}

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".kicad_sym", ".kicad_mod", ".zip"), limit)
        existing = collect_local_files(self.raw_dir, (".kicad_sym", ".kicad_mod"), limit)
        if existing:
            return existing
        if self.default_kicad_sym_dir.exists():
            return collect_local_files(self.default_kicad_sym_dir, (".kicad_sym",), limit or 5)
        return []
