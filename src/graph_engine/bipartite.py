"""NetworkX component-net bipartite graph builder and connectivity verifier."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import networkx as nx

from src.circuit_ir.schemas import ProjectIR


def build_bipartite_graph(ir: ProjectIR) -> nx.Graph:
    """Build a component-net bipartite graph from ProjectIR."""
    g = nx.Graph()
    for comp in ir.components:
        g.add_node(f"COMP:{comp.ref}", bipartite=0, kind="component", value=comp.value, mpn=comp.mpn or "")
    for net in ir.nets:
        g.add_node(f"NET:{net.net_name}", bipartite=1, kind="net", is_power=net.is_power_net, is_ground=net.is_ground_net)

    for conn in ir.connections:
        net_node = f"NET:{conn.net_name}"
        if not g.has_node(net_node):
            g.add_node(net_node, bipartite=1, kind="net")
        for ref, pin in ((conn.from_ref, conn.from_pin), (conn.to_ref, conn.to_pin)):
            comp_node = f"COMP:{ref}"
            if not g.has_node(comp_node):
                g.add_node(comp_node, bipartite=0, kind="component")
            if g.has_edge(comp_node, net_node):
                pins = g[comp_node][net_node].setdefault("pins", [])
                if pin not in pins:
                    pins.append(pin)
            else:
                g.add_edge(comp_node, net_node, pins=[pin])
    return g


def compute_graph_fingerprint(ir: ProjectIR) -> str:
    """Compute deterministic SHA-256 fingerprint of the normalized circuit topology."""
    edges = sorted(
        f"{c.net_name}:{c.from_ref}.{c.from_pin}->{c.to_ref}.{c.to_pin}"
        for c in ir.connections
    )
    comps = sorted(f"{c.ref}:{c.canonical_id or c.value}" for c in ir.components)
    payload = json.dumps({"components": comps, "edges": edges}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def verify_connectivity(ir: ProjectIR) -> dict[str, Any]:
    """Check floating pins, missing required connections, power incompatibilities, and shorts."""
    g = build_bipartite_graph(ir)
    connected_pins: dict[tuple[str, str], set[str]] = {}
    for conn in ir.connections:
        connected_pins.setdefault((conn.from_ref, conn.from_pin), set()).add(conn.net_name)
        connected_pins.setdefault((conn.to_ref, conn.to_pin), set()).add(conn.net_name)

    floating_pins: list[str] = []
    missing_required: list[str] = []
    power_errors: list[str] = []
    unexpected_shorts: list[str] = []

    for comp in ir.components:
        for pin in comp.pins:
            nets = connected_pins.get((comp.ref, pin.pin_number), set())
            if not nets and not pin.is_no_connect:
                floating_pins.append(f"{comp.ref}.{pin.pin_number}({pin.pin_name})")
                if any(r in {"power_in", "ground", "enable", "reset"} for r in pin.roles):
                    missing_required.append(f"{comp.ref}.{pin.pin_number}({pin.pin_name})[{','.join(pin.roles)}]")
            if "power_out" in pin.roles:
                for n in nets:
                    if any(tok in n.upper() for tok in ("GND", "VSS")):
                        power_errors.append(f"power_out shorted to ground: {comp.ref}.{pin.pin_number} on {n}")

    # Check if any net is both power and ground
    for net in ir.nets:
        up = net.net_name.upper()
        if any(g_tok in up for g_tok in ("GND", "VSS")) and any(p_tok in up for p_tok in ("VCC", "VDD", "3V3", "5V", "VBUS")):
            unexpected_shorts.append(f"Power/ground short on net '{net.net_name}'")

    # Check if two distinct power_out pins drive the same net
    for net in ir.nets:
        drivers: list[str] = []
        for comp in ir.components:
            for pin in comp.pins:
                if "power_out" in pin.roles and net.net_name in connected_pins.get((comp.ref, pin.pin_number), set()):
                    drivers.append(f"{comp.ref}.{pin.pin_number}")
        if len(drivers) > 1:
            power_errors.append(f"Multiple power_out drivers on net '{net.net_name}': {drivers}")

    passed = not (floating_pins or missing_required or power_errors or unexpected_shorts)
    return {
        "passed": passed,
        "node_count": g.number_of_nodes(),
        "edge_count": g.number_of_edges(),
        "floating_pins": floating_pins,
        "missing_required_connections": missing_required,
        "power_role_incompatibilities": power_errors,
        "unexpected_shorts": unexpected_shorts,
    }


def check_graph_isomorphism(ir_a: ProjectIR, ir_b: ProjectIR) -> bool:
    """Verify structural connectivity preservation via NetworkX graph isomorphism."""
    ga = build_bipartite_graph(ir_a)
    gb = build_bipartite_graph(ir_b)
    return nx.is_isomorphic(
        ga,
        gb,
        node_match=lambda a, b: a.get("bipartite") == b.get("bipartite"),
    )
