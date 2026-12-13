"""BOM CSV and XML parser."""

from __future__ import annotations

import csv
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


def parse_bom_file(bom_path: Path) -> list[dict[str, Any]]:
    """Parse BOM from CSV or KiCad XML export."""
    suffix = bom_path.suffix.lower()
    if suffix == ".csv":
        with bom_path.open("r", encoding="utf-8", newline="") as fh:
            return [dict(row) for row in csv.DictReader(fh)]
    if suffix == ".xml":
        tree = ET.parse(str(bom_path))
        root = tree.getroot()
        rows: list[dict[str, Any]] = []
        for comp in root.findall(".//comp"):
            rows.append({
                "ref": comp.attrib.get("ref", ""),
                "value": (comp.findtext("value") or "").strip(),
                "footprint": (comp.findtext("footprint") or "").strip(),
            })
        return rows
    return []
