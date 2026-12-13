"""External verifier adapter integrating PCBSchemaGen_v2 L1/L1b/L2/L3/L4 checks (EX-06).

Preserves PCBSchemaGen_v2 upstream version and PolyForm-Noncommercial-1.0.0 / MIT
licensing metadata. Never replaces existing PCB_DATA_ENGINE NetworkX or KiCad CLI
verifiers; provides side-by-side comparative verification.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any

from src.circuit_ir.schemas import ProjectIR
from src.graph_engine.bipartite import verify_connectivity


def _infer_schemagen_role(pin_name: str, existing_roles: list[str], net_name: str) -> str:
    """Map CircuitIR pin roles/names into PCBSchemaGen_v2 pin_role vocabulary."""
    role_map = {
        "power_in": "supply_vdd",
        "power_out": "supply_vdd",
        "ground": "supply_gnd",
        "i2c_sda": "i2c_sda",
        "i2c_scl": "i2c_scl",
        "uart_tx": "uart_tx",
        "uart_rx": "uart_rx",
        "spi_mosi": "spi_mosi",
        "spi_miso": "spi_miso",
        "spi_sck": "spi_sck",
        "spi_cs": "spi_cs",
        "usb_dp": "usb_dp",
        "usb_dm": "usb_dm",
        "reset": "reset_in",
        "enable": "enable",
        "oscillator": "osc_in",
        "feedback": "feedback",
        "passive": "passive_terminal",
        "digital_input": "logic_in",
        "digital_output": "logic_out",
        "analog_input": "sense_plus",
        "analog_output": "out",
    }
    for r in existing_roles:
        if r in role_map:
            return role_map[r]
    up = f"{pin_name} {net_name}".upper()
    if any(tok in up for tok in ("GND", "VSS", "PGND", "AGND", "DGND")):
        return "supply_gnd"
    if any(tok in up for tok in ("VCC", "VDD", "VBUS", "3V3", "5V", "VIN")):
        return "supply_vdd"
    if "SDA" in up:
        return "i2c_sda"
    if "SCL" in up:
        return "i2c_scl"
    if "TX" in up:
        return "uart_tx"
    if "RX" in up:
        return "uart_rx"
    if "MOSI" in up:
        return "spi_mosi"
    if "MISO" in up:
        return "spi_miso"
    if "SCK" in up or "SCLK" in up:
        return "spi_sck"
    return "passive_terminal"


def project_ir_to_schemagen_snapshot(ir: ProjectIR) -> dict[str, Any]:
    """Convert canonical ProjectIR to PCBSchemaGen_v2 verification_v2 snapshot schema."""
    pin_nets: dict[tuple[str, str], list[str]] = {}
    for conn in ir.connections:
        pin_nets.setdefault((conn.from_ref, conn.from_pin), [])
        if conn.net_name not in pin_nets[(conn.from_ref, conn.from_pin)]:
            pin_nets[(conn.from_ref, conn.from_pin)].append(conn.net_name)
        pin_nets.setdefault((conn.to_ref, conn.to_pin), [])
        if conn.net_name not in pin_nets[(conn.to_ref, conn.to_pin)]:
            pin_nets[(conn.to_ref, conn.to_pin)].append(conn.net_name)

    comps_out: list[dict[str, Any]] = []
    for c in ir.components:
        part_id = c.mpn or c.value or c.ref
        if c.ref.startswith("R"):
            part_id = "R"
        elif c.ref.startswith("C"):
            part_id = "C"
        elif c.ref.startswith("L"):
            part_id = "L"

        pins_out = []
        for p in c.pins:
            nets = pin_nets.get((c.ref, p.pin_number), [])
            first_net = nets[0] if nets else ""
            role = _infer_schemagen_role(p.pin_name, p.roles, first_net)
            pins_out.append({
                "pin_id": p.pin_number,
                "pin_name": p.pin_name,
                "pin_role": role,
                "nets": nets,
                "net": first_net,
            })
        comps_out.append({
            "ref": c.ref,
            "part_id": part_id,
            "value": c.value,
            "pins": pins_out,
        })

    return {
        "project_id": ir.project_id,
        "components": comps_out,
    }


class PcbSchemaGenVerifierAdapter:
    """Adapter wrapping HZou9/PCBSchemaGen_v2 five-layer verification without replacing native checks."""

    UPSTREAM_REPO = "https://github.com/HZou9/PCBSchemaGen_v2"
    UPSTREAM_VERSION = "v3 (commit a4bf0b6925479c9ebe3b6e334315e7fc5dc38809)"
    CODE_LICENSE = "PolyForm-Noncommercial-1.0.0"

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        self.framework_dir = repo_root / "framework"

    def is_available(self) -> bool:
        return (self.framework_dir / "verification_v2" / "engine.py").exists()

    def verify_snapshot(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        if not self.is_available():
            return {
                "available": False,
                "status": "UNCHECKED",
                "reason": f"PCBSchemaGen_v2 framework not found at {self.framework_dir}",
            }

        fw_str = str(self.framework_dir)
        if fw_str not in sys.path:
            sys.path.insert(0, fw_str)

        v2 = importlib.import_module("verification_v2.engine")
        layers = [
            "layer1_electrical",
            "layer1b_role_matching",
            "layer2_subcat_templates",
            "layer3_topology_sigs",
            "layer4_power_invariants",
        ]
        res = v2.verify_circuit(snapshot, layers=layers)
        return {
            "available": True,
            "verifier": "PCBSchemaGen_v2.verification_v2",
            "upstream_version": self.UPSTREAM_VERSION,
            "code_license": self.CODE_LICENSE,
            "passed": bool(res.passed),
            "reward": float(res.reward),
            "failing_layer": res.failing_layer,
            "detected_topologies": list(res.detected_topologies),
            "layer_results": dict(res.layer_results),
            "errors": list(res.errors),
        }

    def compare_with_native(self, ir: ProjectIR) -> dict[str, Any]:
        """Run both native NetworkX connectivity verifier and PCBSchemaGen_v2 L1-L4 side by side."""
        native_rep = verify_connectivity(ir)
        snapshot = project_ir_to_schemagen_snapshot(ir)
        ext_rep = self.verify_snapshot(snapshot)
        return {
            "project_id": ir.project_id,
            "native_networkx": {
                "passed": bool(native_rep.get("passed")),
                "floating_pins": len(native_rep.get("floating_pins", [])),
                "missing_required": len(native_rep.get("missing_required_connections", [])),
                "power_errors": len(native_rep.get("power_role_incompatibilities", [])),
                "unexpected_shorts": len(native_rep.get("unexpected_shorts", [])),
            },
            "pcb_schemagen_v2": ext_rep,
            "agreement": (bool(native_rep.get("passed")) == bool(ext_rep.get("passed", False)))
            if ext_rep.get("available")
            else None,
        }
