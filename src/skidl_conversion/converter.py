"""CircuitIR to SKiDL script generator and validator."""

from __future__ import annotations

from pathlib import Path

from src.circuit_ir.schemas import ProjectIR


def project_ir_to_skidl(ir: ProjectIR, output_path: Path) -> Path:
    """Generate a reproducible SKiDL Python script from canonical ProjectIR."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f'"""Auto-generated SKiDL representation for {ir.project_name} ({ir.project_id})."""',
        "from skidl import Part, Net, generate_netlist, KICAD9",
        "",
        "def build_circuit():",
    ]
    for net in ir.nets:
        var = _safe_var(f"net_{net.net_name}")
        lines.append(f'    {var} = Net("{net.net_name}")')
    lines.append("")
    for comp in ir.components:
        var = _safe_var(f"part_{comp.ref}")
        lib = comp.kicad_lib_id.split(":")[0] if ":" in comp.kicad_lib_id else "Device"
        sym = comp.kicad_lib_id.split(":")[1] if ":" in comp.kicad_lib_id else (comp.value or "R")
        fp = comp.footprint_id or ""
        lines.append(
            f'    {var} = Part("{lib}", "{sym}", ref="{comp.ref}", value="{comp.value}", footprint="{fp}")'
        )
    lines.append("")
    for conn in ir.connections:
        nvar = _safe_var(f"net_{conn.net_name}")
        fvar = _safe_var(f"part_{conn.from_ref}")
        tvar = _safe_var(f"part_{conn.to_ref}")
        lines.append(f'    {nvar} += {fvar}["{conn.from_pin}"], {tvar}["{conn.to_pin}"]')
    lines.extend([
        "",
        'if __name__ == "__main__":',
        "    build_circuit()",
        "    generate_netlist()",
    ])
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path


def _safe_var(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in name)
    if cleaned and cleaned[0].isdigit():
        cleaned = f"n_{cleaned}"
    return cleaned or "item"
