"""BCX-10: Controlled synthetic board variations & BCX-12 fault/repair pair generation."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from src.board_generators.controllers import (
    generate_advanced_mcu_controller,
    generate_communication_controller,
    generate_low_voltage_actuator_controller,
    generate_mixed_signal_controller,
)
from src.board_generators.programmers import (
    generate_fpga_programmer_adapter,
    generate_isp_spi_programmer,
    generate_jtag_programmer,
    generate_swd_debugger,
    generate_usb_uart_programmer,
)
from src.board_ir.schemas import (
    BoardArchitectureIR,
    BoardSpec,
    BoardSystemIR,
    PowerConverterIR,
    PowerRailIR,
    PowerSourceIR,
    ProtectionCircuitIR,
    ResetDomainIR,
)
from src.board_schematic.hierarchical import board_to_project_ir
from src.circuit_ir.schemas import ComponentIR, NetIR, PinIR
from src.graph_engine.bipartite import compute_graph_fingerprint
from src.power_tree.engine import compute_power_and_thermal_budgets, validate_power_tree
from src.signal_integrity.engine import validate_signals


def _variant_metadata(
    parent: BoardSystemIR,
    variant: BoardSystemIR,
    mutation: dict[str, Any],
    seed: int,
    partition: str = "train",
    parent_override_id: str | None = None,
) -> None:
    p_fp = compute_graph_fingerprint(board_to_project_ir(parent))
    v_fp = compute_graph_fingerprint(board_to_project_ir(variant))
    pid = parent_override_id or parent.board_id
    variant.parent_board_id = pid
    variant.provenance = {
        **variant.provenance,
        "parent_board_id": pid,
        "family_id": pid,
        "partition": partition,
        "generator_version": "abae_v3_synth_2.0",
        "seed": seed,
        "mutation": mutation,
        "parent_fingerprint": p_fp,
        "variant_fingerprint": v_fp,
        "fingerprint_delta": p_fp != v_fp,
    }


def _recompute_nets_from_connections(board: BoardSystemIR) -> None:
    existing = {n.net_name: n for n in board.nets}
    ordered_names: list[str] = []
    seen: set[str] = set()
    for c in board.connections:
        if c.net_name not in seen:
            seen.add(c.net_name)
            ordered_names.append(c.net_name)
    rebuilt: list[NetIR] = []
    for name in ordered_names:
        if name in existing:
            rebuilt.append(existing[name])
        else:
            rebuilt.append(
                NetIR(
                    net_id=f"n_{name}",
                    net_name=name,
                    original_net_name=name,
                    is_power_net=any(t in name.upper() for t in ("VBUS", "VCC", "VDD", "VIN", "VOUT", "VREF", "GND", "5V", "3V3", "1V8", "12V")),
                    is_ground_net="GND" in name.upper(),
                )
            )
    board.nets = rebuilt


def _next_conn_idx(board: BoardSystemIR) -> int:
    max_id = 0
    for c in board.connections:
        try:
            max_id = max(max_id, int(str(c.connection_id).split("_")[-1]))
        except ValueError:
            pass
    return max_id + 1


def _append_conn(board: BoardSystemIR, net: str, r1: str, p1: str, r2: str, p2: str, rel: str = "signal") -> None:
    idx = _next_conn_idx(board)
    from src.board_generators.assembler import make_conn

    board.connections.append(make_conn(idx, net, r1, p1, r2, p2, rel))


def _default_loads_for_board(board: BoardSystemIR) -> dict[str, tuple[float, float]]:
    loads: dict[str, tuple[float, float]] = {}
    for b in board.power_tree.budgets:
        for item in b.consumer_breakdown:
            loads[str(item["ref"])] = (float(item["typ_ma"]), float(item["peak_ma"]))
    return loads


def _mutate_ldo_regulator(
    board: BoardSystemIR,
    ldo_profile: str,
    loads_ma: dict[str, tuple[float, float]],
) -> None:
    """Swap U_LDO between AP2112K-3.3 (SOT-23-5), AMS1117-3.3 (SOT-223), and MCP1700-3.3 (SOT-23)."""
    if ldo_profile == "ap2112k":
        return
    u_ldo = next((c for c in board.components if c.ref == "U_LDO"), None)
    conv = next((c for c in board.power_tree.converters if c.ref == "U_LDO"), None)
    if u_ldo is None or conv is None:
        return

    if ldo_profile == "ams1117":
        u_ldo.canonical_id = "LDO-AMS1117-3V3"
        u_ldo.mpn = "AMS1117-3.3"
        u_ldo.value = "AMS1117-3.3"
        u_ldo.kicad_lib_id = "Regulator_Linear:AMS1117-3.3"
        u_ldo.footprint_id = "Package_TO_SOT_SMD:SOT-223-3_TabPin2"
        conv.mpn = "AMS1117-3.3"
        conv.vin_min_v = 4.75
        conv.vin_max_v = 12.0
        conv.imax_a = 1.0
        conv.dropout_v = 1.1
        conv.enable_signal = None
    elif ldo_profile == "mcp1700":
        total_peak = sum(pk for ref, (_, pk) in loads_ma.items() if ref in {r for d in board.power_tree.domains for r in d.consumer_refs})
        if total_peak > 180.0:
            return
        u_ldo.canonical_id = "LDO-MCP1700-3V3"
        u_ldo.mpn = "MCP1700T-3302E/TT"
        u_ldo.value = "MCP1700-3.3"
        u_ldo.kicad_lib_id = "Regulator_Linear:MCP1700x-3302xTT"
        u_ldo.footprint_id = "Package_TO_SOT_SMD:SOT-23"
        conv.mpn = "MCP1700T-3302E/TT"
        conv.vin_min_v = 2.3
        conv.vin_max_v = 6.0
        conv.imax_a = 0.25
        conv.dropout_v = 0.18
        conv.enable_signal = None
    else:
        return

    u_ldo.pins = [
        PinIR(pin_id="U_LDO.1", pin_number="1", pin_name="GND", roles=["ground"], is_power=True),
        PinIR(pin_id="U_LDO.2", pin_number="2", pin_name="VOUT", roles=["power_out"], is_power=True),
        PinIR(pin_id="U_LDO.3", pin_number="3", pin_name="VIN", roles=["power_in"], is_power=True),
    ]
    pin_remap = {"1": "3", "2": "1", "5": "2"}
    kept_conns = []
    for c in board.connections:
        if (c.from_ref == "U_LDO" and c.from_pin == "3") or (c.to_ref == "U_LDO" and c.to_pin == "3"):
            continue
        if c.from_ref == "U_LDO" and c.from_pin in pin_remap:
            c.from_pin = pin_remap[c.from_pin]
        if c.to_ref == "U_LDO" and c.to_pin in pin_remap:
            c.to_pin = pin_remap[c.to_pin]
        kept_conns.append(c)
    board.connections = kept_conns
    budgets, thermal = compute_power_and_thermal_budgets(board, loads_ma)
    board.power_tree.budgets = budgets
    board.thermal_budget = thermal


_CAP_TABLE: dict[str, tuple[str, str, str, str]] = {
    "1uF_0603": ("CAP-1U-0603", "GRM188R61E105KA12D", "1uF", "Capacitor_SMD:C_0603_1608Metric"),
    "4u7_0603": ("CAP-4U7-0603", "GRM188R61A475KE15D", "4.7uF", "Capacitor_SMD:C_0603_1608Metric"),
    "10uF_0805": ("CAP-10U-0805", "CL21A106KOQNNNE", "10uF", "Capacitor_SMD:C_0805_2012Metric"),
    "22uF_0805": ("CAP-22U-0805", "GRM21BR61C226ME44L", "22uF", "Capacitor_SMD:C_0805_2012Metric"),
}

_RES_TABLE: dict[str, tuple[str, str, str]] = {
    "330": ("RES-330R-0603", "RC0603FR-07330RL", "330"),
    "1k": ("RES-1K-0603", "RC0603FR-071KL", "1k"),
    "4.7k": ("RES-4K7-0603", "RC0603FR-074K7L", "4.7k"),
    "10k": ("RES-10K-0603", "RC0603FR-0710KL", "10k"),
}

_LED_TABLE: dict[str, tuple[str, str, str, str]] = {
    "green_1k": ("LED-GREEN-0603", "APT1608SGC", "PWR_LED_GRN", "1k"),
    "red_330": ("LED-RED-0603", "APT1608EC", "PWR_LED_RED", "330"),
    "blue_1k": ("LED-BLUE-0603", "APT1608QBC/D", "PWR_LED_BLU", "1k"),
    "amber_330": ("LED-AMBER-0603", "APT1608SYC", "PWR_LED_AMB", "330"),
}


def _mutate_passives_and_led(
    board: BoardSystemIR,
    c_in_key: str,
    c_out_key: str,
    pullup_val: str,
    led_key: str,
) -> None:
    comp_map = {c.ref: c for c in board.components}
    if "C_IN" in comp_map and c_in_key in _CAP_TABLE:
        cid, mpn, val, fp = _CAP_TABLE[c_in_key]
        c = comp_map["C_IN"]
        c.canonical_id, c.mpn, c.value, c.footprint_id = cid, mpn, val, fp
    if "C_OUT" in comp_map and c_out_key in _CAP_TABLE:
        cid, mpn, val, fp = _CAP_TABLE[c_out_key]
        c = comp_map["C_OUT"]
        c.canonical_id, c.mpn, c.value, c.footprint_id = cid, mpn, val, fp

    if pullup_val in _RES_TABLE:
        r_cid, r_mpn, r_val = _RES_TABLE[pullup_val]
        for ref in ("R_SCL", "R_SDA", "R_RST", "R_URST", "R_DRST"):
            if ref in comp_map:
                rc = comp_map[ref]
                rc.canonical_id, rc.mpn, rc.value = r_cid, r_mpn, r_val
        p_cfg = f"pullup_{pullup_val.replace('.', 'k').replace('kk', 'k')}"
        if pullup_val == "4.7k":
            p_cfg = "pullup_4k7"
        elif pullup_val == "10k":
            p_cfg = "pullup_10k"
        for s in board.signal_map.signals:
            if s.interface_category == "I2C":
                s.pull_config = p_cfg

    if "D_PWR" in comp_map and "R_LED" in comp_map and led_key in _LED_TABLE:
        l_cid, l_mpn, l_val, r_key = _LED_TABLE[led_key]
        dc = comp_map["D_PWR"]
        dc.canonical_id, dc.mpn, dc.value = l_cid, l_mpn, l_val
        rc = comp_map["R_LED"]
        rc.canonical_id, rc.mpn, rc.value = _RES_TABLE[r_key]


def _attach_i2c_sensor(
    board: BoardSystemIR,
    sensor_key: str,
    loads_ma: dict[str, tuple[float, float]],
) -> None:
    """Attach verified I2C sensor IC (INA219 or BME280) + 100nF decoupling onto I2C bus."""
    if not sensor_key or sensor_key == "none":
        return
    net_names = {n.net_name for n in board.nets}
    if not {"VCC_3V3", "GND", "I2C_SCL", "I2C_SDA"}.issubset(net_names):
        return
    if any(c.ref == "U_SENS" for c in board.components):
        return

    from src.board_generators.assembler import make_comp

    if sensor_key == "bme280":
        sens_comp = make_comp(
            "U_SENS", "SENS-BME280", "BME280", "BME280",
            "Sensor_Pressure:BME280", "Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm",
            [("1", "VDD", ["power_in"]), ("2", "GND", ["ground"]), ("3", "SCL", ["i2c_scl"]), ("4", "SDA", ["i2c_sda"])],
            zone="communication",
        )
        loads_ma["U_SENS"] = (1.0, 2.0)
    else:  # ina219
        sens_comp = make_comp(
            "U_SENS", "SENS-INA219", "INA219AIDCNR", "INA219",
            "Sensor_Current:INA219", "Package_TO_SOT_SMD:SOT-23-8",
            [("1", "VDD", ["power_in"]), ("2", "GND", ["ground"]), ("3", "SCL", ["i2c_scl"]), ("4", "SDA", ["i2c_sda"])],
            zone="communication",
        )
        loads_ma["U_SENS"] = (1.0, 2.0)

    c_sens = make_comp(
        "C_SENS", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF",
        "Device:C", "Capacitor_SMD:C_0603_1608Metric",
        [("1", "1", ["passive"]), ("2", "2", ["passive"])],
        zone="communication",
    )
    board.components.extend([sens_comp, c_sens])
    _append_conn(board, "VCC_3V3", "U_LDO", "2" if any(c.ref == "U_LDO" and len(c.pins) == 3 for c in board.components) else "5", "U_SENS", "1", "power")
    _append_conn(board, "VCC_3V3", "U_SENS", "1", "C_SENS", "1", "power")
    _append_conn(board, "GND", "U_SENS", "2", "C_SENS", "2", "power")
    _append_conn(board, "I2C_SCL", "U1", "4", "U_SENS", "3")
    _append_conn(board, "I2C_SDA", "U1", "5", "U_SENS", "4")

    if board.power_tree.domains:
        board.power_tree.domains[0].consumer_refs.append("U_SENS")
    for r in board.power_tree.rails:
        if r.net_name == "VCC_3V3":
            r.decoupling_refs.append("C_SENS")
    if "i2c_sensor" not in board.architecture.functional_blocks:
        board.architecture.functional_blocks.append("i2c_sensor")
    budgets, thermal = compute_power_and_thermal_budgets(board, loads_ma)
    board.power_tree.budgets = budgets
    board.thermal_budget = thermal


def _attach_reset_supervisor(
    board: BoardSystemIR,
    loads_ma: dict[str, tuple[float, float]],
) -> None:
    """Attach TPS3808G33DBVR 3.3V reset supervisor + 100nF decoupling onto reset net."""
    if any(c.ref == "U_SUP" for c in board.components):
        return
    rst_net = "NRST" if any(n.net_name == "NRST" for n in board.nets) else ("DBG_RST" if any(n.net_name == "DBG_RST" for n in board.nets) else ("CP_RST" if any(n.net_name == "CP_RST" for n in board.nets) else None))
    if rst_net is None or not any(n.net_name == "VCC_3V3" for n in board.nets):
        return

    from src.board_generators.assembler import make_comp

    sup = make_comp(
        "U_SUP", "SUP-TPS3808", "TPS3808G33DBVR", "TPS3808G33",
        "Power_Supervisor:TPS3808G33", "Package_TO_SOT_SMD:SOT-23-6",
        [("1", "/RESET", ["reset"]), ("2", "GND", ["ground"]), ("5", "SENSE", ["analog_input"]), ("6", "VDD", ["power_in"])],
        zone="clock",
    )
    c_sup = make_comp(
        "C_SUP", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF",
        "Device:C", "Capacitor_SMD:C_0603_1608Metric",
        [("1", "1", ["passive"]), ("2", "2", ["passive"])],
        zone="clock",
    )
    board.components.extend([sup, c_sup])
    ldo_vout_pin = "2" if any(c.ref == "U_LDO" and len(c.pins) == 3 for c in board.components) else "5"
    _append_conn(board, "VCC_3V3", "U_LDO", ldo_vout_pin, "U_SUP", "6", "power")
    _append_conn(board, "VCC_3V3", "U_SUP", "6", "U_SUP", "5", "power")
    _append_conn(board, "VCC_3V3", "U_SUP", "6", "C_SUP", "1", "power")
    _append_conn(board, "GND", "U_SUP", "2", "C_SUP", "2", "power")
    rst_anchor = next((c for c in board.connections if c.net_name == rst_net), None)
    if rst_anchor is not None:
        _append_conn(board, rst_net, rst_anchor.from_ref, rst_anchor.from_pin, "U_SUP", "1")

    loads_ma["U_SUP"] = (0.1, 1.0)
    if board.power_tree.domains:
        board.power_tree.domains[0].consumer_refs.append("U_SUP")
    for r in board.power_tree.rails:
        if r.net_name == "VCC_3V3":
            r.decoupling_refs.append("C_SUP")
    board.architecture.reset_domains.append(
        ResetDomainIR(reset_id="rst_sup_3v3", net_name=rst_net, driver_ref="U_SUP", filter_cap_ref="C_SUP")
    )
    if "reset_supervisor" not in board.architecture.functional_blocks:
        board.architecture.functional_blocks.append("reset_supervisor")
    budgets, thermal = compute_power_and_thermal_budgets(board, loads_ma)
    board.power_tree.budgets = budgets
    board.thermal_budget = thermal


def _attach_buck_12v_prestage(
    board: BoardSystemIR,
    loads_ma: dict[str, tuple[float, float]],
) -> None:
    """Upgrade board power entry from USB 5V to 12V DC Screw Terminal + SS34 Reverse Protection -> TPS562201 5V Buck -> 3.3V LDO."""
    if any(c.ref == "U_BUCK" for c in board.components):
        return
    from src.board_generators.assembler import make_comp, standard_usb_5v_to_3v3_power_tree

    # Replace USB-C entry block cleanly with 12V DC 2-pin terminal entry + SS34 diode
    usb_only_refs = {"J_USB", "R_CC1", "D_ESD"}
    board.components = [c for c in board.components if c.ref not in usb_only_refs]
    board.connections = [
        c for c in board.connections
        if c.from_ref not in usb_only_refs
        and c.to_ref not in usb_only_refs
        and c.net_name not in {"VBUS_RAW", "CC1", "USB_DP", "USB_DM"}
        and not (c.net_name == "VBUS_5V" and (c.from_ref == "F1" or c.to_ref == "F1"))
    ]
    board.signal_map.signals = [s for s in board.signal_map.signals if s.interface_category != "USB2"]
    board.signal_map.differential_pairs = [p for p in board.signal_map.differential_pairs if p.pair_id != "dp_usb"]
    board.architecture.connectors = [c for c in board.architecture.connectors if c.connector_ref != "J_USB"]
    for pc in board.architecture.placement_constraints:
        pc.component_refs = [r for r in pc.component_refs if r not in usb_only_refs]

    j_dc = make_comp(
        "J_DC", "CONN-DC-TERM", "MKDS-1,5-2-5.08", "12V_DC_IN",
        "Connector_Generic:Conn_01x02", "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal",
        [("1", "V_IN", ["power_out"]), ("2", "GND", ["ground"])],
        zone="power_entry",
    )
    d_rev = make_comp(
        "D_REV", "DIO-SS34", "SS34-E3/57T", "SS34",
        "Device:D_Schottky", "Diode_SMD:D_SMA",
        [("1", "K", ["passive"]), ("2", "A", ["passive"])],
        zone="power_entry",
    )
    u_buck = make_comp(
        "U_BUCK", "BUCK-TPS562201", "TPS562201DDCR", "TPS562201",
        "Regulator_Switching:TPS562201", "Package_TO_SOT_SMD:SOT-23-6",
        [("1", "GND", ["ground"]), ("2", "SW", ["power_out"]), ("3", "VIN", ["power_in"]), ("4", "VFB", ["feedback"]), ("5", "EN", ["enable"])],
        zone="power_conversion",
    )
    l_buck = make_comp(
        "L_BUCK", "IND-4U7-4020", "74438356047", "4.7uH",
        "Device:L", "Inductor_SMD:L_1210_3225Metric",
        [("1", "1", ["passive"]), ("2", "2", ["passive"])],
        zone="power_conversion",
    )
    c_bin = make_comp(
        "C_BIN", "CAP-10U-0805", "CL21A106KOQNNNE", "10uF",
        "Device:C", "Capacitor_SMD:C_0805_2012Metric",
        [("1", "1", ["passive"]), ("2", "2", ["passive"])],
        zone="power_entry",
    )
    c_bout = make_comp(
        "C_BOUT", "CAP-22U-0805", "GRM21BR61C226ME44L", "22uF",
        "Device:C", "Capacitor_SMD:C_0805_2012Metric",
        [("1", "1", ["passive"]), ("2", "2", ["passive"])],
        zone="power_conversion",
    )
    r_fb1 = make_comp("R_FB1", "RES-100K-0603", "RC0603FR-07100KL", "100k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="power_conversion")
    r_fb2 = make_comp("R_FB2", "RES-10K-0603", "RC0603FR-0710KL", "10k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="power_conversion")

    board.components.extend([j_dc, d_rev, u_buck, l_buck, c_bin, c_bout, r_fb1, r_fb2])
    _append_conn(board, "VIN_12V_RAW", "J_DC", "1", "D_REV", "2", "power")
    _append_conn(board, "VIN_12V_PROT", "D_REV", "1", "F1", "1", "power")
    _append_conn(board, "VIN_12V", "F1", "2", "U_BUCK", "3", "power")
    _append_conn(board, "VIN_12V", "U_BUCK", "3", "U_BUCK", "5", "power")
    _append_conn(board, "VIN_12V", "U_BUCK", "3", "C_BIN", "1", "power")
    _append_conn(board, "BUCK_SW", "U_BUCK", "2", "L_BUCK", "1", "power")
    _append_conn(board, "VBUS_5V", "L_BUCK", "2", "C_BOUT", "1", "power")
    _append_conn(board, "VBUS_5V", "L_BUCK", "2", "R_FB1", "1", "power")
    _append_conn(board, "VBUS_5V", "L_BUCK", "2", "C_IN", "1", "power")
    _append_conn(board, "BUCK_FB", "U_BUCK", "4", "R_FB1", "2")
    _append_conn(board, "BUCK_FB", "R_FB1", "2", "R_FB2", "1")
    _append_conn(board, "GND", "J_DC", "2", "U_BUCK", "1", "power")
    _append_conn(board, "GND", "U_BUCK", "1", "C_BIN", "2", "power")
    _append_conn(board, "GND", "U_BUCK", "1", "C_BOUT", "2", "power")
    _append_conn(board, "GND", "U_BUCK", "1", "R_FB2", "2", "power")

    # Preserve existing LDO characteristics when replacing power_tree with 12V buck pre-stage
    old_ldo_conv = next((c for c in board.power_tree.converters if c.ref == "U_LDO"), None)
    old_rails = [r for r in board.power_tree.rails if r.rail_id not in {"rail_5v", "rail_3v3", "rail_12v"}]
    old_doms = [d for d in board.power_tree.domains if d.domain_id != "dom_3v3"]
    extra_dec = [r for rail in board.power_tree.rails if rail.net_name == "VCC_3V3" for r in rail.decoupling_refs if r != "C_OUT"]
    main_consumers = list(board.power_tree.domains[0].consumer_refs) if board.power_tree.domains else ["U1"]

    pt_new = standard_usb_5v_to_3v3_power_tree(
        consumer_refs=main_consumers,
        loads_ma=loads_ma,
        extra_3v3_decouple=extra_dec,
        ldo_mpn=old_ldo_conv.mpn if old_ldo_conv else "AP2112K-3.3TRG1",
        ldo_imax_a=old_ldo_conv.imax_a if old_ldo_conv else 0.6,
        include_buck=True,
    )
    pt_new.rails.extend(old_rails)
    pt_new.domains.extend(old_doms)
    board.power_tree = pt_new
    board.spec.supply_inputs = ["DC_12V"]
    board.spec.required_rails = ["VIN_12V", "VBUS_5V", *[r.net_name for r in board.power_tree.rails if r.net_name not in {"VIN_12V", "VBUS_5V"}]]
    board.spec.interfaces = [i for i in board.spec.interfaces if i != "USB2"]
    board.architecture.functional_blocks = [b for b in board.architecture.functional_blocks if b != "usb_5v_entry"]
    board.architecture.functional_blocks.insert(0, "dc_12v_entry_ss34")
    if "buck_12v_to_5v" not in board.architecture.functional_blocks:
        board.architecture.functional_blocks.insert(1, "buck_12v_to_5v")
    _recompute_nets_from_connections(board)
    budgets, thermal = compute_power_and_thermal_budgets(board, loads_ma)
    board.power_tree.budgets = budgets
    board.thermal_budget = thermal


def _mutate_mixed_signal(board: BoardSystemIR, opamp_key: str, rc_pair: tuple[str, str, str, str, str, float]) -> None:
    comp_map = {c.ref: c for c in board.components}
    if opamp_key == "mcp6002" and "U_AFE" in comp_map:
        c = comp_map["U_AFE"]
        c.canonical_id = "OPAMP-MCP6002"
        c.mpn = "MCP6002-I/SN"
        c.value = "MCP6002"
    r_cid, r_mpn, r_val, c_cid, c_mpn, c_val_str, fc_hz = rc_pair[0], rc_pair[1], rc_pair[2], rc_pair[3], rc_pair[4], rc_pair[5], rc_pair[6]
    if "R_AAF" in comp_map:
        ra = comp_map["R_AAF"]
        ra.canonical_id, ra.mpn, ra.value = r_cid, r_mpn, r_val
    if "C_AAF" in comp_map:
        ca = comp_map["C_AAF"]
        ca.canonical_id, ca.mpn, ca.value = c_cid, c_mpn, c_val_str
    for s in board.signal_map.signals:
        if s.net_name == "ADC_IN":
            s.max_freq_hz = fc_hz


def _mutate_actuator(board: BoardSystemIR, r_gate_key: str) -> None:
    comp_map = {c.ref: c for c in board.components}
    if "R_GATE" in comp_map and r_gate_key in _RES_TABLE:
        comp_map["R_GATE"].canonical_id, comp_map["R_GATE"].mpn, comp_map["R_GATE"].value = _RES_TABLE[r_gate_key]


def _swap_comm_mcu(board: BoardSystemIR, mcu_id: str) -> None:
    mcu_map = {
        "STM32F103C8T6": ("MCU-STM32F103C8", "MCU_ST_STM32F1:STM32F103C8T6", "Package_QFP:LQFP-48_7x7mm_P0.5mm"),
        "RP2040": ("MCU-RP2040", "MCU_RaspberryPi_and_Boards:RP2040", "Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm"),
        "ATMEGA328P-AU": ("MCU-ATMEGA328P", "MCU_Microchip_ATmega:ATMEGA328P-AU", "Package_QFP:TQFP-32_7x7mm_P0.8mm"),
    }
    if mcu_id not in mcu_map:
        return
    u1 = next((c for c in board.components if c.ref == "U1"), None)
    if u1 is not None:
        cid, lib, fp = mcu_map[mcu_id]
        u1.canonical_id, u1.mpn, u1.value, u1.kicad_lib_id, u1.footprint_id = cid, mcu_id, mcu_id, lib, fp
        board.spec.target_mcu_or_device = mcu_id


def generate_synthetic_board_variations(
    variations_per_family: int = 5,
    base_seed: int = 100,
) -> list[BoardSystemIR]:
    """Generate verified controlled board variations per controller & programmer family."""
    all_variants: list[BoardSystemIR] = []
    n = max(5, min(int(variations_per_family), 60))

    # 1. Advanced MCU Controller variations
    parent_mcu = generate_advanced_mcu_controller("brd_mcu_ctrl_01", mcu_id="STM32F103C8T6", seed=42)
    mcu_choices = ["STM32F103C8T6", "RP2040", "ESP32-WROOM-32E-N4"]
    for i in range(n):
        seed = base_seed + i
        mcu = mcu_choices[i % len(mcu_choices)]
        vb = generate_advanced_mcu_controller(f"brd_mcu_var_{i + 1:02d}", mcu_id=mcu, seed=seed)
        loads = _default_loads_for_board(vb)
        layers = 4 if (i % 2 == 1) else 2
        vb.architecture.copper_layers = layers
        vb.spec.copper_layers = layers
        vb.architecture.board_width_mm += (i % 3) * 5.0
        vb.architecture.board_height_mm += (i % 2) * 5.0
        if i % 3 == 2:
            _mutate_ldo_regulator(vb, "ams1117", loads)
        _mutate_passives_and_led(
            vb,
            ("4u7_0603", "10uF_0805", "1uF_0603")[i % 3],
            ("10uF_0805", "22uF_0805", "4u7_0603")[(i + 1) % 3],
            ("4.7k", "10k")[i % 2],
            ("green_1k", "red_330", "blue_1k", "amber_330")[i % 4],
        )
        vb.description = (
            f"{vb.description} Variant {i + 1}: {mcu}, {layers}-layer stackup, "
            f"{vb.architecture.board_width_mm:.0f}x{vb.architecture.board_height_mm:.0f}mm."
        )
        _variant_metadata(parent_mcu, vb, {"mcu": mcu, "layers": layers, "index": i + 1}, seed)
        all_variants.append(vb)

    # 2. Communication Controller variations
    parent_comm = generate_communication_controller("brd_comm_can_01", comm_type="CAN", seed=42)
    for i in range(n):
        seed = base_seed + 100 + i
        ctype = "RS485" if i % 2 == 1 else "CAN"
        vb = generate_communication_controller(f"brd_comm_var_{i + 1:02d}", comm_type=ctype, seed=seed)
        layers = 4 if i >= 3 else 2
        vb.architecture.copper_layers = layers
        vb.spec.copper_layers = layers
        vb.architecture.board_width_mm += i * 2.5
        _mutate_passives_and_led(vb, ("1uF_0603", "4u7_0603")[i % 2], ("10uF_0805", "22uF_0805")[i % 2], ("4.7k", "10k")[i % 2], ("green_1k", "red_330", "amber_330")[i % 3])
        _variant_metadata(parent_comm, vb, {"comm_type": ctype, "layers": layers, "index": i + 1}, seed)
        all_variants.append(vb)

    # 3. Mixed-Signal Controller variations
    parent_mixed = generate_mixed_signal_controller("brd_mixed_sig_01", seed=42)
    for i in range(n):
        seed = base_seed + 200 + i
        vb = generate_mixed_signal_controller(f"brd_mixed_var_{i + 1:02d}", seed=seed)
        vb.architecture.board_width_mm += i * 3.0
        vb.architecture.board_height_mm += (i % 2) * 5.0
        _mutate_passives_and_led(vb, ("1uF_0603", "4u7_0603")[i % 2], ("10uF_0805", "22uF_0805")[i % 2], ("4.7k", "10k")[i % 2], ("green_1k", "blue_1k")[i % 2])
        _variant_metadata(parent_mixed, vb, {"width_delta": i * 3.0, "layers": 4, "index": i + 1}, seed)
        all_variants.append(vb)

    # 4. Low-Voltage Actuator Controller variations
    parent_act = generate_low_voltage_actuator_controller("brd_actuator_lv_01", seed=42)
    for i in range(n):
        seed = base_seed + 300 + i
        vb = generate_low_voltage_actuator_controller(f"brd_act_var_{i + 1:02d}", seed=seed)
        vb.architecture.copper_layers = 4 if i % 2 == 1 else 2
        vb.spec.copper_layers = vb.architecture.copper_layers
        vb.architecture.board_width_mm += (i + 1) * 2.0
        _mutate_passives_and_led(vb, ("1uF_0603", "4u7_0603")[i % 2], ("10uF_0805", "22uF_0805")[i % 2], ("4.7k", "10k")[i % 2], ("red_330", "amber_330")[i % 2])
        _variant_metadata(parent_act, vb, {"layers": vb.architecture.copper_layers, "index": i + 1}, seed)
        all_variants.append(vb)

    # 5. USB-UART Programmer variations
    parent_uart = generate_usb_uart_programmer("brd_prog_uart_01", seed=42)
    for i in range(n):
        seed = base_seed + 400 + i
        vb = generate_usb_uart_programmer(f"brd_uart_var_{i + 1:02d}", seed=seed)
        vb.architecture.board_width_mm += i * 2.5
        _mutate_passives_and_led(vb, ("1uF_0603", "4u7_0603")[i % 2], ("10uF_0805", "22uF_0805")[i % 2], ("10k", "4.7k")[i % 2], ("green_1k", "blue_1k", "amber_330")[i % 3])
        _variant_metadata(parent_uart, vb, {"width_delta": i * 2.5, "index": i + 1}, seed)
        all_variants.append(vb)

    # 6. SWD / JTAG / ISP / FPGA Programmer variations
    parent_swd = generate_swd_debugger("brd_prog_swd_01", seed=42)
    prog_modes = [
        ("swd", generate_swd_debugger),
        ("jtag", generate_jtag_programmer),
        ("isp", generate_isp_spi_programmer),
    ]
    for i in range(n):
        seed = base_seed + 500 + i
        tag, fn = prog_modes[i % len(prog_modes)]
        vb = fn(f"brd_dbg_{tag}_var_{i + 1:02d}", seed=seed)
        vb.architecture.copper_layers = 4 if i >= 3 else 2
        vb.spec.copper_layers = vb.architecture.copper_layers
        _mutate_passives_and_led(vb, ("1uF_0603", "4u7_0603")[i % 2], ("10uF_0805", "22uF_0805")[i % 2], ("10k", "4.7k")[i % 2], ("green_1k", "amber_330")[i % 2])
        _variant_metadata(parent_swd, vb, {"mode": tag, "layers": vb.architecture.copper_layers, "index": i + 1}, seed)
        all_variants.append(vb)

    parent_fpga = generate_fpga_programmer_adapter("brd_prog_fpga_01", seed=42)
    fpga_families = [
        "Lattice_iCE40",
        "Xilinx_Artix7",
        "Lattice_ECP5",
        "Xilinx_Spartan7",
        "Altera_MAX10",
    ]
    for i in range(n):
        seed = base_seed + 600 + i
        fam = fpga_families[i % len(fpga_families)]
        vb = generate_fpga_programmer_adapter(f"brd_fpga_var_{i + 1:02d}", target_fpga_family=fam, seed=seed)
        vb.architecture.board_width_mm += (i % 3) * 4.0
        _mutate_passives_and_led(vb, ("1uF_0603", "4u7_0603")[i % 2], ("10uF_0805", "22uF_0805")[i % 2], ("10k", "4.7k")[i % 2], ("blue_1k", "green_1k")[i % 2])
        _variant_metadata(parent_fpga, vb, {"target_fpga_family": fam, "index": i + 1}, seed)
        all_variants.append(vb)

    return all_variants


def generate_expanded_board_corpus(base_seed: int = 1000) -> list[BoardSystemIR]:
    """P21.2: Generate ~192 electrically distinct, verified V3 boards across 24 disjoint sub-families."""
    variants: list[BoardSystemIR] = []
    seed = base_seed

    def _emit(
        parent_ref: BoardSystemIR,
        parent_fam_id: str,
        partition: str,
        vb: BoardSystemIR,
        ldo: str,
        c_in: str,
        c_out: str,
        pullup: str,
        led: str,
        layers: int,
        sensor: str = "none",
        supervisor: bool = False,
        buck12v: bool = False,
        extra_tag: dict[str, Any] | None = None,
    ) -> None:
        nonlocal seed
        seed += 1
        loads = _default_loads_for_board(vb)
        vb.architecture.copper_layers = layers
        vb.spec.copper_layers = layers
        _mutate_ldo_regulator(vb, ldo, loads)
        _mutate_passives_and_led(vb, c_in, c_out, pullup, led)
        if sensor != "none":
            _attach_i2c_sensor(vb, sensor, loads)
        if supervisor:
            _attach_reset_supervisor(vb, loads)
        if buck12v:
            _attach_buck_12v_prestage(vb, loads)
        _recompute_nets_from_connections(vb)
        mut = {
            "ldo": ldo, "c_in": c_in, "c_out": c_out, "pullup": pullup,
            "led": led, "layers": layers, "sensor": sensor,
            "supervisor": supervisor, "buck12v": buck12v, **(extra_tag or {}),
        }
        vb.description = (
            f"{vb.description} Config: LDO={ldo}, C_OUT={c_out}, pullup={pullup}, "
            f"sensor={sensor}, sup={'TPS3808' if supervisor else 'none'}, "
            f"pwr={'12V_BUCK+LDO' if buck12v else 'USB_5V'}, {layers}L."
        )
        _variant_metadata(parent_ref, vb, mut, seed, partition=partition, parent_override_id=parent_fam_id)
        variants.append(vb)

    # A. Advanced MCU Controllers (5 train families x 8 + 1 val family x 6 = 46 boards)
    p_mcu = generate_advanced_mcu_controller("parent_mcu_ref", mcu_id="STM32F103C8T6", seed=42)
    mcu_train_cfgs = [
        ("parent_mcu_stm32", "STM32F103C8T6", "train", [
            ("ap2112k", "1uF_0603", "10uF_0805", "4.7k", "green_1k", 2, "none", False),
            ("ap2112k", "4u7_0603", "22uF_0805", "10k", "blue_1k", 4, "none", False),
            ("ams1117", "1uF_0603", "22uF_0805", "4.7k", "red_330", 2, "none", True),
            ("ams1117", "4u7_0603", "10uF_0805", "10k", "amber_330", 4, "bme280", False),
            ("mcp1700", "1uF_0603", "4u7_0603", "4.7k", "green_1k", 2, "none", False),
            ("mcp1700", "4u7_0603", "10uF_0805", "10k", "blue_1k", 2, "bme280", True),
            ("ap2112k", "10uF_0805", "22uF_0805", "4.7k", "amber_330", 4, "ina219", True),
            ("ams1117", "10uF_0805", "22uF_0805", "10k", "green_1k", 4, "ina219", False),
        ]),
        ("parent_mcu_rp2040", "RP2040", "train", [
            ("ap2112k", "1uF_0603", "10uF_0805", "4.7k", "blue_1k", 2, "none", False),
            ("ap2112k", "4u7_0603", "22uF_0805", "10k", "green_1k", 4, "bme280", False),
            ("ams1117", "1uF_0603", "22uF_0805", "4.7k", "amber_330", 4, "none", True),
            ("ams1117", "4u7_0603", "10uF_0805", "10k", "red_330", 2, "ina219", False),
            ("mcp1700", "1uF_0603", "4u7_0603", "4.7k", "green_1k", 2, "none", True),
            ("ap2112k", "10uF_0805", "22uF_0805", "10k", "red_330", 4, "bme280", True),
            ("ams1117", "10uF_0805", "22uF_0805", "4.7k", "blue_1k", 2, "ina219", True),
            ("mcp1700", "4u7_0603", "10uF_0805", "10k", "amber_330", 2, "bme280", False),
        ]),
        ("parent_mcu_esp32", "ESP32-WROOM-32E-N4", "train", [
            ("ap2112k", "1uF_0603", "22uF_0805", "4.7k", "blue_1k", 2, "none", False),
            ("ap2112k", "4u7_0603", "10uF_0805", "10k", "green_1k", 4, "bme280", False),
            ("ap2112k", "10uF_0805", "22uF_0805", "4.7k", "amber_330", 4, "ina219", True),
            ("ams1117", "1uF_0603", "22uF_0805", "4.7k", "red_330", 2, "none", True),
            ("ams1117", "4u7_0603", "10uF_0805", "10k", "blue_1k", 4, "bme280", True),
            ("ams1117", "10uF_0805", "22uF_0805", "4.7k", "green_1k", 2, "ina219", False),
            ("mcp1700", "1uF_0603", "4u7_0603", "4.7k", "red_330", 2, "none", False),
            ("ap2112k", "4u7_0603", "22uF_0805", "4.7k", "red_330", 4, "none", True),
        ]),
        ("parent_mcu_avr", "ATMEGA328P-AU", "train", [
            ("ap2112k", "1uF_0603", "10uF_0805", "4.7k", "green_1k", 2, "none", False),
            ("ap2112k", "4u7_0603", "22uF_0805", "10k", "amber_330", 4, "bme280", False),
            ("ams1117", "1uF_0603", "10uF_0805", "4.7k", "red_330", 2, "none", True),
            ("ams1117", "4u7_0603", "22uF_0805", "10k", "blue_1k", 4, "ina219", False),
            ("mcp1700", "1uF_0603", "4u7_0603", "4.7k", "green_1k", 2, "none", True),
            ("mcp1700", "4u7_0603", "10uF_0805", "10k", "amber_330", 2, "ina219", False),
        ]),
    ]
    for fam_id, mcu, part, rows in mcu_train_cfgs:
        for idx, (ldo, ci, co, pu, led, lyr, sens, sup) in enumerate(rows, 1):
            vb = generate_advanced_mcu_controller(f"exp_{fam_id}_{idx:02d}", mcu_id=mcu, seed=seed + idx)
            _emit(p_mcu, fam_id, part, vb, ldo, ci, co, pu, led, lyr, sensor=sens, supervisor=sup, extra_tag={"mcu": mcu})

    # 12V Buck + MCU family (train) + validation MCU family
    for idx, (mcu, ldo, ci, co, pu, led, lyr, sens, sup) in enumerate([
        ("STM32F103C8T6", "ap2112k", "1uF_0603", "10uF_0805", "4.7k", "green_1k", 2, "none", False),
        ("STM32F103C8T6", "ams1117", "4u7_0603", "22uF_0805", "10k", "blue_1k", 4, "none", True),
        ("RP2040", "ap2112k", "1uF_0603", "22uF_0805", "4.7k", "amber_330", 4, "ina219", False),
        ("RP2040", "ams1117", "10uF_0805", "10uF_0805", "10k", "red_330", 2, "bme280", True),
        ("ATMEGA328P-AU", "ap2112k", "1uF_0603", "4u7_0603", "4.7k", "green_1k", 2, "none", True),
        ("ATMEGA328P-AU", "ams1117", "4u7_0603", "22uF_0805", "10k", "blue_1k", 4, "ina219", False),
    ], 1):
        vb = generate_advanced_mcu_controller(f"exp_mcu_buck12v_{idx:02d}", mcu_id=mcu, seed=seed + idx)
        _emit(p_mcu, "parent_mcu_buck12v", "train", vb, ldo, ci, co, pu, led, lyr, sensor=sens, supervisor=sup, buck12v=True, extra_tag={"mcu": mcu})

    for idx, (mcu, ldo, ci, co, pu, led, lyr, sens, sup) in enumerate([
        ("STM32F103C8T6", "ap2112k", "4u7_0603", "10uF_0805", "10k", "red_330", 4, "ina219", True),
        ("STM32F103C8T6", "ams1117", "1uF_0603", "4u7_0603", "4.7k", "blue_1k", 2, "bme280", True),
        ("RP2040", "ap2112k", "10uF_0805", "4u7_0603", "10k", "amber_330", 2, "ina219", False),
        ("ESP32-WROOM-32E-N4", "ams1117", "10uF_0805", "10uF_0805", "4.7k", "amber_330", 4, "bme280", False),
        ("ATMEGA328P-AU", "ap2112k", "4u7_0603", "22uF_0805", "4.7k", "blue_1k", 4, "ina219", True),
        ("STM32F103C8T6", "ams1117", "10uF_0805", "22uF_0805", "4.7k", "green_1k", 2, "ina219", True),
    ], 1):
        vb = generate_advanced_mcu_controller(f"exp_val_mcu_{idx:02d}", mcu_id=mcu, seed=seed + idx)
        _emit(p_mcu, "parent_val_mcu_stm32_plus", "validation", vb, ldo, ci, co, pu, led, lyr, sensor=sens, supervisor=sup, extra_tag={"mcu": mcu})

    # B. Communication Controllers (CAN & RS485: 3 train families + 1 val family = 28 boards)
    p_comm = generate_communication_controller("parent_comm_ref", comm_type="CAN", seed=42)
    comm_groups = [
        ("parent_comm_can_stm32", "CAN", "train", [
            ("STM32F103C8T6", "ap2112k", "1uF_0603", "10uF_0805", "4.7k", "green_1k", 2, "none", False, False),
            ("STM32F103C8T6", "ap2112k", "4u7_0603", "22uF_0805", "10k", "blue_1k", 4, "ina219", False, False),
            ("STM32F103C8T6", "ams1117", "1uF_0603", "22uF_0805", "4.7k", "red_330", 2, "none", True, False),
            ("STM32F103C8T6", "ams1117", "4u7_0603", "10uF_0805", "10k", "amber_330", 4, "bme280", True, False),
            ("RP2040", "ap2112k", "1uF_0603", "22uF_0805", "4.7k", "green_1k", 4, "none", False, False),
            ("ATMEGA328P-AU", "ams1117", "1uF_0603", "10uF_0805", "10k", "blue_1k", 2, "none", True, False),
            ("STM32F103C8T6", "mcp1700", "1uF_0603", "4u7_0603", "4.7k", "amber_330", 2, "none", False, False),
            ("STM32F103C8T6", "ap2112k", "10uF_0805", "22uF_0805", "4.7k", "red_330", 4, "none", False, True),
        ]),
        ("parent_comm_rs485_stm32", "RS485", "train", [
            ("STM32F103C8T6", "ap2112k", "1uF_0603", "10uF_0805", "4.7k", "green_1k", 2, "none", False, False),
            ("STM32F103C8T6", "ap2112k", "4u7_0603", "22uF_0805", "10k", "amber_330", 4, "ina219", False, False),
            ("STM32F103C8T6", "ams1117", "1uF_0603", "22uF_0805", "4.7k", "red_330", 2, "bme280", True, False),
            ("RP2040", "ap2112k", "4u7_0603", "10uF_0805", "10k", "blue_1k", 4, "none", True, False),
            ("ATMEGA328P-AU", "ams1117", "1uF_0603", "4u7_0603", "4.7k", "green_1k", 2, "none", False, False),
            ("STM32F103C8T6", "mcp1700", "4u7_0603", "10uF_0805", "10k", "blue_1k", 2, "none", True, False),
            ("STM32F103C8T6", "ap2112k", "10uF_0805", "22uF_0805", "4.7k", "amber_330", 4, "none", True, True),
            ("STM32F103C8T6", "ams1117", "10uF_0805", "10uF_0805", "10k", "red_330", 2, "ina219", False, True),
        ]),
        ("parent_comm_can_buck12v", "CAN", "train", [
            ("STM32F103C8T6", "ap2112k", "1uF_0603", "10uF_0805", "4.7k", "blue_1k", 4, "none", False, True),
            ("STM32F103C8T6", "ams1117", "4u7_0603", "22uF_0805", "10k", "green_1k", 2, "none", True, True),
            ("RP2040", "ap2112k", "4u7_0603", "10uF_0805", "4.7k", "amber_330", 4, "bme280", False, True),
            ("RP2040", "ams1117", "10uF_0805", "22uF_0805", "10k", "red_330", 2, "ina219", True, True),
            ("ATMEGA328P-AU", "ap2112k", "1uF_0603", "22uF_0805", "10k", "green_1k", 4, "none", False, True),
            ("ATMEGA328P-AU", "ams1117", "4u7_0603", "10uF_0805", "4.7k", "blue_1k", 2, "none", True, True),
        ]),
        ("parent_val_comm_rs485_plus", "RS485", "validation", [
            ("RP2040", "ams1117", "4u7_0603", "22uF_0805", "4.7k", "red_330", 4, "ina219", True, False),
            ("ATMEGA328P-AU", "ap2112k", "10uF_0805", "10uF_0805", "10k", "blue_1k", 4, "bme280", True, False),
            ("STM32F103C8T6", "ams1117", "1uF_0603", "4u7_0603", "10k", "amber_330", 4, "bme280", False, True),
            ("RP2040", "ap2112k", "10uF_0805", "22uF_0805", "4.7k", "green_1k", 2, "ina219", False, True),
            ("ATMEGA328P-AU", "ams1117", "4u7_0603", "10uF_0805", "10k", "red_330", 4, "none", True, True),
            ("STM32F103C8T6", "mcp1700", "1uF_0603", "10uF_0805", "4.7k", "blue_1k", 2, "ina219", True, False),
        ]),
    ]
    for fam_id, ctype, part, rows in comm_groups:
        for idx, (mcu, ldo, ci, co, pu, led, lyr, sens, sup, b12) in enumerate(rows, 1):
            vb = generate_communication_controller(f"exp_{fam_id}_{idx:02d}", comm_type=ctype, seed=seed + idx)
            _swap_comm_mcu(vb, mcu)
            _emit(p_comm, fam_id, part, vb, ldo, ci, co, pu, led, lyr, sensor=sens, supervisor=sup, buck12v=b12, extra_tag={"comm": ctype, "mcu": mcu})

    # C. Mixed-Signal Controllers (2 train families + 1 val family = 22 boards)
    p_mix = generate_mixed_signal_controller("parent_mix_ref", seed=42)
    rc_choices = [
        ("RES-1K-0603", "RC0603FR-071KL", "1k", "CAP-10N-0603", "GRM188R71H103KA01D", "10nF", 15915.0),
        ("RES-330R-0603", "RC0603FR-07330RL", "330", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", 4823.0),
        ("RES-10K-0603", "RC0603FR-0710KL", "10k", "CAP-1N-0603", "GRM1885C1H102JA01D", "1nF", 15915.0),
        ("RES-4K7-0603", "RC0603FR-074K7L", "4.7k", "CAP-10N-0603", "GRM188R71H103KA01D", "10nF", 3386.0),
    ]
    mix_groups = [
        ("parent_mixed_opa2340", "opa2340", "train", False, [
            ("ap2112k", "1uF_0603", "10uF_0805", "4.7k", "green_1k", 0, False),
            ("ap2112k", "4u7_0603", "22uF_0805", "10k", "blue_1k", 1, True),
            ("ams1117", "1uF_0603", "22uF_0805", "4.7k", "red_330", 2, False),
            ("ams1117", "4u7_0603", "10uF_0805", "10k", "amber_330", 3, True),
            ("mcp1700", "1uF_0603", "4u7_0603", "4.7k", "green_1k", 1, False),
            ("mcp1700", "4u7_0603", "10uF_0805", "10k", "blue_1k", 2, True),
            ("ap2112k", "10uF_0805", "22uF_0805", "4.7k", "amber_330", 3, False),
            ("ams1117", "10uF_0805", "22uF_0805", "10k", "green_1k", 0, True),
        ]),
        ("parent_mixed_mcp6002", "mcp6002", "train", False, [
            ("ap2112k", "1uF_0603", "10uF_0805", "4.7k", "blue_1k", 0, False),
            ("ap2112k", "4u7_0603", "22uF_0805", "10k", "amber_330", 1, True),
            ("ams1117", "1uF_0603", "10uF_0805", "10k", "red_330", 2, True),
            ("ams1117", "4u7_0603", "22uF_0805", "4.7k", "green_1k", 3, False),
            ("mcp1700", "1uF_0603", "4u7_0603", "4.7k", "blue_1k", 0, True),
            ("mcp1700", "4u7_0603", "10uF_0805", "10k", "amber_330", 3, False),
            ("ap2112k", "10uF_0805", "22uF_0805", "10k", "red_330", 2, False),
            ("ams1117", "10uF_0805", "22uF_0805", "4.7k", "green_1k", 1, True),
        ]),
        ("parent_val_mixed_buck12v", "opa2340", "validation", True, [
            ("ap2112k", "1uF_0603", "10uF_0805", "4.7k", "green_1k", 0, True),
            ("ams1117", "4u7_0603", "22uF_0805", "10k", "blue_1k", 1, False),
            ("ap2112k", "4u7_0603", "22uF_0805", "4.7k", "red_330", 2, True),
            ("ams1117", "1uF_0603", "10uF_0805", "10k", "amber_330", 3, False),
            ("ap2112k", "10uF_0805", "4u7_0603", "10k", "green_1k", 1, True),
            ("ams1117", "10uF_0805", "22uF_0805", "4.7k", "blue_1k", 3, True),
        ]),
    ]
    for fam_id, opamp_k, part, b12, rows in mix_groups:
        for idx, (ldo, ci, co, pu, led, rc_idx, sup) in enumerate(rows, 1):
            vb = generate_mixed_signal_controller(f"exp_{fam_id}_{idx:02d}", seed=seed + idx)
            if part == "validation" and idx % 2 == 0:
                op_use = "mcp6002"
            else:
                op_use = opamp_k
            _mutate_mixed_signal(vb, op_use, rc_choices[rc_idx])
            _emit(p_mix, fam_id, part, vb, ldo, ci, co, pu, led, 4, supervisor=sup, buck12v=b12, extra_tag={"opamp": op_use, "aaf_rc": rc_choices[rc_idx][2]})

    # D. Low-Voltage Actuator Controllers (2 train families + 1 val family = 18 boards)
    p_act = generate_low_voltage_actuator_controller("parent_act_ref", seed=42)
    act_groups = [
        ("parent_act_lv_5v", "train", False, [
            ("ap2112k", "1uF_0603", "10uF_0805", "4.7k", "green_1k", 2, "330", False),
            ("ap2112k", "4u7_0603", "22uF_0805", "10k", "red_330", 4, "1k", True),
            ("ams1117", "1uF_0603", "22uF_0805", "4.7k", "amber_330", 2, "1k", False),
            ("ams1117", "4u7_0603", "10uF_0805", "10k", "blue_1k", 4, "330", True),
            ("mcp1700", "1uF_0603", "4u7_0603", "4.7k", "green_1k", 2, "330", True),
            ("mcp1700", "4u7_0603", "10uF_0805", "10k", "red_330", 2, "1k", False),
        ]),
        ("parent_act_lv_12v", "train", True, [
            ("ap2112k", "1uF_0603", "10uF_0805", "4.7k", "blue_1k", 2, "330", False),
            ("ap2112k", "4u7_0603", "22uF_0805", "10k", "green_1k", 4, "1k", True),
            ("ams1117", "1uF_0603", "22uF_0805", "4.7k", "red_330", 4, "330", True),
            ("ams1117", "10uF_0805", "10uF_0805", "10k", "amber_330", 2, "1k", False),
            ("ap2112k", "10uF_0805", "22uF_0805", "4.7k", "amber_330", 4, "4.7k", False),
            ("ams1117", "4u7_0603", "22uF_0805", "4.7k", "green_1k", 2, "4.7k", True),
        ]),
        ("parent_val_act_pwm", "validation", False, [
            ("ap2112k", "10uF_0805", "4u7_0603", "10k", "amber_330", 4, "4.7k", True),
            ("ams1117", "10uF_0805", "4u7_0603", "4.7k", "blue_1k", 2, "4.7k", True),
            ("mcp1700", "1uF_0603", "22uF_0805", "10k", "amber_330", 4, "330", False),
            ("ap2112k", "4u7_0603", "4u7_0603", "4.7k", "red_330", 4, "4.7k", False),
            ("ams1117", "1uF_0603", "4u7_0603", "10k", "green_1k", 2, "330", True),
            ("mcp1700", "4u7_0603", "22uF_0805", "4.7k", "blue_1k", 4, "1k", True),
        ]),
    ]
    for fam_id, part, b12, rows in act_groups:
        for idx, (ldo, ci, co, pu, led, lyr, rg, sup) in enumerate(rows, 1):
            vb = generate_low_voltage_actuator_controller(f"exp_{fam_id}_{idx:02d}", seed=seed + idx)
            _mutate_actuator(vb, rg)
            _emit(p_act, fam_id, part, vb, ldo, ci, co, pu, led, lyr, supervisor=sup, buck12v=b12, extra_tag={"r_gate": rg})

    # E. USB-UART Programmers (2 train families = 14 boards)
    p_uart = generate_usb_uart_programmer("parent_uart_ref", seed=42)
    uart_groups = [
        ("parent_uart_cp2102_std", "train", [
            ("ap2112k", "1uF_0603", "10uF_0805", "10k", "green_1k", 2, False),
            ("ap2112k", "4u7_0603", "22uF_0805", "4.7k", "blue_1k", 4, False),
            ("ams1117", "1uF_0603", "10uF_0805", "10k", "red_330", 2, False),
            ("ams1117", "4u7_0603", "22uF_0805", "4.7k", "amber_330", 4, False),
            ("mcp1700", "1uF_0603", "4u7_0603", "10k", "green_1k", 2, False),
            ("mcp1700", "4u7_0603", "10uF_0805", "4.7k", "blue_1k", 2, False),
            ("ap2112k", "10uF_0805", "22uF_0805", "10k", "amber_330", 2, False),
            ("ams1117", "10uF_0805", "22uF_0805", "4.7k", "green_1k", 4, False),
        ]),
        ("parent_uart_cp2102_sup", "train", [
            ("ap2112k", "1uF_0603", "10uF_0805", "4.7k", "green_1k", 2, True),
            ("ap2112k", "4u7_0603", "22uF_0805", "10k", "blue_1k", 4, True),
            ("ams1117", "1uF_0603", "22uF_0805", "4.7k", "red_330", 2, True),
            ("ams1117", "4u7_0603", "10uF_0805", "10k", "amber_330", 4, True),
            ("mcp1700", "1uF_0603", "4u7_0603", "4.7k", "green_1k", 2, True),
            ("mcp1700", "4u7_0603", "10uF_0805", "10k", "amber_330", 4, True),
        ]),
    ]
    for fam_id, part, rows in uart_groups:
        for idx, (ldo, ci, co, pu, led, lyr, sup) in enumerate(rows, 1):
            vb = generate_usb_uart_programmer(f"exp_{fam_id}_{idx:02d}", seed=seed + idx)
            _emit(p_uart, fam_id, part, vb, ldo, ci, co, pu, led, lyr, supervisor=sup)

    # F. SWD / JTAG / ISP Programmers (3 train families + 1 val family = 30 boards)
    p_swd = generate_swd_debugger("parent_swd_ref", seed=42)
    dbg_groups = [
        ("parent_swd_ft2232", generate_swd_debugger, "train", [
            ("ap2112k", "1uF_0603", "10uF_0805", "10k", "green_1k", 2, False),
            ("ap2112k", "4u7_0603", "22uF_0805", "4.7k", "blue_1k", 4, True),
            ("ams1117", "1uF_0603", "10uF_0805", "10k", "red_330", 2, False),
            ("ams1117", "4u7_0603", "22uF_0805", "4.7k", "amber_330", 4, True),
            ("mcp1700", "1uF_0603", "4u7_0603", "10k", "green_1k", 2, False),
            ("mcp1700", "4u7_0603", "10uF_0805", "4.7k", "blue_1k", 4, True),
            ("ap2112k", "10uF_0805", "22uF_0805", "10k", "amber_330", 4, False),
            ("ams1117", "10uF_0805", "22uF_0805", "4.7k", "green_1k", 2, True),
        ]),
        ("parent_jtag_ft2232", generate_jtag_programmer, "train", [
            ("ap2112k", "1uF_0603", "10uF_0805", "10k", "blue_1k", 2, False),
            ("ap2112k", "4u7_0603", "22uF_0805", "4.7k", "green_1k", 4, True),
            ("ams1117", "1uF_0603", "22uF_0805", "10k", "red_330", 2, False),
            ("ams1117", "4u7_0603", "10uF_0805", "4.7k", "amber_330", 4, True),
            ("mcp1700", "1uF_0603", "4u7_0603", "10k", "blue_1k", 2, True),
            ("mcp1700", "4u7_0603", "10uF_0805", "4.7k", "green_1k", 2, False),
            ("ap2112k", "10uF_0805", "22uF_0805", "4.7k", "red_330", 4, False),
            ("ams1117", "10uF_0805", "22uF_0805", "10k", "blue_1k", 4, True),
        ]),
        ("parent_isp_spi_ft2232", generate_isp_spi_programmer, "train", [
            ("ap2112k", "1uF_0603", "10uF_0805", "10k", "green_1k", 2, False),
            ("ap2112k", "4u7_0603", "22uF_0805", "4.7k", "amber_330", 4, True),
            ("ams1117", "1uF_0603", "10uF_0805", "4.7k", "red_330", 2, False),
            ("ams1117", "4u7_0603", "22uF_0805", "10k", "blue_1k", 4, True),
            ("mcp1700", "1uF_0603", "4u7_0603", "10k", "amber_330", 2, True),
            ("mcp1700", "4u7_0603", "10uF_0805", "4.7k", "red_330", 2, False),
            ("ap2112k", "10uF_0805", "22uF_0805", "10k", "blue_1k", 4, False),
            ("ams1117", "10uF_0805", "22uF_0805", "4.7k", "green_1k", 2, True),
        ]),
        ("parent_val_swd_prog", generate_swd_debugger, "validation", [
            ("ap2112k", "1uF_0603", "22uF_0805", "4.7k", "red_330", 4, False),
            ("ams1117", "4u7_0603", "4u7_0603", "10k", "blue_1k", 2, True),
            ("mcp1700", "10uF_0805", "10uF_0805", "4.7k", "amber_330", 4, False),
            ("ap2112k", "4u7_0603", "4u7_0603", "10k", "green_1k", 4, True),
            ("ams1117", "1uF_0603", "22uF_0805", "10k", "amber_330", 2, False),
            ("mcp1700", "1uF_0603", "10uF_0805", "4.7k", "red_330", 4, True),
        ]),
    ]
    for fam_id, fn, part, rows in dbg_groups:
        for idx, (ldo, ci, co, pu, led, lyr, sup) in enumerate(rows, 1):
            vb = fn(f"exp_{fam_id}_{idx:02d}", seed=seed + idx)
            _emit(p_swd, fam_id, part, vb, ldo, ci, co, pu, led, lyr, supervisor=sup)

    # G. FPGA Programmers (2 train families + 1 val family = 22 boards)
    p_fpga = generate_fpga_programmer_adapter("parent_fpga_ref", seed=42)
    fpga_groups = [
        ("parent_fpga_lattice", "train", ["Lattice_iCE40", "Lattice_ECP5", "Lattice_MachXO2", "Lattice_CrossLink"], [
            ("ap2112k", "1uF_0603", "10uF_0805", "10k", "blue_1k", 2, False),
            ("ap2112k", "4u7_0603", "22uF_0805", "4.7k", "green_1k", 4, True),
            ("ams1117", "1uF_0603", "22uF_0805", "10k", "amber_330", 2, False),
            ("ams1117", "4u7_0603", "10uF_0805", "4.7k", "red_330", 4, True),
            ("mcp1700", "1uF_0603", "4u7_0603", "10k", "green_1k", 2, False),
            ("mcp1700", "4u7_0603", "10uF_0805", "4.7k", "blue_1k", 4, True),
            ("ap2112k", "10uF_0805", "22uF_0805", "4.7k", "red_330", 4, False),
            ("ams1117", "10uF_0805", "22uF_0805", "10k", "blue_1k", 2, True),
        ]),
        ("parent_fpga_xilinx", "train", ["Xilinx_Artix7", "Xilinx_Spartan7", "Xilinx_Kintex7", "Xilinx_Zynq7000"], [
            ("ap2112k", "1uF_0603", "10uF_0805", "10k", "green_1k", 2, False),
            ("ap2112k", "4u7_0603", "22uF_0805", "4.7k", "amber_330", 4, True),
            ("ams1117", "1uF_0603", "10uF_0805", "4.7k", "red_330", 2, False),
            ("ams1117", "4u7_0603", "22uF_0805", "10k", "blue_1k", 4, True),
            ("mcp1700", "1uF_0603", "4u7_0603", "10k", "amber_330", 2, True),
            ("mcp1700", "4u7_0603", "10uF_0805", "4.7k", "red_330", 2, False),
            ("ap2112k", "10uF_0805", "22uF_0805", "10k", "blue_1k", 4, True),
            ("ams1117", "10uF_0805", "22uF_0805", "4.7k", "green_1k", 4, False),
        ]),
        ("parent_val_fpga_altera", "validation", ["Altera_MAX10", "Altera_CycloneV", "Efinix_Trion_SPI"], [
            ("ap2112k", "1uF_0603", "4u7_0603", "4.7k", "red_330", 4, False),
            ("ams1117", "4u7_0603", "4u7_0603", "10k", "amber_330", 4, True),
            ("mcp1700", "10uF_0805", "22uF_0805", "4.7k", "green_1k", 2, False),
            ("ap2112k", "10uF_0805", "10uF_0805", "10k", "blue_1k", 4, True),
            ("ams1117", "1uF_0603", "22uF_0805", "10k", "green_1k", 2, False),
            ("mcp1700", "4u7_0603", "22uF_0805", "4.7k", "red_330", 4, True),
        ]),
    ]
    for fam_id, part, tfams, rows in fpga_groups:
        for idx, (ldo, ci, co, pu, led, lyr, sup) in enumerate(rows, 1):
            tf = tfams[(idx - 1) % len(tfams)]
            vb = generate_fpga_programmer_adapter(f"exp_{fam_id}_{idx:02d}", target_fpga_family=tf, seed=seed + idx)
            _emit(p_fpga, fam_id, part, vb, ldo, ci, co, pu, led, lyr, supervisor=sup, extra_tag={"target_fpga_family": tf})

    return variants


def generate_board_fault_repair_pairs() -> list[dict[str, Any]]:
    """Construct verified board-level faulted -> repaired engineering datasets."""
    pairs: list[dict[str, Any]] = []

    # Fault 1: Missing decoupling capacitor on VCC_3V3 rail -> Restored decoupling
    repaired1 = generate_advanced_mcu_controller("brd_rep_decouple_01")
    faulted1 = repaired1.model_copy(deep=True)
    faulted1.board_id = "brd_flt_decouple_01"
    for r in faulted1.power_tree.rails:
        if r.net_name == "VCC_3V3":
            r.decoupling_refs = []
    pt1_flt = validate_power_tree(faulted1)
    pt1_rep = validate_power_tree(repaired1)
    pairs.append({
        "pair_id": "repair_missing_decoupling_01",
        "fault_category": "missing_rail_decoupling",
        "fault_report": pt1_flt["issues"],
        "repair_summary": "Attach verified C_OUT (10uF) and C_DEC1 (100nF) decoupling capacitors on VCC_3V3 rail.",
        "faulted_passed": pt1_flt["passed"],
        "repaired_passed": pt1_rep["passed"],
        "faulted_board": faulted1.model_dump(mode="json"),
        "repaired_board": repaired1.model_dump(mode="json"),
    })

    # Fault 2: SWD VTREF accidentally set as power_out driving target board -> Fixed to passive/analog_input sense
    repaired2 = generate_swd_debugger("brd_rep_vtref_02")
    faulted2 = repaired2.model_copy(deep=True)
    faulted2.board_id = "brd_flt_vtref_02"
    for c in faulted2.components:
        if c.ref == "J_DBG":
            for p in c.pins:
                if p.pin_name == "VTREF":
                    p.roles = ["power_out"]
    sig2_flt = validate_signals(faulted2)
    sig2_rep = validate_signals(repaired2)
    pairs.append({
        "pair_id": "repair_swd_vtref_power_backfeed_02",
        "fault_category": "swd_vtref_backpower_hazard",
        "fault_report": sig2_flt["issues"],
        "repair_summary": "Configure J_DBG.1 (VTREF) strictly as high-impedance voltage sense (analog_input) feeding TXB0104 VCCB, never power_out.",
        "faulted_passed": sig2_flt["passed"],
        "repaired_passed": sig2_rep["passed"],
        "faulted_board": faulted2.model_dump(mode="json"),
        "repaired_board": repaired2.model_dump(mode="json"),
    })

    # Fault 3: Missing I2C pull-up configuration -> Restored 4.7k pull-ups
    repaired3 = generate_advanced_mcu_controller("brd_rep_i2c_pullup_03")
    faulted3 = repaired3.model_copy(deep=True)
    faulted3.board_id = "brd_flt_i2c_pullup_03"
    for s in faulted3.signal_map.signals:
        if s.interface_category == "I2C":
            s.pull_config = "none"
    sig3_flt = validate_signals(faulted3)
    sig3_rep = validate_signals(repaired3)
    pairs.append({
        "pair_id": "repair_i2c_missing_pullup_03",
        "fault_category": "missing_i2c_pullup",
        "fault_report": sig3_flt["issues"],
        "repair_summary": "Add 4.7k pull-up resistors (R_SCL, R_SDA) on open-drain I2C_SCL and I2C_SDA lines to VCC_3V3.",
        "faulted_passed": sig3_flt["passed"],
        "repaired_passed": sig3_rep["passed"],
        "faulted_board": faulted3.model_dump(mode="json"),
        "repaired_board": repaired3.model_dump(mode="json"),
    })

    # Fault 4: Under-rated LDO capacity (100mA regulator overloaded by STM32 + CAN) -> Upgraded 600mA AP2112K-3.3
    repaired4 = generate_communication_controller("brd_rep_ldo_budget_04", comm_type="CAN")
    faulted4 = repaired4.model_copy(deep=True)
    faulted4.board_id = "brd_flt_ldo_budget_04"
    for c in faulted4.power_tree.converters:
        if c.output_rail == "VCC_3V3":
            c.imax_a = 0.10
    budgets4, thermal4 = compute_power_and_thermal_budgets(
        faulted4, {"U1": (36.0, 75.0), "U_CAN": (10.0, 60.0), "D_PWR": (5.0, 10.0)}
    )
    faulted4.power_tree.budgets = budgets4
    faulted4.thermal_budget = thermal4
    pt4_flt = validate_power_tree(faulted4)
    pt4_rep = validate_power_tree(repaired4)
    pairs.append({
        "pair_id": "repair_under_rated_ldo_04",
        "fault_category": "insufficient_regulator_current_margin",
        "fault_report": pt4_flt["issues"],
        "repair_summary": "Replace undersized 100mA regulator with AP2112K-3.3TRG1 (600mA) providing >300% continuous and peak current margin.",
        "faulted_passed": pt4_flt["passed"],
        "repaired_passed": pt4_rep["passed"],
        "faulted_board": faulted4.model_dump(mode="json"),
        "repaired_board": repaired4.model_dump(mode="json"),
    })

    return pairs
