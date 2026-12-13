"""Seven deterministic parametric circuit generators for Phase 7."""

from __future__ import annotations

import math
import random
from typing import Any

from src.circuit_ir.schemas import CircuitSpec, ConnectionIR, NetIR, ProjectIR
from src.synthetic_generation.base import SyntheticPipeline, component_record_to_ir

GENERATOR_VERSION = "1.0.0"


def _make_nets(names: list[str]) -> list[NetIR]:
    nets: list[NetIR] = []
    for idx, n in enumerate(names, start=1):
        up = n.upper()
        is_gnd = up in {"GND", "AGND", "DGND"}
        is_pwr = is_gnd or any(t in up for t in ("VCC", "VDD", "VBUS", "VIN", "VOUT", "3V3", "5V"))
        nets.append(NetIR(net_id=f"net_{idx}", net_name=n, original_net_name=n, is_power_net=is_pwr, is_ground_net=is_gnd))
    return nets


def generate_voltage_regulator(pipeline: SyntheticPipeline, seed: int = 42, regulator_id: str = "LDO-AP2112K-3V3") -> tuple[ProjectIR, Any]:
    rng = random.Random(seed)
    reg_choices = ["LDO-AP2112K-3V3", "LDO-AMS1117-3V3", "LDO-MCP1700-3V3"]
    chosen_reg = regulator_id if regulator_id in reg_choices else rng.choice(reg_choices)
    u1 = component_record_to_ir("U1", pipeline.get_verified_component(chosen_reg))
    c_in = component_record_to_ir("C1", pipeline.get_verified_component("CAP-1U-0603"), "1uF")
    c_out = component_record_to_ir("C2", pipeline.get_verified_component("CAP-10U-0805"), "10uF")

    nets = _make_nets(["VIN_5V", "VOUT_3V3", "GND"])
    conns: list[ConnectionIR] = []
    if chosen_reg == "LDO-AP2112K-3V3":
        conns = [
            ConnectionIR(connection_id="c1", net_id="net_1", net_name="VIN_5V", from_ref="U1", from_pin="1", to_ref="C1", to_pin="1", electrical_relation="power"),
            ConnectionIR(connection_id="c2", net_id="net_1", net_name="VIN_5V", from_ref="U1", from_pin="1", to_ref="U1", to_pin="3", electrical_relation="power"),
            ConnectionIR(connection_id="c3", net_id="net_2", net_name="VOUT_3V3", from_ref="U1", from_pin="5", to_ref="C2", to_pin="1", electrical_relation="power"),
            ConnectionIR(connection_id="c4", net_id="net_3", net_name="GND", from_ref="U1", from_pin="2", to_ref="C1", to_pin="2", electrical_relation="power"),
            ConnectionIR(connection_id="c5", net_id="net_3", net_name="GND", from_ref="U1", from_pin="2", to_ref="C2", to_pin="2", electrical_relation="power"),
        ]
    else:
        conns = [
            ConnectionIR(connection_id="c1", net_id="net_1", net_name="VIN_5V", from_ref="U1", from_pin="3", to_ref="C1", to_pin="1", electrical_relation="power"),
            ConnectionIR(connection_id="c2", net_id="net_2", net_name="VOUT_3V3", from_ref="U1", from_pin="2", to_ref="C2", to_pin="1", electrical_relation="power"),
            ConnectionIR(connection_id="c3", net_id="net_3", net_name="GND", from_ref="U1", from_pin="1", to_ref="C1", to_pin="2", electrical_relation="power"),
            ConnectionIR(connection_id="c4", net_id="net_3", net_name="GND", from_ref="U1", from_pin="1", to_ref="C2", to_pin="2", electrical_relation="power"),
        ]

    pid = f"syn_reg_{chosen_reg.lower()}_s{seed}"
    ir = ProjectIR(
        project_id=pid, project_name=f"Synthetic LDO {chosen_reg}", family_id="family_regulators",
        source_id="local_golden_kicad", source_licence="MIT",
        spec=CircuitSpec(domain="voltage_regulator", supply_voltages=["VIN_5V", "VOUT_3V3"], functional_blocks=["ldo_regulator", "decoupling"]),
        components=[u1, c_in, c_out], nets=nets, connections=conns,
    )
    return pipeline.finalize_synthetic(ir, "voltage_regulator", GENERATOR_VERSION, seed, {"regulator_id": chosen_reg}, "regulators")


def generate_opamp_circuit(pipeline: SyntheticPipeline, seed: int = 42, gain_pair: tuple[str, str] = ("RES-10K-0603", "RES-10K-0603")) -> tuple[ProjectIR, Any]:
    u1 = component_record_to_ir("U1", pipeline.get_verified_component("OPAMP-MCP6002"))
    r1 = component_record_to_ir("R1", pipeline.get_verified_component(gain_pair[0]), "10k")
    r2 = component_record_to_ir("R2", pipeline.get_verified_component(gain_pair[1]), "10k")
    c1 = component_record_to_ir("C1", pipeline.get_verified_component("CAP-100N-0603"), "100nF")
    nets = _make_nets(["VCC_3V3", "GND", "VIN_SIG", "VOUT_SIG", "FB_NODE", "VREF_MID"])
    conns = [
        ConnectionIR(connection_id="c1", net_id="net_1", net_name="VCC_3V3", from_ref="U1", from_pin="8", to_ref="C1", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c2", net_id="net_2", net_name="GND", from_ref="U1", from_pin="4", to_ref="C1", to_pin="2", electrical_relation="power"),
        ConnectionIR(connection_id="c3", net_id="net_2", net_name="GND", from_ref="U1", from_pin="4", to_ref="R1", to_pin="2", electrical_relation="power"),
        ConnectionIR(connection_id="c4", net_id="net_3", net_name="VIN_SIG", from_ref="U1", from_pin="3", to_ref="U1", to_pin="5", electrical_relation="signal"),
        ConnectionIR(connection_id="c5", net_id="net_4", net_name="VOUT_SIG", from_ref="U1", from_pin="1", to_ref="R2", to_pin="1", electrical_relation="signal"),
        ConnectionIR(connection_id="c6", net_id="net_4", net_name="VOUT_SIG", from_ref="U1", from_pin="1", to_ref="U1", to_pin="7", electrical_relation="signal"),
        ConnectionIR(connection_id="c7", net_id="net_5", net_name="FB_NODE", from_ref="U1", from_pin="2", to_ref="R1", to_pin="1", electrical_relation="signal"),
        ConnectionIR(connection_id="c8", net_id="net_5", net_name="FB_NODE", from_ref="U1", from_pin="2", to_ref="R2", to_pin="2", electrical_relation="signal"),
        ConnectionIR(connection_id="c9", net_id="net_6", net_name="VREF_MID", from_ref="U1", from_pin="6", to_ref="U1", to_pin="7", electrical_relation="signal"),
    ]
    pid = f"syn_opamp_noninv_s{seed}"
    ir = ProjectIR(
        project_id=pid, project_name="Synthetic Non-Inverting OpAmp", family_id="family_amplifiers",
        source_id="local_golden_kicad", source_licence="MIT",
        spec=CircuitSpec(domain="op_amp", supply_voltages=["VCC_3V3"], functional_blocks=["non_inverting_amplifier", "decoupling"], constraints={"theoretical_gain": 2.0}),
        components=[u1, r1, r2, c1], nets=nets, connections=conns,
    )
    return pipeline.finalize_synthetic(ir, "op_amp", GENERATOR_VERSION, seed, {"gain_pair": list(gain_pair)}, "amplifiers")


def generate_analog_filter(pipeline: SyntheticPipeline, seed: int = 42, r_ohms: float = 1000.0, c_farads: float = 100e-9) -> tuple[ProjectIR, Any]:
    fc_hz = round(1.0 / (2.0 * math.pi * r_ohms * c_farads), 2)
    r1 = component_record_to_ir("R1", pipeline.get_verified_component("RES-1K-0603"), "1k")
    c1 = component_record_to_ir("C1", pipeline.get_verified_component("CAP-100N-0603"), "100nF")
    nets = _make_nets(["VIN", "VOUT_FILT", "GND"])
    conns = [
        ConnectionIR(connection_id="c1", net_id="net_1", net_name="VIN", from_ref="R1", from_pin="1", to_ref="R1", to_pin="1", electrical_relation="signal"),
        ConnectionIR(connection_id="c2", net_id="net_2", net_name="VOUT_FILT", from_ref="R1", from_pin="2", to_ref="C1", to_pin="1", electrical_relation="signal"),
        ConnectionIR(connection_id="c3", net_id="net_3", net_name="GND", from_ref="C1", from_pin="2", to_ref="C1", to_pin="2", electrical_relation="power"),
    ]
    pid = f"syn_filter_rc_lpf_s{seed}"
    ir = ProjectIR(
        project_id=pid, project_name=f"Synthetic RC LPF fc={fc_hz}Hz", family_id="family_filters",
        source_id="local_golden_kicad", source_licence="MIT",
        spec=CircuitSpec(domain="analog_filter", functional_blocks=["rc_low_pass"], constraints={"cutoff_hz": fc_hz}),
        components=[r1, c1], nets=nets, connections=conns,
    )
    return pipeline.finalize_synthetic(ir, "analog_filter", GENERATOR_VERSION, seed, {"r_ohms": r_ohms, "c_farads": c_farads, "cutoff_hz": fc_hz}, "filters")


def generate_sensor_breakout(pipeline: SyntheticPipeline, seed: int = 42, sensor_id: str = "SENS-BME280") -> tuple[ProjectIR, Any]:
    u1 = component_record_to_ir("U1", pipeline.get_verified_component(sensor_id))
    c1 = component_record_to_ir("C1", pipeline.get_verified_component("CAP-100N-0603"), "100nF")
    r1 = component_record_to_ir("R1", pipeline.get_verified_component("RES-4K7-0603"), "4.7k")
    r2 = component_record_to_ir("R2", pipeline.get_verified_component("RES-4K7-0603"), "4.7k")
    j1 = component_record_to_ir("J1", pipeline.get_verified_component("HDR-1X04-254"), "I2C_HDR")
    nets = _make_nets(["VCC_3V3", "GND", "I2C_SCL", "I2C_SDA"])
    conns = [
        ConnectionIR(connection_id="c1", net_id="net_1", net_name="VCC_3V3", from_ref="U1", from_pin="1", to_ref="C1", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c2", net_id="net_1", net_name="VCC_3V3", from_ref="U1", from_pin="1", to_ref="R1", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c3", net_id="net_1", net_name="VCC_3V3", from_ref="U1", from_pin="1", to_ref="R2", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c4", net_id="net_1", net_name="VCC_3V3", from_ref="U1", from_pin="1", to_ref="J1", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c5", net_id="net_2", net_name="GND", from_ref="U1", from_pin="2", to_ref="C1", to_pin="2", electrical_relation="power"),
        ConnectionIR(connection_id="c6", net_id="net_2", net_name="GND", from_ref="U1", from_pin="2", to_ref="J1", to_pin="2", electrical_relation="power"),
        ConnectionIR(connection_id="c7", net_id="net_3", net_name="I2C_SCL", from_ref="U1", from_pin="3", to_ref="R1", to_pin="2", electrical_relation="signal"),
        ConnectionIR(connection_id="c8", net_id="net_3", net_name="I2C_SCL", from_ref="U1", from_pin="3", to_ref="J1", to_pin="3", electrical_relation="signal"),
        ConnectionIR(connection_id="c9", net_id="net_4", net_name="I2C_SDA", from_ref="U1", from_pin="4", to_ref="R2", to_pin="2", electrical_relation="signal"),
        ConnectionIR(connection_id="c10", net_id="net_4", net_name="I2C_SDA", from_ref="U1", from_pin="4", to_ref="J1", to_pin="4", electrical_relation="signal"),
    ]
    pid = f"syn_sensor_{sensor_id.lower()}_s{seed}"
    ir = ProjectIR(
        project_id=pid, project_name=f"Synthetic Sensor Breakout {sensor_id}", family_id="family_sensors",
        source_id="local_golden_kicad", source_licence="MIT",
        spec=CircuitSpec(domain="sensor_breakout", supply_voltages=["VCC_3V3"], interfaces=["I2C"], functional_blocks=["sensor_ic", "i2c_pullups", "decoupling"]),
        components=[u1, c1, r1, r2, j1], nets=nets, connections=conns,
    )
    return pipeline.finalize_synthetic(ir, "sensor_breakout", GENERATOR_VERSION, seed, {"sensor_id": sensor_id}, "sensors")


def generate_mcu_module(pipeline: SyntheticPipeline, seed: int = 42, mcu_id: str = "MCU-STM32F103C8") -> tuple[ProjectIR, Any]:
    u1 = component_record_to_ir("U1", pipeline.get_verified_component(mcu_id))
    c1 = component_record_to_ir("C1", pipeline.get_verified_component("CAP-100N-0603"), "100nF")
    r1 = component_record_to_ir("R1", pipeline.get_verified_component("RES-10K-0603"), "10k")
    j1 = component_record_to_ir("J1", pipeline.get_verified_component("HDR-1X04-254"), "COMM_HDR")
    nets = _make_nets(["VDD_3V3", "GND", "NRST", "I2C_SCL", "I2C_SDA", "UART_TX", "UART_RX"])
    conns = [
        ConnectionIR(connection_id="c1", net_id="net_1", net_name="VDD_3V3", from_ref="U1", from_pin="1", to_ref="C1", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c2", net_id="net_1", net_name="VDD_3V3", from_ref="U1", from_pin="1", to_ref="R1", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c3", net_id="net_2", net_name="GND", from_ref="U1", from_pin="2", to_ref="C1", to_pin="2", electrical_relation="power"),
        ConnectionIR(connection_id="c4", net_id="net_3", net_name="NRST", from_ref="U1", from_pin="3", to_ref="R1", to_pin="2", electrical_relation="signal"),
        ConnectionIR(connection_id="c5", net_id="net_4", net_name="I2C_SCL", from_ref="U1", from_pin="4", to_ref="J1", to_pin="1", electrical_relation="signal"),
        ConnectionIR(connection_id="c6", net_id="net_5", net_name="I2C_SDA", from_ref="U1", from_pin="5", to_ref="J1", to_pin="2", electrical_relation="signal"),
        ConnectionIR(connection_id="c7", net_id="net_6", net_name="UART_TX", from_ref="U1", from_pin="6", to_ref="J1", to_pin="3", electrical_relation="signal"),
        ConnectionIR(connection_id="c8", net_id="net_7", net_name="UART_RX", from_ref="U1", from_pin="7", to_ref="J1", to_pin="4", electrical_relation="signal"),
    ]
    pid = f"syn_mcu_{mcu_id.lower()}_s{seed}"
    ir = ProjectIR(
        project_id=pid, project_name=f"Synthetic MCU Module {mcu_id}", family_id="family_mcus",
        source_id="local_golden_kicad", source_licence="MIT",
        spec=CircuitSpec(domain="microcontroller_module", supply_voltages=["VDD_3V3"], interfaces=["I2C", "UART"], functional_blocks=["mcu", "reset_pullup", "decoupling"]),
        components=[u1, c1, r1, j1], nets=nets, connections=conns,
    )
    return pipeline.finalize_synthetic(ir, "microcontroller_module", GENERATOR_VERSION, seed, {"mcu_id": mcu_id}, "microcontrollers")


def generate_power_supply_block(pipeline: SyntheticPipeline, seed: int = 42) -> tuple[ProjectIR, Any]:
    j1 = component_record_to_ir("J1", pipeline.get_verified_component("CONN-USBC-16P"), "USB_C")
    r1 = component_record_to_ir("R1", pipeline.get_verified_component("RES-5K1-0603"), "5.1k")
    r2 = component_record_to_ir("R2", pipeline.get_verified_component("RES-1K-0603"), "1k")
    d1 = component_record_to_ir("D1", pipeline.get_verified_component("LED-GREEN-0603"), "PWR_LED")
    u1 = component_record_to_ir("U1", pipeline.get_verified_component("LDO-AMS1117-3V3"))
    nets = _make_nets(["VBUS_5V", "GND", "CC1", "USB_DP", "USB_DM", "VCC_3V3", "LED_A"])
    conns = [
        ConnectionIR(connection_id="c1", net_id="net_1", net_name="VBUS_5V", from_ref="J1", from_pin="A4", to_ref="U1", to_pin="3", electrical_relation="power"),
        ConnectionIR(connection_id="c2", net_id="net_2", net_name="GND", from_ref="J1", from_pin="A1", to_ref="U1", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c3", net_id="net_2", net_name="GND", from_ref="J1", from_pin="S1", to_ref="R1", to_pin="2", electrical_relation="power"),
        ConnectionIR(connection_id="c4", net_id="net_2", net_name="GND", from_ref="D1", from_pin="1", to_ref="U1", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c5", net_id="net_3", net_name="CC1", from_ref="J1", from_pin="A5", to_ref="R1", to_pin="1", electrical_relation="signal"),
        ConnectionIR(connection_id="c6", net_id="net_4", net_name="USB_DP", from_ref="J1", from_pin="A6", to_ref="J1", to_pin="A6", electrical_relation="signal"),
        ConnectionIR(connection_id="c7", net_id="net_5", net_name="USB_DM", from_ref="J1", from_pin="A7", to_ref="J1", to_pin="A7", electrical_relation="signal"),
        ConnectionIR(connection_id="c8", net_id="net_6", net_name="VCC_3V3", from_ref="U1", from_pin="2", to_ref="R2", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c9", net_id="net_7", net_name="LED_A", from_ref="R2", from_pin="2", to_ref="D1", to_pin="2", electrical_relation="signal"),
    ]
    pid = f"syn_pwr_usbc_ldo_s{seed}"
    ir = ProjectIR(
        project_id=pid, project_name="Synthetic USB-C 5V-to-3.3V Power Block", family_id="family_power",
        source_id="local_golden_kicad", source_licence="MIT",
        spec=CircuitSpec(domain="power_supply_block", supply_voltages=["VBUS_5V", "VCC_3V3"], interfaces=["USB2.0"], functional_blocks=["usb_c_input", "ldo_3v3", "pwr_led"]),
        components=[j1, r1, r2, d1, u1], nets=nets, connections=conns,
    )
    return pipeline.finalize_synthetic(ir, "power_supply_block", GENERATOR_VERSION, seed, {}, "regulators")


def generate_comm_interface(pipeline: SyntheticPipeline, seed: int = 42) -> tuple[ProjectIR, Any]:
    d1 = component_record_to_ir("D1", pipeline.get_verified_component("ESD-USBLC6-2SC6"))
    r1 = component_record_to_ir("R1", pipeline.get_verified_component("RES-22R-0603"), "22")
    r2 = component_record_to_ir("R2", pipeline.get_verified_component("RES-22R-0603"), "22")
    j1 = component_record_to_ir("J1", pipeline.get_verified_component("HDR-1X04-254"), "BUS_HDR")
    nets = _make_nets(["GND", "BUS_DP", "BUS_DM", "MCU_DP", "MCU_DM"])
    conns = [
        ConnectionIR(connection_id="c1", net_id="net_1", net_name="GND", from_ref="D1", from_pin="2", to_ref="J1", to_pin="1", electrical_relation="power"),
        ConnectionIR(connection_id="c2", net_id="net_2", net_name="BUS_DP", from_ref="D1", from_pin="1", to_ref="R1", to_pin="1", electrical_relation="signal"),
        ConnectionIR(connection_id="c3", net_id="net_2", net_name="BUS_DP", from_ref="D1", from_pin="1", to_ref="J1", to_pin="2", electrical_relation="signal"),
        ConnectionIR(connection_id="c4", net_id="net_3", net_name="BUS_DM", from_ref="D1", from_pin="3", to_ref="R2", to_pin="1", electrical_relation="signal"),
        ConnectionIR(connection_id="c5", net_id="net_3", net_name="BUS_DM", from_ref="D1", from_pin="3", to_ref="J1", to_pin="3", electrical_relation="signal"),
        ConnectionIR(connection_id="c6", net_id="net_4", net_name="MCU_DP", from_ref="R1", from_pin="2", to_ref="J1", to_pin="4", electrical_relation="signal"),
        ConnectionIR(connection_id="c7", net_id="net_5", net_name="MCU_DM", from_ref="R2", from_pin="2", to_ref="R2", to_pin="2", electrical_relation="signal"),
    ]
    pid = f"syn_iface_esd_bus_s{seed}"
    ir = ProjectIR(
        project_id=pid, project_name="Synthetic ESD-Protected Differential Interface", family_id="family_interfaces",
        source_id="local_golden_kicad", source_licence="MIT",
        spec=CircuitSpec(domain="communication_interface", interfaces=["USB/DiffBus"], functional_blocks=["esd_protection", "series_termination"]),
        components=[d1, r1, r2, j1], nets=nets, connections=conns,
    )
    return pipeline.finalize_synthetic(ir, "communication_interface", GENERATOR_VERSION, seed, {}, "interfaces")
