"""KiCad .net S-expression netlist parser."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def parse_kicad_netlist(net_path: Path) -> dict[str, Any]:
    """Parse components and nets from a KiCad .net S-expression file."""
    text = net_path.read_text(encoding="utf-8", errors="replace")

    components: list[dict[str, Any]] = []
    comp_pattern = re.compile(
        r'\(comp\s+\(ref\s+"?([^"\s\)]+)"?\)\s*\(value\s+"?([^"\)]*)"?\)',
        re.MULTILINE,
    )
    for m in comp_pattern.finditer(text):
        components.append({"ref": m.group(1), "value": m.group(2).strip()})

    nets: list[dict[str, Any]] = []
    net_block_pattern = re.compile(r'\(net\s+\(code\s+"?(\d+)"?\)\s+\(name\s+"?([^"\)]+)"?\)')
    node_pattern = re.compile(r'\(node\s+\(ref\s+"?([^"\s\)]+)"?\)\s+\(pin\s+"?([^"\s\)]+)"?\)')

    net_matches = list(net_block_pattern.finditer(text))
    for i, nm in enumerate(net_matches):
        start = nm.end()
        end = net_matches[i + 1].start() if i + 1 < len(net_matches) else len(text)
        block = text[start:end]
        nodes = [{"ref": nd.group(1), "pin": nd.group(2)} for nd in node_pattern.finditer(block)]
        nets.append({"code": int(nm.group(1)), "name": nm.group(2), "nodes": nodes})

    return {"file": str(net_path), "components": components, "nets": nets}
