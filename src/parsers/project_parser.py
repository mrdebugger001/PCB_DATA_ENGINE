"""KiCad .kicad_pro project configuration and .kicad_dru design rule parsers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def parse_kicad_project(pro_path: Path) -> dict[str, Any]:
    """Parse .kicad_pro JSON settings."""
    with pro_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return {"file": str(pro_path), "settings": data}


def parse_design_rules(dru_path: Path) -> dict[str, Any]:
    """Parse .kicad_dru custom design rules text."""
    text = dru_path.read_text(encoding="utf-8")
    return {"file": str(dru_path), "raw_text": text, "rule_lines": [ln.strip() for ln in text.splitlines() if ln.strip()]}
