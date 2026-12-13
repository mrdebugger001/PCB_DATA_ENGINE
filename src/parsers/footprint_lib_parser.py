"""KiCad .kicad_mod footprint parser."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kiutils.footprint import Footprint


def parse_footprint_file(mod_path: Path) -> dict[str, Any]:
    """Extract pad count, pad numbers, and properties from a .kicad_mod footprint."""
    fp = Footprint.from_file(str(mod_path))
    pads = [
        {
            "number": str(getattr(p, "number", "")),
            "type": str(getattr(p, "type", "")),
            "shape": str(getattr(p, "shape", "")),
        }
        for p in (getattr(fp, "pads", []) or [])
    ]
    return {
        "file": str(mod_path),
        "entry_name": str(getattr(fp, "entryName", "")),
        "layer": str(getattr(fp, "layer", "F.Cu")),
        "pad_count": len(pads),
        "pads": pads,
    }
