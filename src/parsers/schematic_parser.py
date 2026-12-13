"""KiCad .kicad_sch schematic parser using kiutils."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kiutils.schematic import Schematic


def parse_kicad_schematic(sch_path: Path) -> dict[str, Any]:
    """Extract symbols, pins, wires, labels, power symbols, and hierarchical sheets."""
    sch = Schematic.from_file(str(sch_path))

    symbols: list[dict[str, Any]] = []
    power_symbols: list[dict[str, Any]] = []
    lib_symbols_pins: dict[str, list[dict[str, Any]]] = {}

    for lib_sym in getattr(sch, "libSymbols", []) or []:
        pins_info: list[dict[str, Any]] = []
        for unit in getattr(lib_sym, "units", []) or []:
            for pin in getattr(unit, "pins", []) or []:
                pins_info.append({
                    "pin_number": str(getattr(pin, "number", "")),
                    "pin_name": str(getattr(pin, "name", "")),
                    "electrical_type": str(getattr(pin, "electricalType", "passive")),
                })
        for pin in getattr(lib_sym, "pins", []) or []:
            pins_info.append({
                "pin_number": str(getattr(pin, "number", "")),
                "pin_name": str(getattr(pin, "name", "")),
                "electrical_type": str(getattr(pin, "electricalType", "passive")),
            })
        lib_symbols_pins[str(getattr(lib_sym, "entryName", ""))] = pins_info

    for sym in getattr(sch, "schematicSymbols", []) or []:
        props = {p.key: p.value for p in (getattr(sym, "properties", []) or [])}
        ref = props.get("Reference", "")
        val = props.get("Value", "")
        fp = props.get("Footprint", "")
        lib_id = str(getattr(sym, "libId", "") or getattr(sym, "entryName", ""))
        pos = getattr(sym, "position", None)
        x = float(getattr(pos, "X", 0.0)) if pos else 0.0
        y = float(getattr(pos, "Y", 0.0)) if pos else 0.0
        angle = float(getattr(pos, "angle", 0.0) or 0.0) if pos else 0.0

        pin_list = lib_symbols_pins.get(lib_id, [])
        if not pin_list:
            pin_list = [
                {"pin_number": str(p), "pin_name": str(p), "electrical_type": "passive"}
                for p in (getattr(sym, "pins", {}) or {}).keys()
            ]

        entry = {
            "ref": ref,
            "value": val,
            "footprint": fp,
            "lib_id": lib_id,
            "uuid": str(getattr(sym, "uuid", "") or ""),
            "position": {"x": x, "y": y, "angle": angle},
            "pins": pin_list,
            "properties": props,
        }
        if ref.startswith("#PWR") or lib_id.startswith("power:"):
            power_symbols.append(entry)
        else:
            symbols.append(entry)

    wires: list[dict[str, Any]] = []
    for item in getattr(sch, "graphicalItems", []) or []:
        if type(item).__name__ == "Connection" and getattr(item, "type", "") == "wire":
            pts = [{"x": float(p.X), "y": float(p.Y)} for p in (getattr(item, "points", []) or [])]
            wires.append({"points": pts, "uuid": str(getattr(item, "uuid", "") or "")})

    labels: list[dict[str, Any]] = []
    for lbl in getattr(sch, "labels", []) or []:
        pos = getattr(lbl, "position", None)
        labels.append({
            "text": str(getattr(lbl, "text", "")),
            "type": "local",
            "x": float(getattr(pos, "X", 0.0)) if pos else 0.0,
            "y": float(getattr(pos, "Y", 0.0)) if pos else 0.0,
        })
    for lbl in getattr(sch, "globalLabels", []) or []:
        pos = getattr(lbl, "position", None)
        labels.append({
            "text": str(getattr(lbl, "text", "")),
            "type": "global",
            "x": float(getattr(pos, "X", 0.0)) if pos else 0.0,
            "y": float(getattr(pos, "Y", 0.0)) if pos else 0.0,
        })

    sheets: list[dict[str, Any]] = []
    for sh in getattr(sch, "sheets", []) or []:
        sheets.append({
            "name": str(getattr(sh, "sheetName", "")),
            "file": str(getattr(sh, "fileName", "")),
            "uuid": str(getattr(sh, "uuid", "") or ""),
        })

    return {
        "file": str(sch_path),
        "kicad_version": str(getattr(sch, "version", "") or ""),
        "symbols": symbols,
        "power_symbols": power_symbols,
        "wires": wires,
        "labels": labels,
        "hierarchical_sheets": sheets,
    }
