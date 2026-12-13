"""BCX-07: Deterministic hierarchical KiCad 10 schematic and SKiDL builder."""

from __future__ import annotations

import math
import subprocess
import uuid
from pathlib import Path
from typing import Any

from src.board_ir.schemas import BoardSystemIR
from src.circuit_ir.schemas import ComponentIR, PinIR, ProjectIR


# Nine mandatory schematic hierarchy sections in canonical engineering order.
HIERARCHY_SECTIONS: list[tuple[str, str, str]] = [
    ("power_entry", "01_power_input", "1. Power Input & Protection"),
    ("power_conversion", "02_power_regulation", "2. Power Regulation"),
    ("controller", "03_main_controller", "3. Main Controller"),
    ("clock", "04_clock_and_reset", "4. Clock and Reset"),
    ("programming", "05_programming_and_debug", "5. Programming and Debug"),
    ("communication", "06_communication_interfaces", "6. Communication Interfaces"),
    ("analog", "07_analog_inputs", "7. Analog Inputs"),
    ("digital_io", "08_digital_io", "8. Digital Inputs/Outputs"),
    ("connectors", "09_connectors_and_expansion", "9. Connectors and Expansion"),
]

_ZONE_ALIAS_MAP: dict[str, str] = {
    "power_entry": "power_entry",
    "power_input": "power_entry",
    "power_conversion": "power_conversion",
    "power_regulation": "power_conversion",
    "controller": "controller",
    "mcu": "controller",
    "clock": "clock",
    "reset": "clock",
    "clock_reset": "clock",
    "programming": "programming",
    "debug": "programming",
    "communication": "communication",
    "comm": "communication",
    "analog": "analog",
    "afe": "analog",
    "digital_io": "digital_io",
    "io": "digital_io",
    "connectors": "connectors",
    "expansion": "connectors",
}


def _det_uuid(seed_str: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"abae-v3:{seed_str}"))


def _snap_grid(val: float, grid: float = 2.54) -> float:
    return round(round(val / grid) * grid, 4)


def _fmt(val: float) -> str:
    return f"{val:.4f}".rstrip("0").rstrip(".") or "0"


def _esc(text: str) -> str:
    return (
        str(text)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", " ")
    )


def board_to_project_ir(board: BoardSystemIR) -> ProjectIR:
    """Convert BoardSystemIR to V1 ProjectIR cleanly without mutating original."""
    return ProjectIR(
        project_id=board.board_id,
        project_name=board.board_name,
        family_id=board.parent_board_id or board.board_family,
        source_id=board.source_id,
        source_licence=board.source_licence,
        original_kicad_version="10.0",
        spec=board.circuit_spec,
        components=board.components,
        nets=board.nets,
        connections=board.connections,
        board=board.board_layout,
        validation=board.legacy_validation,
        provenance={
            "board_family": board.board_family,
            "parent_board_id": board.parent_board_id,
            "board_revision": board.board_revision,
            **board.provenance,
        },
    )


def board_to_skidl(board: BoardSystemIR, output_path: Path | None = None) -> str:
    """Generate deterministic SKiDL representation matching BoardSystemIR."""
    lines: list[str] = [
        f'"""SKiDL representation for {board.board_name} ({board.board_id})."""',
        "from skidl import Net, Part, generate_netlist",
        "",
        "def build_circuit():",
        f"    # Board family: {board.board_family} | Spec: {_esc(board.description)}",
    ]

    net_vars: dict[str, str] = {}
    for net in sorted(board.nets, key=lambda n: n.net_name):
        safe_var = "net_" + "".join(ch if ch.isalnum() else "_" for ch in net.net_name)
        if safe_var in net_vars.values():
            safe_var = f"{safe_var}_{len(net_vars)}"
        net_vars[net.net_name] = safe_var
        lines.append(f'    {safe_var} = Net("{_esc(net.net_name)}")')

    lines.append("")
    comp_vars: dict[str, str] = {}
    for comp in sorted(board.components, key=lambda c: c.ref):
        safe_comp = "part_" + "".join(ch if ch.isalnum() else "_" for ch in comp.ref)
        comp_vars[comp.ref] = safe_comp
        if ":" in comp.kicad_lib_id:
            lib, sym = comp.kicad_lib_id.split(":", 1)
        else:
            lib, sym = "Device", comp.kicad_lib_id or "R"
        val_or_mpn = comp.value or comp.mpn or sym
        lines.append(
            f'    {safe_comp} = Part("{_esc(lib)}", "{_esc(sym)}", ref="{_esc(comp.ref)}", '
            f'value="{_esc(val_or_mpn)}", footprint="{_esc(comp.footprint_id)}")'
        )

    lines.append("")
    # Group connections cleanly per net & endpoint to mirror netlist connectivity
    pin_attached: dict[str, list[tuple[str, str]]] = {}
    for conn in board.connections:
        pts = pin_attached.setdefault(conn.net_name, [])
        ep1 = (conn.from_ref, conn.from_pin)
        ep2 = (conn.to_ref, conn.to_pin)
        if ep1 not in pts:
            pts.append(ep1)
        if ep2 not in pts:
            pts.append(ep2)

    for net_name in sorted(pin_attached):
        var_name = net_vars.get(net_name)
        if not var_name:
            safe_var = "net_" + "".join(ch if ch.isalnum() else "_" for ch in net_name)
            lines.append(f'    {safe_var} = Net("{_esc(net_name)}")')
            var_name = safe_var
        for ref, pin in pin_attached[net_name]:
            c_var = comp_vars.get(ref)
            if c_var:
                lines.append(f'    {var_name} += {c_var}["{_esc(pin)}"]')

    lines.extend([
        "",
        'if __name__ == "__main__":',
        "    build_circuit()",
        "    generate_netlist()",
        "",
    ])
    code = "\n".join(lines)
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(code, encoding="utf-8")
    return code


def _classify_component_section(comp: ComponentIR) -> str:
    zone = str(comp.properties.get("zone", "")).strip().lower()
    if zone in _ZONE_ALIAS_MAP:
        return _ZONE_ALIAS_MAP[zone]
    ref_u = comp.ref.upper()
    if ref_u.startswith(("F", "D_ESD", "J_DC")):
        return "power_entry"
    if "LDO" in ref_u or "BUCK" in ref_u or ref_u.startswith("VREF"):
        return "power_conversion"
    if ref_u.startswith("Y"):
        return "clock"
    if "SWD" in ref_u or "JTAG" in ref_u or "PROG" in ref_u:
        return "programming"
    if "CAN" in ref_u or "485" in ref_u or "TXB" in ref_u:
        return "communication"
    if ref_u.startswith("J"):
        return "connectors"
    return "controller"


def _pin_to_kicad_etype(comp: ComponentIR, pin: PinIR, allow_power_out: bool) -> str:
    roles = set(pin.roles)
    if "power_out" in roles and allow_power_out:
        return "power_out"
    if "power_in" in roles or "ground" in roles:
        return "power_in"
    # Electro-mechanical connectors and discretes expose passive terminals to avoid ERC input/output collisions
    if comp.ref.upper().startswith(("J", "R", "C", "L", "F", "D", "Q", "Y")):
        return "passive"
    if "bidirectional" in roles or "i2c_sda" in roles or "i2c_scl" in roles or "usb_dp" in roles or "usb_dm" in roles or "reset" in roles:
        return "bidirectional"
    is_spi_slave = comp.ref.upper().startswith(("U_FL", "U_SENS", "U_MEM")) or str(comp.canonical_id or "").startswith(("MEM-", "SENS-"))
    if is_spi_slave:
        if "spi_miso" in roles:
            return "output"
        if "spi_mosi" in roles or "spi_sck" in roles or "spi_cs" in roles:
            return "input"
    if "analog_input" in roles or "digital_input" in roles or "uart_rx" in roles or "spi_miso" in roles:
        return "input"
    if "digital_output" in roles or "uart_tx" in roles or "spi_mosi" in roles or "spi_sck" in roles or "spi_cs" in roles:
        return "output"
    return "passive"


def _build_component_symbol_sexpr(
    lib_id: str,
    comp: ComponentIR,
    pin_etypes: dict[str, str],
) -> tuple[str, dict[str, tuple[float, float, float]]]:
    """Build deterministic box symbol S-expression in local 2.54mm coordinates.

    Returns `(lib_symbol_sexpr, pin_offset_map)` where `pin_offset_map[pin_num] = (rel_x, rel_y, angle_deg)`.
    In KiCad schematics, pin Y axis in symbol space is UP (+Y) while schematic sheet space is DOWN (+Y),
    so local schematic sheet offset from component origin `(cx, cy)` is `(pin_x, -pin_y)`.
    """
    pins = comp.pins or [PinIR(pin_id=f"{comp.ref}.1", pin_number="1", pin_name="1")]
    n_pins = len(pins)
    left_count = math.ceil(n_pins / 2)
    right_count = n_pins - left_count
    rows = max(left_count, right_count, 1)

    pitch = 2.54
    stub_len = 2.54
    half_h = _snap_grid(max(2.54, ((rows - 1) * pitch) / 2.0 + 2.54), 2.54)
    half_w = _snap_grid(7.62 if n_pins <= 4 else 10.16, 2.54)

    pin_offsets: dict[str, tuple[float, float, float]] = {}
    pin_lines: list[str] = []

    top_sym_y = _snap_grid(((left_count - 1) * pitch) / 2.0, 2.54) if left_count > 1 else 0.0
    for idx, p in enumerate(pins[:left_count]):
        sym_y = _snap_grid(top_sym_y - idx * pitch, 2.54)
        sym_x = _snap_grid(-(half_w + stub_len), 2.54)
        etype = pin_etypes.get(p.pin_number, "passive")
        pin_offsets[p.pin_number] = (sym_x, -sym_y, 180.0)
        pin_lines.append(
            f'      (pin {etype} line (at {_fmt(sym_x)} {_fmt(sym_y)} 0) (length {_fmt(stub_len)})\n'
            f'        (name "{_esc(p.pin_name)}" (effects (font (size 1.016 1.016))))\n'
            f'        (number "{_esc(p.pin_number)}" (effects (font (size 1.016 1.016))))\n'
            f'      )'
        )

    top_right_y = _snap_grid(((right_count - 1) * pitch) / 2.0, 2.54) if right_count > 1 else 0.0
    for idx, p in enumerate(pins[left_count:]):
        sym_y = _snap_grid(top_right_y - idx * pitch, 2.54)
        sym_x = _snap_grid(half_w + stub_len, 2.54)
        etype = pin_etypes.get(p.pin_number, "passive")
        pin_offsets[p.pin_number] = (sym_x, -sym_y, 0.0)
        pin_lines.append(
            f'      (pin {etype} line (at {_fmt(sym_x)} {_fmt(sym_y)} 180) (length {_fmt(stub_len)})\n'
            f'        (name "{_esc(p.pin_name)}" (effects (font (size 1.016 1.016))))\n'
            f'        (number "{_esc(p.pin_number)}" (effects (font (size 1.016 1.016))))\n'
            f'      )'
        )

    ref_prefix = "".join(ch for ch in comp.ref if ch.isalpha()) or "U"
    ref_y = _snap_grid(half_h + 2.54, 2.54)
    val_y = _snap_grid(-(half_h + 2.54), 2.54)

    sym_short = lib_id.split(":", 1)[1] if ":" in lib_id else lib_id
    sym_sexpr = "\n".join([
        f'    (symbol "{_esc(lib_id)}"',
        "      (pin_names (offset 1.016))",
        "      (exclude_from_sim no)",
        "      (in_bom yes)",
        "      (on_board yes)",
        f'      (property "Reference" "{_esc(ref_prefix)}" (at 0 {_fmt(ref_y)} 0) (effects (font (size 1.27 1.27))))',
        f'      (property "Value" "{_esc(comp.value or comp.mpn or comp.ref)}" (at 0 {_fmt(val_y)} 0) (effects (font (size 1.27 1.27))))',
        f'      (property "Footprint" "{_esc(comp.footprint_id)}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'      (symbol "{_esc(sym_short)}_0_1"',
        f'        (rectangle (start -{_fmt(half_w)} {_fmt(half_h)}) (end {_fmt(half_w)} -{_fmt(half_h)})',
        "          (stroke (width 0.254) (type default))",
        "          (fill (type background))",
        "        )",
        "      )",
        f'      (symbol "{_esc(sym_short)}_1_1"',
        *pin_lines,
        "      )",
        "    )",
    ])
    return sym_sexpr, pin_offsets


def _build_pwr_flag_symbol_sexpr() -> str:
    return "\n".join([
        '    (symbol "power:PWR_FLAG"',
        "      (power)",
        "      (pin_numbers (hide yes))",
        "      (pin_names (offset 0) (hide yes))",
        "      (exclude_from_sim no)",
        "      (in_bom yes)",
        "      (on_board yes)",
        '      (property "Reference" "#FLG" (at 0 1.905 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (property "Value" "PWR_FLAG" (at 0 3.81 0) (effects (font (size 1.27 1.27))))',
        '      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '      (symbol "PWR_FLAG_0_1"',
        "        (polyline (pts (xy 0 0) (xy 0 1.27) (xy -1.016 1.905) (xy 0 2.54) (xy 1.016 1.905) (xy 0 1.27))",
        "          (stroke (width 0) (type default)) (fill (type none)))",
        "      )",
        '      (symbol "PWR_FLAG_1_1"',
        "        (pin power_out line (at 0 0 90) (length 0)",
        '          (name "~" (effects (font (size 1.27 1.27))))',
        '          (number "1" (effects (font (size 1.27 1.27))))',
        "        )",
        "      )",
        "    )",
    ])


def _render_subsheet(
    board: BoardSystemIR,
    section_key: str,
    section_title: str,
    sheet_uuid: str,
    comps: list[ComponentIR],
    pin_to_net: dict[tuple[str, str], str],
    allowed_power_out: set[tuple[str, str]],
    pwr_flag_nets_here: list[str],
    sheet_path_str: str,
) -> tuple[str, set[str]]:
    """Render one functional KiCad 10 sub-sheet using global labels on exact pin stubs."""
    lib_symbols_list: list[str] = []
    pin_offset_lookup: dict[str, dict[str, tuple[float, float, float]]] = {}
    used_nets: set[str] = set()

    if pwr_flag_nets_here:
        lib_symbols_list.append(_build_pwr_flag_symbol_sexpr())

    for comp in sorted(comps, key=lambda c: c.ref):
        sym_lib_id = f"ABAE:{board.board_id}_{comp.ref}"
        etypes = {
            p.pin_number: _pin_to_kicad_etype(comp, p, (comp.ref, p.pin_number) in allowed_power_out)
            for p in comp.pins
        }
        sym_sexpr, p_offsets = _build_component_symbol_sexpr(sym_lib_id, comp, etypes)
        lib_symbols_list.append(sym_sexpr)
        pin_offset_lookup[comp.ref] = p_offsets

    instances: list[str] = []
    wires: list[str] = []
    labels: list[str] = []
    no_connects: list[str] = []

    col_step = 76.2
    row_step = 55.88
    start_x = 55.88
    start_y = 45.72

    for idx, comp in enumerate(sorted(comps, key=lambda c: c.ref)):
        col = idx % 3
        row = idx // 3
        cx = _snap_grid(start_x + col * col_step, 2.54)
        cy = _snap_grid(start_y + row * row_step, 2.54)
        sym_lib_id = f"ABAE:{board.board_id}_{comp.ref}"
        comp_uuid = _det_uuid(f"{board.board_id}:{section_key}:comp:{comp.ref}")
        n_pins = max(len(comp.pins), 1)
        half_h = _snap_grid(max(2.54, ((math.ceil(n_pins / 2) - 1) * 2.54) / 2.0 + 2.54), 2.54)
        ref_y = _snap_grid(cy - (half_h + 2.54), 2.54)
        val_y = _snap_grid(cy + (half_h + 2.54), 2.54)

        pin_uuid_lines = "\n".join(
            f'    (pin "{_esc(p.pin_number)}" (uuid "{_det_uuid(f"{board.board_id}:{comp.ref}:{p.pin_number}")}"))'
            for p in comp.pins
        )
        instances.append("\n".join([
            f'  (symbol (lib_id "{_esc(sym_lib_id)}") (at {_fmt(cx)} {_fmt(cy)} 0) (unit 1)',
            "    (exclude_from_sim no)",
            "    (in_bom yes)",
            "    (on_board yes)",
            "    (dnp no)",
            f'    (uuid "{comp_uuid}")',
            f'    (property "Reference" "{_esc(comp.ref)}" (at {_fmt(cx)} {_fmt(ref_y)} 0) (effects (font (size 1.27 1.27))))',
            f'    (property "Value" "{_esc(comp.value or comp.mpn or comp.ref)}" (at {_fmt(cx)} {_fmt(val_y)} 0) (effects (font (size 1.27 1.27))))',
            f'    (property "Footprint" "{_esc(comp.footprint_id)}" (at {_fmt(cx)} {_fmt(cy)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            '    (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            pin_uuid_lines,
            f'    (instances (project "{_esc(board.board_id)}" (path "{sheet_path_str}" (reference "{_esc(comp.ref)}") (unit 1))))',
            "  )",
        ]))

        offsets = pin_offset_lookup[comp.ref]
        for p in comp.pins:
            dx, dy, angle = offsets.get(p.pin_number, (0.0, 0.0, 0.0))
            px = _snap_grid(cx + dx, 2.54)
            py = _snap_grid(cy + dy, 2.54)
            net_name = pin_to_net.get((comp.ref, p.pin_number))
            if net_name:
                used_nets.add(net_name)
                stub_dir = -7.62 if angle == 180.0 else 7.62
                lx = _snap_grid(px + stub_dir, 2.54)
                ly = py
                wires.append(
                    f'  (wire (pts (xy {_fmt(px)} {_fmt(py)}) (xy {_fmt(lx)} {_fmt(ly)}))\n'
                    f'    (stroke (width 0) (type default)) (uuid "{_det_uuid(f"{board.board_id}:w:{comp.ref}:{p.pin_number}")}"))'
                )
                labels.append(
                    f'  (global_label "{_esc(net_name)}" (shape bidirectional) (at {_fmt(lx)} {_fmt(ly)} {int(angle)})\n'
                    f'    (effects (font (size 1.016 1.016)) (justify {"right" if angle == 180.0 else "left"}))\n'
                    f'    (uuid "{_det_uuid(f"{board.board_id}:gl:{comp.ref}:{p.pin_number}:{net_name}")}")\n'
                    f'  )'
                )
            else:
                no_connects.append(
                    f'  (no_connect (at {_fmt(px)} {_fmt(py)}) (uuid "{_det_uuid(f"{board.board_id}:nc:{comp.ref}:{p.pin_number}")}"))'
                )

    # Add PWR_FLAG symbols cleanly for power/GND rails that lack an IC power_out pin
    for f_idx, p_net in enumerate(pwr_flag_nets_here):
        fx = _snap_grid(25.4 + f_idx * 25.4, 2.54)
        fy = _snap_grid(180.34, 2.54)
        lx = _snap_grid(fx + 5.08, 2.54)
        flg_ref = f"#FLG{f_idx + 1:02d}"
        flg_uuid = _det_uuid(f"{board.board_id}:pwrflg:{section_key}:{p_net}")
        instances.append("\n".join([
            f'  (symbol (lib_id "power:PWR_FLAG") (at {_fmt(fx)} {_fmt(fy)} 0) (unit 1)',
            "    (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)",
            f'    (uuid "{flg_uuid}")',
            f'    (property "Reference" "{flg_ref}" (at {_fmt(fx)} {_fmt(fy - 2.54)} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'    (property "Value" "PWR_FLAG" (at {_fmt(fx)} {_fmt(fy - 5.08)} 0) (effects (font (size 1.27 1.27))))',
            '    (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            '    (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
            f'    (pin "1" (uuid "{_det_uuid(f"{flg_uuid}:1")}"))',
            f'    (instances (project "{_esc(board.board_id)}" (path "{sheet_path_str}" (reference "{flg_ref}") (unit 1))))',
            "  )",
        ]))
        wires.append(
            f'  (wire (pts (xy {_fmt(fx)} {_fmt(fy)}) (xy {_fmt(lx)} {_fmt(fy)}))\n'
            f'    (stroke (width 0) (type default)) (uuid "{_det_uuid(f"{flg_uuid}:w")}"))'
        )
        labels.append(
            f'  (global_label "{_esc(p_net)}" (shape bidirectional) (at {_fmt(lx)} {_fmt(fy)} 0)\n'
            f'    (effects (font (size 1.016 1.016)) (justify left))\n'
            f'    (uuid "{_det_uuid(f"{flg_uuid}:gl")}")\n'
            f'  )'
        )

    rails_summary = ", ".join(f"{r.net_name} ({r.nominal_v}V)" for r in board.power_tree.rails) or "N/A"
    note_text = _esc(
        f"SECTION: {section_title} | BOARD: {board.board_name} ({board.board_id}) | "
        f"POWER DOMAINS: {rails_summary} | STRATEGY: {board.power_tree.ground_strategy}"
    )

    content = "\n".join([
        "(kicad_sch",
        "  (version 20250114)",
        '  (generator "abae_v3")',
        '  (generator_version "1.0")',
        f'  (uuid "{sheet_uuid}")',
        '  (paper "A3")',
        "  (title_block",
        f'    (title "{_esc(board.board_name)} - {section_title}")',
        f'    (rev "{_esc(board.board_revision)}")',
        f'    (comment 1 "{note_text}")',
        "  )",
        f'  (text "{note_text}" (exclude_from_sim no) (at 20.32 20.32 0) (effects (font (size 1.27 1.27)) (justify left)) (uuid "{_det_uuid(f"{sheet_uuid}:note")}"))',
        "  (lib_symbols",
        *lib_symbols_list,
        "  )",
        *wires,
        *labels,
        *no_connects,
        *instances,
        "  (sheet_instances",
        '    (path "/" (page "1"))',
        "  )",
        ")",
        "",
    ])
    return content, used_nets


def generate_hierarchical_schematic(board: BoardSystemIR, output_dir: Path) -> dict[str, Any]:
    """Generate 9-section hierarchical KiCad 10 schematic, SKiDL, and project files."""
    output_dir.mkdir(parents=True, exist_ok=True)
    sheets_dir = output_dir / "sheets"
    sheets_dir.mkdir(parents=True, exist_ok=True)

    root_uuid = _det_uuid(f"{board.board_id}:root")

    # Map every (ref, pin_number) -> net_name
    pin_to_net: dict[tuple[str, str], str] = {}
    for conn in board.connections:
        pin_to_net.setdefault((conn.from_ref, conn.from_pin), conn.net_name)
        pin_to_net.setdefault((conn.to_ref, conn.to_pin), conn.net_name)

    # Identify at most ONE power_out driver pin per net (avoid KiCad ERC power_out+power_out collision)
    # and track which nets contain power_in pins without any power_out pin (require PWR_FLAG).
    net_power_out_candidates: dict[str, list[tuple[str, str]]] = {}
    net_has_power_in: set[str] = set()
    for comp in board.components:
        for pin in comp.pins:
            net_name = pin_to_net.get((comp.ref, pin.pin_number))
            if not net_name:
                continue
            if "power_out" in pin.roles:
                net_power_out_candidates.setdefault(net_name, []).append((comp.ref, pin.pin_number))
            if "power_in" in pin.roles or "ground" in pin.roles:
                net_has_power_in.add(net_name)

    allowed_power_out: set[tuple[str, str]] = {
        candidates[0] for candidates in net_power_out_candidates.values() if candidates
    }
    nets_needing_pwr_flag = sorted(
        net for net in net_has_power_in if not net_power_out_candidates.get(net)
    )

    # Bucket components into the 9 hierarchy sections
    section_comps: dict[str, list[ComponentIR]] = {sec_key: [] for sec_key, _, _ in HIERARCHY_SECTIONS}
    for comp in board.components:
        sec_key = _classify_component_section(comp)
        section_comps[sec_key].append(comp)

    sheet_blocks: list[str] = []
    sheet_files: dict[str, str] = {}

    for idx, (sec_key, fname, sec_title) in enumerate(HIERARCHY_SECTIONS):
        s_uuid = _det_uuid(f"{board.board_id}:sheet:{sec_key}")
        s_rel = f"sheets/{fname}.kicad_sch"
        s_path = output_dir / s_rel
        # Attach PWR_FLAG symbols to power_entry sheet (index 0) so all undriven rails get driven cleanly
        flags_here = nets_needing_pwr_flag if idx == 0 else []
        s_content, s_nets = _render_subsheet(
            board=board,
            section_key=sec_key,
            section_title=sec_title,
            sheet_uuid=s_uuid,
            comps=section_comps[sec_key],
            pin_to_net=pin_to_net,
            allowed_power_out=allowed_power_out,
            pwr_flag_nets_here=flags_here,
            sheet_path_str=f"/{root_uuid}/{s_uuid}",
        )
        s_path.write_text(s_content, encoding="utf-8")
        sheet_files[sec_key] = str(s_path)

        col = idx % 3
        row = idx // 3
        sx = _snap_grid(25.4 + col * 81.28, 2.54)
        sy = _snap_grid(45.72 + row * 40.64, 2.54)
        sw = _snap_grid(66.04, 2.54)
        sh = _snap_grid(25.4, 2.54)
        sheet_blocks.append("\n".join([
            f'  (sheet (at {_fmt(sx)} {_fmt(sy)}) (size {_fmt(sw)} {_fmt(sh)})',
            "    (exclude_from_sim no)",
            "    (in_bom yes)",
            "    (on_board yes)",
            "    (dnp no)",
            "    (fields_autoplaced yes)",
            "    (stroke (width 0.1524) (type solid))",
            "    (fill (color 248 250 252 1.0000))",
            f'    (uuid "{s_uuid}")',
            f'    (property "Sheetname" "{_esc(sec_title)}" (at {_fmt(sx)} {_fmt(sy - 1.27)} 0) (effects (font (size 1.27 1.27)) (justify left bottom)))',
            f'    (property "Sheetfile" "{_esc(s_rel)}" (at {_fmt(sx)} {_fmt(sy + sh + 2.54)} 0) (effects (font (size 1.016 1.016)) (justify left top)))',
            f'    (instances (project "{_esc(board.board_id)}" (path "/{root_uuid}" (page "{idx + 2}"))))',
            "  )",
        ]))

    rails_note = ", ".join(
        f"{r.net_name}={r.nominal_v}V(src={r.source_converter_id or 'EXT'})"
        for r in board.power_tree.rails
    )
    ifaces_note = ", ".join(sorted({s.interface_category for s in board.signal_map.signals})) or "GPIO"
    root_note = _esc(
        f"ABAE V3 Hierarchical Top Sheet | Family: {board.board_family} | "
        f"Power Rails: {rails_note} | Interfaces: {ifaces_note} | Components: {len(board.components)} | Nets: {len(board.nets)}"
    )

    root_sch_path = output_dir / f"{board.board_id}.kicad_sch"
    root_content = "\n".join([
        "(kicad_sch",
        "  (version 20250114)",
        '  (generator "abae_v3")',
        '  (generator_version "1.0")',
        f'  (uuid "{root_uuid}")',
        '  (paper "A3")',
        "  (title_block",
        f'    (title "{_esc(board.board_name)}")',
        f'    (rev "{_esc(board.board_revision)}")',
        f'    (comment 1 "{_esc(board.description)}")',
        f'    (comment 2 "Power Domains: {_esc(rails_note)}")',
        f'    (comment 3 "Source: {_esc(board.source_id)} ({_esc(board.source_licence)})")',
        "  )",
        f'  (text "{root_note}" (exclude_from_sim no) (at 25.4 25.4 0) (effects (font (size 1.524 1.524)) (justify left)) (uuid "{_det_uuid(f"{root_uuid}:note")}"))',
        "  (lib_symbols)",
        *sheet_blocks,
        "  (sheet_instances",
        f'    (path "/" (page "1"))',
        "  )",
        ")",
        "",
    ])
    root_sch_path.write_text(root_content, encoding="utf-8")

    # Minimal .kicad_pro project file linking schematic & future PCB
    pro_path = output_dir / f"{board.board_id}.kicad_pro"
    pro_path.write_text(
        '{"meta": {"filename": "' + f"{board.board_id}.kicad_pro" + '", "version": 1}}\n',
        encoding="utf-8",
    )

    skidl_path = output_dir / f"{board.board_id}_skidl.py"
    skidl_code = board_to_skidl(board, skidl_path)

    return {
        "root_schematic": str(root_sch_path),
        "project_file": str(pro_path),
        "skidl_file": str(skidl_path),
        "skidl_code": skidl_code,
        "subsheets": sheet_files,
        "hierarchy_sections": [title for _, _, title in HIERARCHY_SECTIONS],
        "pwr_flag_nets": nets_needing_pwr_flag,
    }


def verify_schematic_netlist_parity(
    root_sch_path: Path,
    board: BoardSystemIR,
    kicad_cli_path: str = "D:/pcb ds/tools/KiCad/10.0/bin/kicad-cli.exe",
) -> dict[str, Any]:
    """Export netlist via kicad-cli and verify pin-level connectivity matches BoardSystemIR."""
    if not Path(kicad_cli_path).exists() or not root_sch_path.exists():
        return {"status": "UNCHECKED", "reason": "kicad-cli or schematic missing"}

    netlist_out = root_sch_path.with_suffix(".net")
    proc = subprocess.run(
        [
            kicad_cli_path,
            "sch",
            "export",
            "netlist",
            "--format",
            "kicadsexpr",
            "--output",
            str(netlist_out),
            str(root_sch_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not netlist_out.exists():
        return {"status": "FAIL", "reason": proc.stderr.strip() or "netlist export failed"}

    # Parse KiCad sexpr netlist nodes cleanly for (net (code ...) (name "...") (node (ref "...") (pin "...") ...))
    import re

    txt = netlist_out.read_text(encoding="utf-8")
    sch_net_pins: dict[str, set[tuple[str, str]]] = {}
    net_blocks = re.split(r'\(net\s+\(code\s+"[^"]+"\)', txt)[1:]
    for blk in net_blocks:
        m_name = re.search(r'\(name\s+"([^"]+)"\)', blk)
        if not m_name:
            continue
        raw_name = m_name.group(1).lstrip("/")
        if raw_name.startswith("unconnected-"):
            continue
        nodes = {
            (r, p)
            for r, p in re.findall(r'\(node\s+\(ref\s+"([^"]+)"\)\s+\(pin\s+"([^"]+)"\)', blk)
            if not r.startswith("#")
        }
        if nodes:
            sch_net_pins.setdefault(raw_name, set()).update(nodes)

    expected_net_pins: dict[str, set[tuple[str, str]]] = {}
    for conn in board.connections:
        s = expected_net_pins.setdefault(conn.net_name, set())
        s.add((conn.from_ref, conn.from_pin))
        s.add((conn.to_ref, conn.to_pin))

    missing_nets = sorted(set(expected_net_pins) - set(sch_net_pins))
    mismatched_nets: list[str] = []
    for net_name, exp_pts in expected_net_pins.items():
        got_pts = sch_net_pins.get(net_name, set())
        if got_pts != exp_pts:
            mismatched_nets.append(f"{net_name}: expected {len(exp_pts)} pins, got {len(got_pts)}")

    passed = not missing_nets and not mismatched_nets
    return {
        "status": "PASS" if passed else "FAIL",
        "netlist_path": str(netlist_out),
        "expected_net_count": len(expected_net_pins),
        "schematic_net_count": len(sch_net_pins),
        "missing_nets": missing_nets,
        "mismatched_nets": mismatched_nets,
    }
