"""Indexes official KiCad 10 symbol and footprint libraries for O(1) validation."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_TOP_SYMBOL_RE = re.compile(r'^\t\(symbol\s+"([^"]+)"', re.MULTILINE)
_PIN_RE = re.compile(r'\(pin\s+([a-zA-Z0-9_]+)\s+[a-zA-Z0-9_]+.*?\(name\s+"([^"]*)".*?\(number\s+"([^"]*)"', re.DOTALL)


class KicadSymbolCatalog:
    """Fast cached lookup across official KiCad .kicad_sym and .pretty libraries."""

    def __init__(self, symbol_dir: Path, footprint_dir: Path, cache_path: Path | None = None) -> None:
        self.symbol_dir = symbol_dir
        self.footprint_dir = footprint_dir
        self.cache_path = cache_path
        self.symbols_by_lib: dict[str, set[str]] = {}
        self.footprints_by_lib: dict[str, set[str]] = {}
        self.all_symbol_names: set[str] = set()
        self.load_or_build()

    def load_or_build(self) -> None:
        if self.cache_path and self.cache_path.exists():
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            self.symbols_by_lib = {k: set(v) for k, v in data.get("symbols_by_lib", {}).items()}
            self.footprints_by_lib = {k: set(v) for k, v in data.get("footprints_by_lib", {}).items()}
            self.all_symbol_names = {s for syms in self.symbols_by_lib.values() for s in syms}
            return

        if self.symbol_dir.exists():
            for sym_file in sorted(self.symbol_dir.glob("*.kicad_sym")):
                lib_name = sym_file.stem
                text = sym_file.read_text(encoding="utf-8", errors="ignore")
                names = set(_TOP_SYMBOL_RE.findall(text))
                self.symbols_by_lib[lib_name] = names
                self.all_symbol_names.update(names)

        if self.footprint_dir.exists():
            for pretty_dir in sorted(self.footprint_dir.glob("*.pretty")):
                lib_name = pretty_dir.stem
                fps = {p.stem for p in pretty_dir.glob("*.kicad_mod")}
                self.footprints_by_lib[lib_name] = fps

        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "symbol_lib_count": len(self.symbols_by_lib),
                "symbol_count": sum(len(v) for v in self.symbols_by_lib.values()),
                "footprint_lib_count": len(self.footprints_by_lib),
                "footprint_count": sum(len(v) for v in self.footprints_by_lib.values()),
                "symbols_by_lib": {k: sorted(v) for k, v in self.symbols_by_lib.items()},
                "footprints_by_lib": {k: sorted(v) for k, v in self.footprints_by_lib.items()},
            }
            self.cache_path.write_text(json.dumps(payload), encoding="utf-8")

    def has_exact_symbol(self, lib: str, sym: str) -> bool:
        return bool(lib and sym and lib in self.symbols_by_lib and sym in self.symbols_by_lib[lib])

    def has_symbol(self, lib: str, sym: str) -> bool:
        if not lib and not sym:
            return False
        if lib in self.symbols_by_lib and sym in self.symbols_by_lib[lib]:
            return True
        # Handle KiCad library version/name evolution (e.g. Device:R vs R)
        return sym in self.all_symbol_names

    def has_footprint(self, fp_id: str) -> bool:
        if not fp_id:
            return False
        if ":" in fp_id:
            lib, fp = fp_id.split(":", 1)
            return fp in self.footprints_by_lib.get(lib, set())
        return any(fp_id in fps for fps in self.footprints_by_lib.values())

    def stats(self) -> dict[str, Any]:
        return {
            "symbol_libs": len(self.symbols_by_lib),
            "total_symbols": sum(len(v) for v in self.symbols_by_lib.values()),
            "footprint_libs": len(self.footprints_by_lib),
            "total_footprints": sum(len(v) for v in self.footprints_by_lib.values()),
        }
