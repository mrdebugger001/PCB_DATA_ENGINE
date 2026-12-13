"""Isolated KiCad schematic API runtime & validator for microsoft/SchGen_dataset (EX-04)."""

from __future__ import annotations

import ast
import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kiutils.schematic import Schematic

from src.external_pipelines.kicad_symbol_catalog import KicadSymbolCatalog
from src.external_pipelines.skidl_sandbox import extract_python_code
from src.parsers.schematic_parser import parse_kicad_schematic

SCHGEN_API_FUNCTIONS = frozenset({
    "add_schematic_symbol",
    "get_pin_location",
    "add_label",
    "connect_pins",
    "write_out_all_wires",
})

_FORBIDDEN_IMPORTS = frozenset({
    "subprocess", "socket", "http", "urllib", "requests", "httpx", "shutil", "ctypes", "pickle"
})


def inspect_schgen_ast(code: str) -> dict[str, Any]:
    """Statically verify SchGen Python syntax, imports, and KiCad schematic API usage."""
    if not code:
        return {"syntax_ok": False, "safe": False, "error": "empty_code"}
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return {"syntax_ok": False, "safe": False, "error": f"SyntaxError: {exc.msg} (line {exc.lineno})"}

    api_calls: dict[str, int] = {fn: 0 for fn in SCHGEN_API_FUNCTIONS}
    unsafe_reasons: list[str] = []
    symbol_refs: list[dict[str, str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _FORBIDDEN_IMPORTS:
                    unsafe_reasons.append(f"forbidden_import:{alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            root = mod.split(".")[0]
            if root in _FORBIDDEN_IMPORTS:
                unsafe_reasons.append(f"forbidden_import_from:{mod}")
        elif isinstance(node, ast.Call):
            fn = ""
            if isinstance(node.func, ast.Name):
                fn = node.func.id
            elif isinstance(node.func, ast.Attribute):
                fn = node.func.attr
            if fn in {"eval", "exec", "open", "system", "popen", "__import__"}:
                unsafe_reasons.append(f"forbidden_call:{fn}")
            if fn in api_calls:
                api_calls[fn] += 1
            if fn == "add_schematic_symbol":
                kw = {
                    k.arg: k.value.value
                    for k in node.keywords
                    if k.arg and isinstance(k.value, ast.Constant)
                }
                args = [a.value for a in node.args if isinstance(a, ast.Constant)]
                lib = str(kw.get("symbol_lib", args[0] if len(args) > 0 else ""))
                sym = str(kw.get("symbol_name", args[1] if len(args) > 1 else ""))
                ref = str(kw.get("reference", ""))
                val = str(kw.get("value", ""))
                symbol_refs.append({"lib": lib, "symbol": sym, "ref": ref, "value": val})

    uses_api = api_calls["add_schematic_symbol"] > 0
    return {
        "syntax_ok": True,
        "safe": len(unsafe_reasons) == 0,
        "unsafe_reasons": unsafe_reasons,
        "uses_schgen_api": uses_api,
        "api_calls": api_calls,
        "symbols_ast": symbol_refs,
    }


@dataclass
class _SchGenContext:
    symbols: list[dict[str, Any]] = field(default_factory=list)
    labels: list[dict[str, Any]] = field(default_factory=list)
    connections: list[tuple[str, str, str, str]] = field(default_factory=list)
    wires_written: bool = False
    ref_map: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add_schematic_symbol(
        self,
        symbol_lib: str = "",
        symbol_name: str = "",
        pos_x: float = 100.0,
        pos_y: float = 100.0,
        reference: str = "U1",
        value: str = "",
        rotation: float = 0.0,
        mirror: str | None = None,
    ) -> None:
        rec = {
            "symbol_lib": str(symbol_lib),
            "symbol_name": str(symbol_name),
            "pos_x": float(pos_x),
            "pos_y": float(pos_y),
            "reference": str(reference),
            "value": str(value or symbol_name),
            "rotation": float(rotation),
            "mirror": mirror,
            "uuid": str(uuid.uuid4()),
        }
        self.symbols.append(rec)
        self.ref_map[rec["reference"]] = rec

    def get_pin_location(self, symbol_ref: str, pin_name: str = "1") -> tuple[float, float]:
        sym = self.ref_map.get(str(symbol_ref))
        if sym is None:
            return (100.0, 100.0)
        # Deterministic pin offset around symbol center for layout/wire emission
        h = sum(ord(c) for c in str(pin_name))
        dx = 5.08 if (h % 2 == 0) else -5.08
        dy = ((h % 5) - 2) * 2.54
        return (sym["pos_x"] + dx, sym["pos_y"] + dy)

    def add_label(
        self,
        label_pos: list[float] | tuple[float, float],
        label_text: str,
        label_ref: str,
        label_type: str = "input",
        text_orient: str = "left",
    ) -> None:
        px = float(label_pos[0]) if len(label_pos) >= 1 else 0.0
        py = float(label_pos[1]) if len(label_pos) >= 2 else 0.0
        rec = {
            "label_pos": [px, py],
            "label_text": str(label_text),
            "label_ref": str(label_ref),
            "label_type": str(label_type),
            "text_orient": str(text_orient),
            "uuid": str(uuid.uuid4()),
        }
        self.labels.append(rec)
        self.ref_map[rec["label_ref"]] = {"pos_x": px, "pos_y": py, "is_label": True, "text": rec["label_text"]}

    def connect_pins(self, sym_a: str, pin_a: str, sym_b: str, pin_b: str) -> None:
        self.connections.append((str(sym_a), str(pin_a), str(sym_b), str(pin_b)))

    def write_out_all_wires(self) -> None:
        self.wires_written = True

    def check_spatial_violations(self) -> list[str]:
        violations: list[str] = []
        # A4 bounds: 0..297 x 0..210 (or 210x297 per SchGen system prompt)
        for s in self.symbols:
            x, y = s["pos_x"], s["pos_y"]
            if x < -10 or x > 310 or y < -10 or y > 310:
                violations.append(f"out_of_sheet_bounds:{s['reference']}({x},{y})")
        # Pairwise center overlap check (< 2.0 mm collision)
        for i in range(len(self.symbols)):
            for j in range(i + 1, len(self.symbols)):
                a, b = self.symbols[i], self.symbols[j]
                if abs(a["pos_x"] - b["pos_x"]) < 1.5 and abs(a["pos_y"] - b["pos_y"]) < 1.5:
                    violations.append(f"symbol_overlap:{a['reference']}~{b['reference']}")
        return violations

    def to_kicad_sch_text(self) -> str:
        """Emit a KiCad 8/9/10 compatible S-expression .kicad_sch file."""
        lines = [
            "(kicad_sch",
            "\t(version 20231120)",
            '\t(generator "schgen_runtime")',
            '\t(generator_version "2.0")',
            f'\t(uuid "{uuid.uuid4()}")',
            '\t(paper "A4")',
            "\t(lib_symbols)",
        ]
        for s in self.symbols:
            lib_id = f"{s['symbol_lib']}:{s['symbol_name']}" if s["symbol_lib"] else s["symbol_name"]
            val_esc = s["value"].replace('"', '\\"')
            ref_esc = s["reference"].replace('"', '\\"')
            lines.extend([
                "\t(symbol",
                f'\t\t(lib_id "{lib_id}")',
                f"\t\t(at {s['pos_x']:.3f} {s['pos_y']:.3f} {int(s['rotation'])})",
                "\t\t(unit 1)",
                "\t\t(in_bom yes)",
                "\t\t(on_board yes)",
                f'\t\t(uuid "{s["uuid"]}")',
                f'\t\t(property "Reference" "{ref_esc}" (at {s["pos_x"]:.3f} {s["pos_y"] - 2:.3f} 0))',
                f'\t\t(property "Value" "{val_esc}" (at {s["pos_x"]:.3f} {s["pos_y"] + 2:.3f} 0))',
                "\t)",
            ])
        for lbl in self.labels:
            lx, ly = lbl["label_pos"]
            txt = lbl["label_text"].replace('"', '\\"')
            lines.extend([
                f'\t(global_label "{txt}"',
                f'\t\t(shape {lbl["label_type"] if lbl["label_type"] in {"input","output","bidirectional","passive"} else "bidirectional"})',
                f"\t\t(at {lx:.3f} {ly:.3f} 0)",
                f'\t\t(uuid "{lbl["uuid"]}")',
                "\t)",
            ])
        for sym_a, pin_a, sym_b, pin_b in self.connections:
            ax, ay = self.get_pin_location(sym_a, pin_a)
            bx, by = self.get_pin_location(sym_b, pin_b)
            lines.extend([
                "\t(wire",
                "\t\t(pts",
                f"\t\t\t(xy {ax:.3f} {ay:.3f})",
                f"\t\t\t(xy {bx:.3f} {by:.3f})",
                "\t\t)",
                f'\t\t(uuid "{uuid.uuid4()}")',
                "\t)",
            ])
        lines.append(")")
        return "\n".join(lines) + "\n"


def execute_schgen_in_memory(
    code: str,
    catalog: KicadSymbolCatalog,
    sch_out_path: Path | None = None,
) -> dict[str, Any]:
    """Execute SchGen Python code in restricted namespace with a deterministic KiCad schematic API."""
    ast_info = inspect_schgen_ast(code)
    if not ast_info["syntax_ok"] or not ast_info["safe"] or not ast_info["uses_schgen_api"]:
        return {
            "valid": False,
            "ast_info": ast_info,
            "error": ast_info.get("error") or "ast_or_api_check_failed",
        }

    # Strip the `os.environ['PROJECT_PATH']` and `from modules.kicad_sch_interface import *` prelude safely
    cleaned_lines = []
    for line in code.splitlines():
        stripped = line.strip()
        if (
            stripped.startswith("PROJECT_PATH")
            or "kicad_sch_interface" in stripped
            or stripped.startswith("sys.path.append")
            or stripped in {"import sys", "import os"}
        ):
            continue
        cleaned_lines.append(line)
    cleaned_code = "\n".join(cleaned_lines)

    ctx = _SchGenContext()
    safe_builtins = {
        "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
        "enumerate": enumerate, "float": float, "int": int, "len": len,
        "list": list, "max": max, "min": min, "print": lambda *a, **kw: None,
        "range": range, "round": round, "set": set, "sorted": sorted,
        "str": str, "sum": sum, "tuple": tuple, "zip": zip,
        "True": True, "False": False, "None": None,
    }
    ns: dict[str, Any] = {
        "__builtins__": safe_builtins,
        "add_schematic_symbol": ctx.add_schematic_symbol,
        "get_pin_location": ctx.get_pin_location,
        "add_label": ctx.add_label,
        "connect_pins": ctx.connect_pins,
        "write_out_all_wires": ctx.write_out_all_wires,
    }
    try:
        exec(compile(cleaned_code, "<schgen_sandbox>", "exec"), ns, ns)
    except Exception as exc:
        return {"valid": False, "ast_info": ast_info, "error": f"exec_error:{type(exc).__name__}:{exc}"}

    if not ctx.symbols:
        return {"valid": False, "ast_info": ast_info, "error": "zero_symbols_generated"}

    # Validate library references against KiCad 10 catalog
    lib_resolved = sum(
        1 for s in ctx.symbols if catalog.has_symbol(s["symbol_lib"], s["symbol_name"])
    )
    lib_ratio = lib_resolved / len(ctx.symbols)

    # Check connection reference completeness (every connect_pins endpoint refers to an added symbol or label)
    missing_refs = [
        (sa, sb)
        for sa, _, sb, _ in ctx.connections
        if sa not in ctx.ref_map or sb not in ctx.ref_map
    ]

    # Build netlist equivalence from labels + connections
    nets_adj: dict[str, set[str]] = {}
    for sa, pa, sb, pb in ctx.connections:
        nets_adj.setdefault(f"{sa}.{pa}", set()).add(f"{sb}.{pb}")
        nets_adj.setdefault(f"{sb}.{pb}", set()).add(f"{sa}.{pa}")

    spatial_violations = ctx.check_spatial_violations()

    # Emit .kicad_sch and parse back with kiutils to verify schematic syntax validity!
    sch_text = ctx.to_kicad_sch_text()
    kiutils_ok = False
    parsed_sch: dict[str, Any] = {}
    try:
        if sch_out_path is not None:
            sch_out_path.parent.mkdir(parents=True, exist_ok=True)
            sch_out_path.write_text(sch_text, encoding="utf-8")
            parsed_sch = parse_kicad_schematic(sch_out_path)
            kiutils_ok = len(parsed_sch.get("symbols", [])) + len(parsed_sch.get("power_symbols", [])) >= len(ctx.symbols)
        else:
            sch_obj = Schematic.from_sexpr(sch_text)  # type: ignore[attr-defined]
            kiutils_ok = len(getattr(sch_obj, "schematicSymbols", []) or []) == len(ctx.symbols)
    except Exception:
        # Fallback if kiutils version uses from_file only
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False, encoding="utf-8") as tf:
            tf.write(sch_text)
            tmp_p = Path(tf.name)
        try:
            parsed_sch = parse_kicad_schematic(tmp_p)
            kiutils_ok = len(parsed_sch.get("symbols", [])) + len(parsed_sch.get("power_symbols", [])) >= len(ctx.symbols)
        finally:
            tmp_p.unlink(missing_ok=True)

    valid = (
        kiutils_ok
        and len(missing_refs) == 0
        and len(ctx.connections) > 0
        and ctx.wires_written
    )
    return {
        "valid": valid,
        "ast_info": ast_info,
        "symbol_count": len(ctx.symbols),
        "label_count": len(ctx.labels),
        "connection_count": len(ctx.connections),
        "wires_written": ctx.wires_written,
        "lib_resolution_ratio": round(lib_ratio, 3),
        "missing_connection_refs": missing_refs,
        "spatial_violations": spatial_violations,
        "kiutils_valid": kiutils_ok,
        "symbols": ctx.symbols,
        "labels": ctx.labels,
        "connections": ctx.connections,
    }
