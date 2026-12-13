"""BCX-03 Power Tree graph builder, budgeting, thermal estimation, and validator."""

from __future__ import annotations

from typing import Any

import networkx as nx

from src.board_ir.schemas import BoardSystemIR, PowerBudgetIR, ThermalBudgetIR


def build_power_tree_graph(board: BoardSystemIR) -> nx.DiGraph:
    """Build directed graph: Power Input -> Protection -> Conversion -> Rail -> Component Loads."""
    g = nx.DiGraph()
    pt = board.power_tree

    for src in pt.sources:
        g.add_node(f"SRC:{src.source_id}", kind="source", v=src.nominal_voltage_v)
        for pid in src.protection_ids:
            g.add_edge(f"SRC:{src.source_id}", f"PROT:{pid}")

    for prot in pt.protections:
        g.add_node(f"PROT:{prot.protection_id}", kind="protection", net=prot.protected_net)

    for conv in pt.converters:
        g.add_node(f"CONV:{conv.converter_id}", kind="converter", vout=conv.vout_v, imax_a=conv.imax_a)
        g.add_edge(f"RAIL_OR_IN:{conv.input_rail}", f"CONV:{conv.converter_id}")
        g.add_edge(f"CONV:{conv.converter_id}", f"RAIL:{conv.output_rail}")

    for rail in pt.rails:
        g.add_node(f"RAIL:{rail.net_name}", kind="rail", v=rail.nominal_v)
        for pnode in list(g.nodes):
            if g.nodes[pnode].get("kind") == "protection" and g.nodes[pnode].get("net") == rail.net_name:
                g.add_edge(pnode, f"RAIL:{rail.net_name}")

    for dom in pt.domains:
        for cref in dom.consumer_refs:
            g.add_node(f"LOAD:{cref}", kind="load", domain=dom.domain_id)
            for rid in dom.rail_ids:
                rail_obj = next((r for r in pt.rails if r.rail_id == rid), None)
                if rail_obj:
                    g.add_edge(f"RAIL:{rail_obj.net_name}", f"LOAD:{cref}")

    return g


def compute_power_and_thermal_budgets(
    board: BoardSystemIR,
    consumer_loads_ma: dict[str, tuple[float, float]] | None = None,
) -> tuple[list[PowerBudgetIR], ThermalBudgetIR]:
    """Calculate continuous/peak current budgets, regulator dissipation, and thermal margin."""
    loads = consumer_loads_ma or {}
    pt = board.power_tree
    budgets: list[PowerBudgetIR] = []
    total_dissipation = 0.0
    hottest_ref: str | None = None
    max_diss = 0.0

    for rail in pt.rails:
        conv = next((c for c in pt.converters if c.converter_id == rail.source_converter_id or c.output_rail == rail.net_name), None)
        cont_ma = 0.0
        peak_ma = 0.0
        breakdown: list[dict[str, Any]] = []

        for dom in pt.domains:
            if rail.rail_id in dom.rail_ids:
                for cref in dom.consumer_refs:
                    c_typ, c_pk = loads.get(cref, (15.0, 35.0))
                    cont_ma += c_typ
                    peak_ma += c_pk
                    breakdown.append({"ref": cref, "typ_ma": c_typ, "peak_ma": c_pk})

        if conv:
            cap_ma = conv.imax_a * 1000.0
            eff = conv.efficiency_est
            if conv.topology == "ldo":
                in_rail = next((r for r in pt.rails if r.net_name == conv.input_rail), None)
                vin = in_rail.nominal_v if in_rail else (conv.vout_v + 1.7)
                diss_w = max(0.0, (vin - conv.vout_v) * (cont_ma / 1000.0))
                eff = round(conv.vout_v / vin, 3) if vin > 0 else 0.65
            else:
                pout_w = conv.vout_v * (cont_ma / 1000.0)
                diss_w = pout_w * ((1.0 / max(0.1, eff)) - 1.0)
        else:
            src = next((s for s in pt.sources if s.nominal_voltage_v == rail.nominal_v), None)
            cap_ma = (src.max_current_a * 1000.0) if src else 500.0
            eff = 1.0
            diss_w = 0.0

        margin_pct = round(((cap_ma - peak_ma) / cap_ma) * 100.0, 2) if cap_ma > 0 else -100.0
        within = peak_ma <= cap_ma
        total_dissipation += diss_w
        if conv and diss_w >= max_diss:
            max_diss = diss_w
            hottest_ref = conv.ref

        budgets.append(
            PowerBudgetIR(
                rail_net=rail.net_name,
                total_continuous_load_ma=round(cont_ma, 2),
                total_peak_load_ma=round(peak_ma, 2),
                available_capacity_ma=round(cap_ma, 2),
                regulator_efficiency=round(eff, 3),
                estimated_power_dissipation_w=round(diss_w, 4),
                thermal_margin_pct=margin_pct,
                within_budget=within,
                consumer_breakdown=breakdown,
            )
        )

    # Conservative R_theta_JA = 65 C/W estimate for SMD package on 2-layer copper
    est_tj = round(25.0 + total_dissipation * 65.0, 2)
    thermal = ThermalBudgetIR(
        ambient_temp_c=25.0,
        max_board_temp_c=85.0,
        total_dissipation_w=round(total_dissipation, 4),
        hottest_component_ref=hottest_ref,
        estimated_junction_temp_c=est_tj,
        within_thermal_limits=est_tj <= 110.0,
    )
    return budgets, thermal


def validate_power_tree(board: BoardSystemIR) -> dict[str, Any]:
    """Validate power sources, rails, regulator input/current limits, decoupling, sequencing, and GND."""
    pt = board.power_tree
    g = build_power_tree_graph(board)
    issues: list[str] = []

    if not pt.sources:
        issues.append("No power input source defined.")
    if not pt.rails:
        issues.append("No power rails defined.")

    has_gnd = any(n.is_ground_net for n in board.nets)
    if not has_gnd:
        issues.append("Unconnected or missing GND net.")

    # Check source voltage & protection
    for src in pt.sources:
        if src.max_voltage_v > 24.0:
            issues.append(f"Source '{src.source_id}' exceeds 24V safety limit ({src.max_voltage_v}V).")
        if not src.protection_ids:
            issues.append(f"Source '{src.source_id}' lacks input protection.")

    # Check converter input voltage range vs upstream rail/source
    rail_v = {r.net_name: r.nominal_v for r in pt.rails}
    for src in pt.sources:
        rail_v.setdefault(f"SRC_{src.source_id}", src.nominal_voltage_v)
    for conv in pt.converters:
        vin = rail_v.get(conv.input_rail)
        if vin is None:
            issues.append(f"Converter '{conv.ref}' references missing input rail '{conv.input_rail}'.")
        elif not (conv.vin_min_v <= vin <= conv.vin_max_v):
            issues.append(
                f"Converter '{conv.ref}' incompatible input voltage {vin}V (allowed {conv.vin_min_v}V-{conv.vin_max_v}V)."
            )

    # Check decoupling capacitors on every generated rail
    comp_refs = {c.ref for c in board.components}
    decoupling_ok = True
    for rail in pt.rails:
        if not rail.decoupling_refs or not any(r in comp_refs for r in rail.decoupling_refs):
            decoupling_ok = False
            issues.append(f"Rail '{rail.net_name}' missing decoupling capacitor.")

    # Current & thermal budgets
    budget_ok = True
    for b in pt.budgets:
        if not b.within_budget:
            budget_ok = False
            issues.append(
                f"Rail '{b.rail_net}' peak load {b.total_peak_load_ma}mA exceeds capacity {b.available_capacity_ma}mA."
            )

    seq_ok = pt.sequencing is not None and pt.sequencing.verified

    # Ground strategy check
    if pt.ground_strategy == "split_agnd_dgnd" and board.spec.board_family != "mixed_signal_controller":
        issues.append("Arbitrary AGND/DGND split rejected outside mixed-signal reference requirements.")

    return {
        "passed": len(issues) == 0,
        "graph_nodes": g.number_of_nodes(),
        "graph_edges": g.number_of_edges(),
        "budget_ok": budget_ok,
        "decoupling_ok": decoupling_ok,
        "sequencing_ok": seq_ok,
        "thermal_ok": board.thermal_budget.within_thermal_limits,
        "issues": issues,
    }
