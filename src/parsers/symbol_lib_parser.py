"""KiCad .kicad_sym symbol library parser."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kiutils.symbol import SymbolLib


def parse_symbol_library(sym_path: Path) -> dict[str, Any]:
    """Extract symbols and pin definitions from a .kicad_sym library."""
    lib = SymbolLib.from_file(str(sym_path))
    symbols: list[dict[str, Any]] = []
    for sym in getattr(lib, "symbols", []) or []:
        pins: list[dict[str, Any]] = []
        for unit in getattr(sym, "units", []) or []:
            for pin in getattr(unit, "pins", []) or []:
                pins.append({
                    "number": str(getattr(pin, "number", "")),
                    "name": str(getattr(pin, "name", "")),
                    "electrical_type": str(getattr(pin, "electricalType", "passive")),
                })
        for pin in getattr(sym, "pins", []) or []:
            pins.append({
                "number": str(getattr(pin, "number", "")),
                "name": str(getattr(pin, "name", "")),
                "electrical_type": str(getattr(pin, "electricalType", "passive")),
            })
        props = {p.key: p.value for p in (getattr(sym, "properties", []) or [])}
        symbols.append({
            "name": str(getattr(sym, "entryName", "")),
            "pins": pins,
            "properties": props,
        })
    return {"file": str(sym_path), "symbol_count": len(symbols), "symbols": symbols}
