"""Compile a SKiDL Python file into a complete KiCad 10 project (.kicad_pro, .kicad_sch, .net, .kicad_pcb, SVGs, ERC & DRC)."""

from __future__ import annotations

import argparse
import copy
import difflib
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

KICAD_SYM_DIR = Path(r"D:\pcb ds\tools\KiCad\10.0\share\kicad\symbols")
KICAD_FP_DIR = Path(r"D:\pcb ds\tools\KiCad\10.0\share\kicad\footprints")
KICAD_CLI = Path(r"D:\pcb ds\tools\KiCad\10.0\bin\kicad-cli.exe")

# Suppress missing-env warnings from SKiDL across KiCad versions
for _var in (
    "KICAD_SYMBOL_DIR",
    "KICAD6_SYMBOL_DIR",
    "KICAD7_SYMBOL_DIR",
    "KICAD8_SYMBOL_DIR",
    "KICAD9_SYMBOL_DIR",
    "KICAD10_SYMBOL_DIR",
):
    os.environ[_var] = str(KICAD_SYM_DIR)

LIB_ALIASES: dict[str, tuple[str, str | None]] = {
    "regulator_line": ("Regulator_Linear", None),
    "regulator_linear": ("Regulator_Linear", None),
    "resistor": ("Device", "R"),
    "res": ("Device", "R"),
    "capacitor": ("Device", "C"),
    "cap": ("Device", "C"),
    "inductor": ("Device", "L"),
    "ind": ("Device", "L"),
    "led": ("Device", "LED"),
    "diode": ("Device", "D"),
    "sensor_st": ("Sensor_Current", None),
    "sensor_bme280": ("Sensor_Humidity", None),
}

_SYMBOL_FILE_CACHE: dict[str, str] = {}


def _lib_has_symbol(lib_name: str, sym_name: str) -> bool:
    sym_file = KICAD_SYM_DIR / f"{lib_name}.kicad_sym"
    if not sym_file.exists():
        return False
    text = _SYMBOL_FILE_CACHE.get(lib_name)
    if text is None:
        text = sym_file.read_text(encoding="utf-8", errors="ignore")
        _SYMBOL_FILE_CACHE[lib_name] = text
    return f'(symbol "{sym_name}"' in text


def _find_lib_for_symbol(sym_name: str) -> str | None:
    if not sym_name or not KICAD_SYM_DIR.exists():
        return None
    for p in sorted(KICAD_SYM_DIR.glob("*.kicad_sym")):
        if _lib_has_symbol(p.stem, sym_name):
            return p.stem
    return None


def _resolve_symbol_lib_and_name(lib: str, name: str) -> tuple[str, str, str | None]:
    """Resolve LLM symbol-library names and footprint-as-symbol names against KiCad 10 .kicad_sym libraries."""
    if not KICAD_SYM_DIR.exists():
        return lib, name, None

    avail_libs = {p.stem: p.stem for p in KICAD_SYM_DIR.glob("*.kicad_sym")}
    if lib in avail_libs and _lib_has_symbol(lib, name):
        return lib, name, None

    alias = LIB_ALIASES.get(lib.lower())
    if alias:
        t_lib, t_sym = alias
        if t_lib in avail_libs:
            r_sym = t_sym or name
            if _lib_has_symbol(t_lib, r_sym):
                return t_lib, r_sym, f"Mapped '{lib}:{name}' -> '{t_lib}:{r_sym}'"

    # Handle connectors specified with footprint names like PinHeader_1x04_P2.54mm_Vertical
    combined = f"{lib} {name}".lower()
    if any(k in combined for k in ("connector", "pinheader", "header", "conn")):
        m = re.search(r"(\d+)\s*[xX]\s*(\d+)", name)
        if m:
            cand = f"Conn_{int(m.group(1)):02d}x{int(m.group(2)):02d}"
            if _lib_has_symbol("Connector_Generic", cand):
                return "Connector_Generic", cand, f"Mapped connector '{lib}:{name}' -> 'Connector_Generic:{cand}'"
            if _lib_has_symbol("Connector", f"{cand}_Pin"):
                return "Connector", f"{cand}_Pin", f"Mapped connector '{lib}:{name}' -> 'Connector:{cand}_Pin'"

    # Search all installed KiCad 10 symbol libraries for the exact symbol name (e.g., IC:MCP2551-I-SN -> Interface_CAN_LIN)
    found_lib = _find_lib_for_symbol(name)
    if found_lib:
        return found_lib, name, f"Resolved symbol library '{lib}:{name}' -> '{found_lib}:{name}'"

    if lib in avail_libs:
        return lib, name, None

    close = difflib.get_close_matches(lib, list(avail_libs.keys()), n=1, cutoff=0.75)
    if close:
        return close[0], name, f"Fuzzy-matched symbol library '{lib}' -> '{close[0]}'"

    return lib, name, None


def _load_flattened_symbol(lib_name: str, sym_name: str) -> Any | None:
    """Load a KiCad symbol from .kicad_sym and flatten any 'extends' parent inheritance."""
    from kiutils.symbol import SymbolLib

    sym_file = KICAD_SYM_DIR / f"{lib_name}.kicad_sym"
    if not sym_file.exists():
        return None
    lib = SymbolLib.from_file(str(sym_file))
    by_name = {s.entryName: s for s in lib.symbols}
    target = by_name.get(sym_name)
    if target is None:
        return None

    sym = copy.deepcopy(target)
    # Walk extends chain so derived symbols like AMS1117-3.3 get full units & pins
    cur = target
    while getattr(cur, "extends", None):
        parent_name = cur.extends
        parent = by_name.get(parent_name)
        if parent is None:
            break
        if not sym.units and parent.units:
            for u in parent.units:
                u_copy = copy.deepcopy(u)
                u_copy.entryName = sym_name
                sym.units.append(u_copy)
        if not sym.pins and parent.pins:
            sym.pins = copy.deepcopy(parent.pins)
        cur = parent

    sym.extends = None
    sym.entryName = f"{lib_name}:{sym_name}"
    return sym


def _collect_symbol_pins(sym_obj: Any) -> list[tuple[str, float, float, float]]:
    """Return list of (pin_number, local_x, local_y, angle) from a kiutils Symbol."""
    pins: list[tuple[str, float, float, float]] = []
    for u in getattr(sym_obj, "units", []) or []:
        for p in getattr(u, "pins", []) or []:
            pins.append((str(p.number), float(p.position.X), float(p.position.Y), float(p.position.angle or 0.0)))
    for p in getattr(sym_obj, "pins", []) or []:
        pins.append((str(p.number), float(p.position.X), float(p.position.Y), float(p.position.angle or 0.0)))
    return pins


def _outward_stub(angle_deg: float, length: float = 5.08) -> tuple[float, float]:
    """Compute sheet-space outward wire stub delta (dx, dy) from a KiCad symbol pin angle."""
    ang = int(round(angle_deg)) % 360
    if ang == 0:
        return (-length, 0.0)
    if ang == 180:
        return (length, 0.0)
    if ang == 90:
        return (0.0, length)
    if ang == 270:
        return (0.0, -length)
    return (length, 0.0)


def _generate_schematic(
    out_dir: Path,
    proj_name: str,
    parts_meta: list[dict[str, str]],
    pin_net_map: dict[tuple[str, str], tuple[int, str]],
) -> tuple[Path, Path | None]:
    """Build a valid KiCad 10 .kicad_sch with embedded lib_symbols, placed symbols, wires, and net labels."""
    from kiutils.items.common import Position, Property
    from kiutils.items.schitems import Connection, LocalLabel, SchematicSymbol
    from kiutils.schematic import Schematic

    sch = Schematic.create_new()
    sch.version = "20231120"
    sch.generator = "pcb_data_engine"

    added_lib_ids: set[str] = set()
    pin_defs_by_lib_id: dict[str, list[tuple[str, float, float, float]]] = {}

    for idx, pm in enumerate(parts_meta):
        ref = pm["ref"]
        val = pm["value"]
        fp = pm["footprint"]
        lib_name = pm["lib"]
        sym_name = pm["sym"]
        lib_id = f"{lib_name}:{sym_name}"

        if lib_id not in added_lib_ids:
            flat_sym = _load_flattened_symbol(lib_name, sym_name)
            if flat_sym is not None:
                sch.libSymbols.append(flat_sym)
                added_lib_ids.add(lib_id)
                pin_defs_by_lib_id[lib_id] = _collect_symbol_pins(flat_sym)

        # Place on 2.54mm schematic grid
        sx = round((76.2 + (idx % 3) * 63.5) / 2.54) * 2.54
        sy = round((76.2 + (idx // 3) * 50.8) / 2.54) * 2.54

        sym = SchematicSymbol()
        sym.libId = lib_id
        sym.position = Position(X=sx, Y=sy, angle=0)
        sym.unit = 1
        sym.uuid = str(uuid.uuid4())
        sym.inBom = True
        sym.onBoard = True
        sym.properties = [
            Property(key="Reference", value=ref, id=0, position=Position(X=sx + 5.08, Y=sy - 2.54, angle=0)),
            Property(key="Value", value=val, id=1, position=Position(X=sx + 5.08, Y=sy + 2.54, angle=0)),
            Property(key="Footprint", value=fp, id=2, position=Position(X=sx, Y=sy, angle=0)),
        ]
        sch.schematicSymbols.append(sym)

        for pnum, px, py, p_ang in pin_defs_by_lib_id.get(lib_id, []):
            if (ref, pnum) not in pin_net_map:
                continue
            _, net_name = pin_net_map[(ref, pnum)]
            tip_x = round(sx + px, 4)
            tip_y = round(sy - py, 4)
            dx, dy = _outward_stub(p_ang, 5.08)
            end_x = round(tip_x + dx, 4)
            end_y = round(tip_y + dy, 4)

            wire = Connection(
                type="wire",
                points=[Position(X=tip_x, Y=tip_y), Position(X=end_x, Y=end_y)],
                uuid=str(uuid.uuid4()),
            )
            sch.graphicalItems.append(wire)
            lbl = LocalLabel(
                text=net_name,
                position=Position(X=end_x, Y=end_y, angle=0),
                uuid=str(uuid.uuid4()),
            )
            sch.labels.append(lbl)

    sch_path = out_dir / f"{proj_name}.kicad_sch"
    sch.to_file(str(sch_path))

    # Render schematic SVG via kicad-cli
    sch_svg: Path | None = None
    if KICAD_CLI.exists():
        subprocess.run(
            [str(KICAD_CLI), "sch", "export", "svg", "--exclude-drawing-sheet", "-o", str(out_dir), str(sch_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        candidate = out_dir / f"{proj_name}.svg"
        renamed = out_dir / f"{proj_name}_sch.svg"
        if candidate.exists():
            candidate.replace(renamed)
            sch_svg = renamed
    return sch_path, sch_svg


def compile_skidl_to_kicad(skidl_py: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    proj_name = skidl_py.stem

    import skidl
    from skidl import ERC, KICAD9, generate_netlist, reset

    reset()
    skidl.set_default_tool(KICAD9)
    if hasattr(skidl, "config"):
        skidl.config.query_backup_lib = False
    if str(KICAD_SYM_DIR) not in skidl.lib_search_paths[KICAD9]:
        skidl.lib_search_paths[KICAD9].append(str(KICAD_SYM_DIR))

    orig_part_cls = skidl.Part
    alias_notes: list[str] = []
    instantiated_parts: list[dict[str, str]] = []

    class ResolvingPart(orig_part_cls):  # type: ignore[misc,valid-type]
        def __init__(self, lib: Any = None, name: Any = None, *args: Any, **kwargs: Any) -> None:
            if isinstance(lib, str) and isinstance(name, str) and "part_defn" not in kwargs:
                r_lib, r_name, note = _resolve_symbol_lib_and_name(lib, name)
                if note:
                    alias_notes.append(note)
                super().__init__(r_lib, r_name, *args, **kwargs)
                instantiated_parts.append({
                    "ref": str(getattr(self, "ref", kwargs.get("ref", ""))),
                    "value": str(getattr(self, "value", kwargs.get("value", r_name))),
                    "footprint": str(getattr(self, "footprint", kwargs.get("footprint", ""))),
                    "lib": r_lib,
                    "sym": r_name,
                })
            else:
                super().__init__(lib, name, *args, **kwargs)

    skidl.Part = ResolvingPart  # type: ignore[misc]
    prev_cwd = Path.cwd()
    os.chdir(out_dir)
    try:
        ns = runpy.run_path(str(skidl_py), run_name="__not_main__", init_globals={"Part": ResolvingPart})
        if "build_circuit" in ns and callable(ns["build_circuit"]):
            ns["build_circuit"]()
        ERC()
        net_path = out_dir / f"{proj_name}.net"
        generate_netlist(file_=str(net_path), track_abs_path=True)
    except Exception:
        os.chdir(prev_cwd)
        if out_dir.exists() and not any(out_dir.glob("*.net")):
            shutil.rmtree(out_dir, ignore_errors=True)
        raise
    finally:
        skidl.Part = orig_part_cls
        if Path.cwd() != prev_cwd:
            os.chdir(prev_cwd)

    for sklib in out_dir.glob("*_sklib.py"):
        sklib.unlink(missing_ok=True)

    from kiutils.board import Board
    from kiutils.items.common import Net as KNet, Position
    from kiutils.items.gritems import GrLine
    from src.parsers.netlist_parser import parse_kicad_netlist
    from src.validation.kicad_cli import KicadCliRunner

    net_data = parse_kicad_netlist(net_path)
    pro_path = out_dir / f"{proj_name}.kicad_pro"
    pro_path.write_text(json.dumps({"meta": {"filename": pro_path.name, "version": 1}}), encoding="utf-8")

    pin_net_map: dict[tuple[str, str], tuple[int, str]] = {}
    net_num_by_name: dict[str, int] = {}
    for idx, n in enumerate(net_data["nets"], start=1):
        net_num_by_name[n["name"]] = idx
        for node in n["nodes"]:
            pin_net_map[(node["ref"], str(node["pin"]))] = (idx, n["name"])

    # 1. Generate Schematic (.kicad_sch) + SVG + ERC
    sch_path, sch_svg = _generate_schematic(out_dir, proj_name, instantiated_parts, pin_net_map)
    cli_runner = KicadCliRunner(str(KICAD_CLI))
    erc_rep = cli_runner.run_erc(sch_path, out_dir / f"{proj_name}_erc.json")

    # 2. Generate 2-Layer PCB Layout (.kicad_pcb) + SVG + DRC
    board = Board.create_new()
    board.nets = [KNet(number=0, name="")]
    for nname, idx in net_num_by_name.items():
        board.nets.append(KNet(number=idx, name=nname))

    corners = [(100.0, 100.0), (160.0, 100.0), (160.0, 140.0), (100.0, 140.0)]
    for i in range(4):
        s, e = corners[i], corners[(i + 1) % 4]
        board.graphicItems.append(GrLine(start=Position(X=s[0], Y=s[1]), end=Position(X=e[0], Y=e[1]), layer="Edge.Cuts"))

    skidl_text = skidl_py.read_text(encoding="utf-8")
    part_fp_by_ref = {p["ref"]: p["footprint"] for p in instantiated_parts}
    for idx, comp in enumerate(net_data["components"]):
        ref = comp["ref"]
        fp_id = part_fp_by_ref.get(ref) or _find_footprint_for_ref(skidl_text, ref)
        fp_obj = _load_kicad_footprint(fp_id)
        fp_obj.position = Position(X=112.0 + (idx % 4) * 12.0, Y=115.0 + (idx // 4) * 12.0, angle=0.0)
        if isinstance(fp_obj.properties, dict):
            fp_obj.properties["Reference"] = ref
            fp_obj.properties["Value"] = comp["value"]
        for item in getattr(fp_obj, "graphicItems", []) or []:
            if getattr(item, "type", "") == "reference":
                item.text = ref
            elif getattr(item, "type", "") == "value":
                item.text = comp["value"]
        for pad in getattr(fp_obj, "pads", []) or []:
            pnum = str(getattr(pad, "number", ""))
            if (ref, pnum) in pin_net_map:
                n_num, n_name = pin_net_map[(ref, pnum)]
                pad.net = KNet(number=n_num, name=n_name)
        board.footprints.append(fp_obj)

    pcb_path = out_dir / f"{proj_name}.kicad_pcb"
    board.to_file(str(pcb_path))

    pcb_svg: Path | None = None
    if KICAD_CLI.exists():
        pcb_svg_candidate = out_dir / f"{proj_name}_pcb.svg"
        subprocess.run(
            [
                str(KICAD_CLI), "pcb", "export", "svg",
                "--layers", "F.Cu,B.Cu,F.SilkS,Edge.Cuts",
                "--page-size-mode", "2",
                "--exclude-drawing-sheet",
                "--mode-single",
                "-o", str(pcb_svg_candidate),
                str(pcb_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if pcb_svg_candidate.exists():
            pcb_svg = pcb_svg_candidate

    drc_rep = cli_runner.run_drc(pcb_path, out_dir / f"{proj_name}_drc.json")
    return {
        "skidl_file": str(skidl_py),
        "kicad_pro": str(pro_path),
        "kicad_sch": str(sch_path),
        "sch_svg": str(sch_svg) if sch_svg else None,
        "netlist_file": str(net_path),
        "kicad_pcb": str(pcb_path),
        "pcb_svg": str(pcb_svg) if pcb_svg else None,
        "component_count": len(net_data["components"]),
        "net_count": len(net_data["nets"]),
        "library_resolutions": alias_notes,
        "erc": erc_rep,
        "drc": drc_rep,
    }


def _find_footprint_for_ref(skidl_text: str, ref: str) -> str:
    m = re.search(rf'ref\s*=\s*["\']{re.escape(ref)}["\'][^)\n]*footprint\s*=\s*["\']([^"\']+)["\']', skidl_text)
    return m.group(1) if m else "Resistor_SMD:R_0603_1608Metric"


def _load_kicad_footprint(fp_id: str):
    from kiutils.footprint import Footprint

    if ":" in fp_id:
        lib, name = fp_id.split(":", 1)
        mod_path = KICAD_FP_DIR / f"{lib}.pretty" / f"{name}.kicad_mod"
        if mod_path.exists():
            return Footprint.from_file(str(mod_path))
    fallback = KICAD_FP_DIR / "Resistor_SMD.pretty" / "R_0603_1608Metric.kicad_mod"
    return Footprint.from_file(str(fallback))


def main() -> None:
    parser = argparse.ArgumentParser(description="Compile SKiDL .py to KiCad .kicad_sch, .net, and .kicad_pcb")
    parser.add_argument("skidl_file", type=Path, help="Path to SKiDL Python file")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output KiCad project directory")
    args = parser.parse_args()

    out = args.out_dir or (ROOT_DIR / "data" / "artifacts" / "compiled_kicad" / args.skidl_file.stem)
    res = compile_skidl_to_kicad(args.skidl_file.resolve(), out.resolve())
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
