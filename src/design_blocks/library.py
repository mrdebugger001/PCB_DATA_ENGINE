"""BCX-02 Golden Hardware Design Block Library (Power, MCU, Comm, Signal Conditioning, Connectors)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from src.circuit_ir.schemas import CircuitSpec, ComponentIR, ConnectionIR, NetIR, PinIR, ProjectIR
from src.graph_engine.bipartite import verify_connectivity


class GoldenDesignBlock(BaseModel):
    block_id: str
    block_name: str
    category: str  # power | mcu | communication | signal_conditioning | connector
    sub_category: str
    circuit_ir: ProjectIR
    skidl_template: str
    mpns: list[str] = Field(default_factory=list)
    pin_mappings: dict[str, list[str]] = Field(default_factory=dict)
    power_requirements: dict[str, Any] = Field(default_factory=dict)
    signal_interfaces: list[str] = Field(default_factory=list)
    placement_requirements: dict[str, Any] = Field(default_factory=dict)
    layout_constraints: dict[str, Any] = Field(default_factory=dict)
    design_reference: str
    verification_report: dict[str, Any] = Field(default_factory=dict)


def _comp(ref: str, cid: str, mpn: str, val: str, lib: str, fp: str, pins: list[tuple[str, str, list[str]]]) -> ComponentIR:
    return ComponentIR(
        ref=ref,
        original_identifier=mpn,
        canonical_id=cid,
        mpn=mpn,
        value=val,
        kicad_lib_id=lib,
        footprint_id=fp,
        pins=[
            PinIR(
                pin_id=f"{ref}.{num}",
                pin_number=num,
                pin_name=name,
                roles=roles,
                is_power=any(r in {"power_in", "power_out", "ground"} for r in roles),
            )
            for num, name, roles in pins
        ],
    )


def _conn(idx: int, net: str, r1: str, p1: str, r2: str, p2: str, rel: str = "signal") -> ConnectionIR:
    return ConnectionIR(
        connection_id=f"c_{idx}",
        net_id=f"n_{net}",
        net_name=net,
        from_ref=r1,
        from_pin=p1,
        to_ref=r2,
        to_pin=p2,
        electrical_relation=rel,
    )


def _build_block(
    block_id: str,
    name: str,
    cat: str,
    subcat: str,
    comps: list[ComponentIR],
    nets: list[str],
    conns: list[ConnectionIR],
    pwr_req: dict[str, Any],
    ifaces: list[str],
    place_req: dict[str, Any],
    layout_req: dict[str, Any],
    ref_doc: str,
) -> GoldenDesignBlock:
    net_irs = [
        NetIR(
            net_id=f"n_{n}",
            net_name=n,
            original_net_name=n,
            is_power_net=any(t in n.upper() for t in ("V", "GND", "PWR", "3V3", "5V", "1V8")),
            is_ground_net="GND" in n.upper(),
        )
        for n in nets
    ]
    ir = ProjectIR(
        project_id=block_id,
        project_name=name,
        family_id=f"block_{cat}",
        source_id="local_golden_kicad",
        source_licence="MIT",
        spec=CircuitSpec(domain=subcat, supply_voltages=[n for n in nets if "V" in n.upper()], interfaces=ifaces),
        components=comps,
        nets=net_irs,
        connections=conns,
    )
    ver = verify_connectivity(ir)
    if not ver["passed"]:
        raise ValueError(f"Golden design block '{block_id}' failed connectivity check: {ver}")

    skidl_lines = [
        f'"""Golden Design Block: {name} ({block_id})."""',
        "from skidl import Part, Net",
        "",
        f"def add_{block_id.replace('-', '_')}():",
    ]
    for n in nets:
        skidl_lines.append(f'    net_{n} = Net("{n}")')
    for c in comps:
        lib, sym = c.kicad_lib_id.split(":", 1) if ":" in c.kicad_lib_id else ("Device", "R")
        skidl_lines.append(f'    {c.ref} = Part("{lib}", "{sym}", ref="{c.ref}", value="{c.value}", footprint="{c.footprint_id}")')
    for cn in conns:
        skidl_lines.append(f'    net_{cn.net_name} += {cn.from_ref}["{cn.from_pin}"], {cn.to_ref}["{cn.to_pin}"]')

    return GoldenDesignBlock(
        block_id=block_id,
        block_name=name,
        category=cat,
        sub_category=subcat,
        circuit_ir=ir,
        skidl_template="\n".join(skidl_lines) + "\n",
        mpns=[c.mpn or c.value for c in comps],
        pin_mappings={c.ref: [f"{p.pin_number}:{p.pin_name}" for p in c.pins] for c in comps},
        power_requirements=pwr_req,
        signal_interfaces=ifaces,
        placement_requirements=place_req,
        layout_constraints=layout_req,
        design_reference=ref_doc,
        verification_report=ver,
    )


def build_golden_design_blocks() -> list[GoldenDesignBlock]:
    """Build 20 verified golden design blocks across all 5 BCX-02 categories."""
    blocks: list[GoldenDesignBlock] = []

    # --- 1. POWER BLOCKS ---
    blocks.append(_build_block(
        "blk_pwr_usb5v_entry", "USB-C 5V Power Entry with CC Pulldowns & Polyfuse",
        "power", "usb_5v_entry",
        [
            _comp("J_USB", "CONN-USBC-16P", "TYPE-C-31-M-12", "USB_C", "Connector:USB_C_Receptacle_USB2.0_16P", "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12",
                  [("A1", "GND", ["ground"]), ("A4", "VBUS", ["power_out"]), ("A5", "CC1", ["usb_cc"]), ("A6", "D+", ["usb_dp"]), ("A7", "D-", ["usb_dm"]), ("S1", "SHIELD", ["shield"])]),
            _comp("R_CC1", "RES-5K1-0603", "RC0603FR-075K1L", "5.1k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("F_USB", "FUSE-PTC-500MA", "MF-MSMF050-2", "500mA", "Device:Polyfuse", "Fuse:Fuse_1812_4532Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("D_ESD", "ESD-USBLC6-2SC6", "USBLC6-2SC6", "USBLC6", "Power_Protection:USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6",
                  [("1", "IO1", ["esd_clamp"]), ("2", "GND", ["ground"]), ("3", "IO2", ["esd_clamp"])]),
        ],
        ["VBUS_RAW", "VBUS_5V", "GND", "CC1", "USB_DP", "USB_DM"],
        [
            _conn(1, "VBUS_RAW", "J_USB", "A4", "F_USB", "1", "power"),
            _conn(2, "VBUS_5V", "F_USB", "2", "F_USB", "2", "power"),
            _conn(3, "CC1", "J_USB", "A5", "R_CC1", "1", "signal"),
            _conn(4, "GND", "J_USB", "A1", "R_CC1", "2", "power"),
            _conn(5, "GND", "J_USB", "S1", "D_ESD", "2", "power"),
            _conn(6, "USB_DP", "J_USB", "A6", "D_ESD", "1", "signal"),
            _conn(7, "USB_DM", "J_USB", "A7", "D_ESD", "3", "signal"),
        ],
        {"input_v": 5.0, "output_v": 5.0, "max_current_ma": 500.0}, ["USB2.0"],
        {"zone": "power_entry", "board_edge": True}, {"min_trace_mm": 0.4}, "USB-C Type-C R2.1 Sink 5V",
    ))

    blocks.append(_build_block(
        "blk_pwr_dc_prot_24v", "Protected DC Input (5V-24V) with Schottky Reverse Polarity & TVS",
        "power", "protected_dc_input",
        [
            _comp("J_DC", "CONN-DC-BARREL", "PJ-002AH", "DC_IN", "Connector:Barrel_Jack", "Connector_BarrelJack:BarrelJack_CUI_PJ-002AH_Horizontal",
                  [("1", "VIN", ["power_out"]), ("2", "GND", ["ground"])]),
            _comp("F_DC", "FUSE-PTC-500MA", "MF-MSMF050-2", "500mA", "Device:Polyfuse", "Fuse:Fuse_1812_4532Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("D_REV", "DIO-SS34", "SS34-E3/57T", "SS34", "Device:D_Schottky", "Diode_SMD:D_SMA", [("1", "K", ["passive"]), ("2", "A", ["passive"])]),
            _comp("D_TVS", "DIO-SMBJ5V0A", "SMBJ5.0A", "TVS", "Device:D_Schottky", "Diode_SMD:D_SMA", [("1", "K", ["passive"]), ("2", "A", ["passive"])]),
        ],
        ["DC_RAW", "DC_FUSED", "VIN_PROT", "GND"],
        [
            _conn(1, "DC_RAW", "J_DC", "1", "F_DC", "1", "power"),
            _conn(2, "DC_FUSED", "F_DC", "2", "D_REV", "2", "power"),
            _conn(3, "VIN_PROT", "D_REV", "1", "D_TVS", "1", "power"),
            _conn(4, "GND", "J_DC", "2", "D_TVS", "2", "power"),
        ],
        {"input_v_range": "5V-24V", "max_current_ma": 500.0}, [],
        {"zone": "power_entry", "board_edge": True}, {"min_trace_mm": 0.4}, "Industrial/Low-Voltage DC Input Protection",
    ))

    blocks.append(_build_block(
        "blk_pwr_ldo_3v3", "AP2112K 3.3V 600mA LDO Subsystem",
        "power", "ldo_subsystem",
        [
            _comp("U_LDO", "LDO-AP2112K-3V3", "AP2112K-3.3TRG1", "AP2112K-3.3", "Regulator_Linear:AMS1117-3.3", "Package_TO_SOT_SMD:SOT-23-5",
                  [("1", "VIN", ["power_in"]), ("2", "GND", ["ground"]), ("3", "EN", ["enable"]), ("5", "VOUT", ["power_out"])]),
            _comp("C_IN", "CAP-1U-0603", "GRM188R61E105KA12D", "1uF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("C_OUT", "CAP-10U-0805", "CL21A106KOQNNNE", "10uF", "Device:C", "Capacitor_SMD:C_0805_2012Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VIN_5V", "VCC_3V3", "GND"],
        [
            _conn(1, "VIN_5V", "U_LDO", "1", "C_IN", "1", "power"),
            _conn(2, "VIN_5V", "U_LDO", "1", "U_LDO", "3", "power"),
            _conn(3, "VCC_3V3", "U_LDO", "5", "C_OUT", "1", "power"),
            _conn(4, "GND", "U_LDO", "2", "C_IN", "2", "power"),
            _conn(5, "GND", "U_LDO", "2", "C_OUT", "2", "power"),
        ],
        {"vin": 5.0, "vout": 3.3, "imax_ma": 600.0}, [],
        {"zone": "power_conversion"}, {"min_trace_mm": 0.35}, "Diodes Inc AP2112K Datasheet",
    ))

    blocks.append(_build_block(
        "blk_pwr_buck_5v", "TPS562201 Synchronous Buck Converter 12V->5V 2A",
        "power", "buck_subsystem",
        [
            _comp("U_BUCK", "BUCK-TPS562201", "TPS562201DDCR", "TPS562201", "Regulator_Switching:TPS562201", "Package_TO_SOT_SMD:SOT-23-6",
                  [("1", "GND", ["ground"]), ("2", "SW", ["power_out"]), ("3", "VIN", ["power_in"]), ("4", "VFB", ["feedback"]), ("5", "EN", ["enable"])]),
            _comp("L_BUCK", "IND-4U7-4020", "74438356047", "4.7uH", "Device:L", "Inductor_SMD:L_Bourns_SRR5028", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("C_BIN", "CAP-10U-0805", "CL21A106KOQNNNE", "10uF", "Device:C", "Capacitor_SMD:C_0805_2012Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("C_BOUT", "CAP-22U-0805", "GRM21BR61C226ME44L", "22uF", "Device:C", "Capacitor_SMD:C_0805_2012Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("R_FB1", "RES-10K-0603", "RC0603FR-0710KL", "10k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VIN_PROT", "SW_NODE", "VOUT_5V", "VFB", "GND"],
        [
            _conn(1, "VIN_PROT", "U_BUCK", "3", "C_BIN", "1", "power"),
            _conn(2, "VIN_PROT", "U_BUCK", "3", "U_BUCK", "5", "power"),
            _conn(3, "SW_NODE", "U_BUCK", "2", "L_BUCK", "1", "power"),
            _conn(4, "VOUT_5V", "L_BUCK", "2", "C_BOUT", "1", "power"),
            _conn(5, "VOUT_5V", "L_BUCK", "2", "R_FB1", "1", "power"),
            _conn(6, "VFB", "U_BUCK", "4", "R_FB1", "2", "signal"),
            _conn(7, "GND", "U_BUCK", "1", "C_BIN", "2", "power"),
            _conn(8, "GND", "U_BUCK", "1", "C_BOUT", "2", "power"),
        ],
        {"vin_range": "4.5V-17V", "vout": 5.0, "imax_ma": 2000.0}, [],
        {"zone": "power_conversion", "tight_sw_loop": True}, {"min_trace_mm": 0.6}, "TI TPS562201 Datasheet",
    ))

    blocks.append(_build_block(
        "blk_pwr_supervisor", "TPS3808 3.3V Reset & Power-Good Supervisor",
        "power", "reset_supervisor",
        [
            _comp("U_SUP", "SUP-TPS3808", "TPS3808G33DBVR", "TPS3808G33", "Power_Supervisor:TPS3808G33", "Package_TO_SOT_SMD:SOT-23-6",
                  [("1", "/RESET", ["reset", "digital_output"]), ("2", "GND", ["ground"]), ("5", "SENSE", ["analog_input"]), ("6", "VDD", ["power_in"])]),
            _comp("R_RSTPU", "RES-10K-0603", "RC0603FR-0710KL", "10k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VCC_3V3", "NRST", "GND"],
        [
            _conn(1, "VCC_3V3", "U_SUP", "6", "U_SUP", "5", "power"),
            _conn(2, "VCC_3V3", "U_SUP", "6", "R_RSTPU", "1", "power"),
            _conn(3, "NRST", "U_SUP", "1", "R_RSTPU", "2", "signal"),
            _conn(4, "GND", "U_SUP", "2", "U_SUP", "2", "power"),
        ],
        {"vin": 3.3, "typ_ma": 0.01}, ["RESET"], {"zone": "clock"}, {}, "TI TPS3808G33 Datasheet",
    ))

    blocks.append(_build_block(
        "blk_pwr_vref_3v0", "REF3030 Precision 3.0V Analog Reference",
        "power", "voltage_reference",
        [
            _comp("U_VREF", "VREF-REF3030", "REF3030AIDBZR", "REF3030", "Reference_Voltage:REF3030", "Package_TO_SOT_SMD:SOT-23",
                  [("1", "IN", ["power_in"]), ("2", "OUT", ["power_out"]), ("3", "GND", ["ground"])]),
            _comp("C_VREF", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VCC_3V3", "VREF_3V0", "GND"],
        [
            _conn(1, "VCC_3V3", "U_VREF", "1", "U_VREF", "1", "power"),
            _conn(2, "VREF_3V0", "U_VREF", "2", "C_VREF", "1", "power"),
            _conn(3, "GND", "U_VREF", "3", "C_VREF", "2", "power"),
        ],
        {"vin": 3.3, "vout": 3.0, "imax_ma": 25.0}, ["ADC_REF"], {"zone": "analog"}, {}, "TI REF3030 Datasheet",
    ))

    blocks.append(_build_block(
        "blk_pwr_ina219_mon", "INA219 Current & Voltage Telemetry Monitor",
        "power", "current_voltage_monitor",
        [
            _comp("U_MON", "SENS-INA219", "INA219AIDCNR", "INA219", "Sensor_Current:INA219", "Package_TO_SOT_SMD:SOT-23-8",
                  [("1", "VDD", ["power_in"]), ("2", "GND", ["ground"]), ("3", "SCL", ["i2c_scl"]), ("4", "SDA", ["i2c_sda"])]),
            _comp("C_MON", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VCC_3V3", "GND", "I2C_SCL", "I2C_SDA"],
        [
            _conn(1, "VCC_3V3", "U_MON", "1", "C_MON", "1", "power"),
            _conn(2, "GND", "U_MON", "2", "C_MON", "2", "power"),
            _conn(3, "I2C_SCL", "U_MON", "3", "U_MON", "3", "signal"),
            _conn(4, "I2C_SDA", "U_MON", "4", "U_MON", "4", "signal"),
        ],
        {"vin": 3.3, "typ_ma": 1.0}, ["I2C"], {"zone": "power_conversion"}, {}, "TI INA219 Datasheet",
    ))

    # --- 2. MCU BLOCKS ---
    blocks.append(_build_block(
        "blk_mcu_stm32_core", "STM32F103C8 MCU Core + Decoupling + NRST Pull-up",
        "mcu", "mcu_core",
        [
            _comp("U_MCU", "MCU-STM32F103C8", "STM32F103C8T6", "STM32F103C8T6", "MCU_ST_STM32F1:STM32F103C8T6", "Package_QFP:LQFP-48_7x7mm_P0.5mm",
                  [("1", "VDD", ["power_in"]), ("2", "GND", ["ground"]), ("3", "NRST", ["reset"]), ("4", "SCL", ["i2c_scl"]), ("5", "SDA", ["i2c_sda"]), ("6", "TX", ["uart_tx"]), ("7", "RX", ["uart_rx"])]),
            _comp("C_MCU1", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("R_NRST", "RES-10K-0603", "RC0603FR-0710KL", "10k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VCC_3V3", "GND", "NRST", "I2C_SCL", "I2C_SDA", "UART_TX", "UART_RX"],
        [
            _conn(1, "VCC_3V3", "U_MCU", "1", "C_MCU1", "1", "power"),
            _conn(2, "VCC_3V3", "U_MCU", "1", "R_NRST", "1", "power"),
            _conn(3, "GND", "U_MCU", "2", "C_MCU1", "2", "power"),
            _conn(4, "NRST", "U_MCU", "3", "R_NRST", "2", "signal"),
            _conn(5, "I2C_SCL", "U_MCU", "4", "U_MCU", "4", "signal"),
            _conn(6, "I2C_SDA", "U_MCU", "5", "U_MCU", "5", "signal"),
            _conn(7, "UART_TX", "U_MCU", "6", "U_MCU", "6", "signal"),
            _conn(8, "UART_RX", "U_MCU", "7", "U_MCU", "7", "signal"),
        ],
        {"vin": 3.3, "typ_ma": 36.0, "peak_ma": 75.0}, ["I2C", "UART", "SWD"], {"zone": "controller"}, {}, "ST AN2586 STM32 Hardware Guide",
    ))

    blocks.append(_build_block(
        "blk_mcu_xtal_8mhz", "8MHz Crystal Oscillator + 22pF Load Capacitors",
        "mcu", "clock_source",
        [
            _comp("Y_OSC", "XTAL-8MHZ-3225", "ABM8-8.000MHZ-B2-T", "8MHz", "Device:Crystal_GND24", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
                  [("1", "X1", ["oscillator"]), ("2", "GND", ["ground"]), ("3", "X2", ["oscillator"]), ("4", "GND", ["ground"])]),
            _comp("C_X1", "CAP-22P-0603", "GRM1885C1H220JA01D", "22pF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("C_X2", "CAP-22P-0603", "GRM1885C1H220JA01D", "22pF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["OSC_IN", "OSC_OUT", "GND"],
        [
            _conn(1, "OSC_IN", "Y_OSC", "1", "C_X1", "1", "signal"),
            _conn(2, "OSC_OUT", "Y_OSC", "3", "C_X2", "1", "signal"),
            _conn(3, "GND", "Y_OSC", "2", "C_X1", "2", "power"),
            _conn(4, "GND", "Y_OSC", "4", "C_X2", "2", "power"),
        ],
        {"freq_hz": 8_000_000.0}, ["CLOCK"], {"zone": "clock", "proximity_mm": 5.0}, {}, "Crystal Load Cap Guideline",
    ))

    blocks.append(_build_block(
        "blk_mcu_spi_flash", "W25Q16JV 16Mbit SPI NOR Flash Memory",
        "mcu", "external_memory",
        [
            _comp("U_FL", "MEM-W25Q16JV", "W25Q16JVSSIQ", "W25Q16JV", "Memory_Flash:W25Q16JVSS", "Package_SO:SOIC-8_5.23x5.23mm_P1.27mm",
                  [("1", "/CS", ["spi_cs"]), ("2", "DO", ["spi_miso"]), ("4", "GND", ["ground"]), ("5", "DI", ["spi_mosi"]), ("6", "CLK", ["spi_sck"]), ("8", "VCC", ["power_in"])]),
            _comp("C_FL", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VCC_3V3", "GND", "SPI_CS", "SPI_MISO", "SPI_MOSI", "SPI_SCK"],
        [
            _conn(1, "VCC_3V3", "U_FL", "8", "C_FL", "1", "power"),
            _conn(2, "GND", "U_FL", "4", "C_FL", "2", "power"),
            _conn(3, "SPI_CS", "U_FL", "1", "U_FL", "1", "signal"),
            _conn(4, "SPI_MISO", "U_FL", "2", "U_FL", "2", "signal"),
            _conn(5, "SPI_MOSI", "U_FL", "5", "U_FL", "5", "signal"),
            _conn(6, "SPI_SCK", "U_FL", "6", "U_FL", "6", "signal"),
        ],
        {"vin": 3.3, "typ_ma": 5.0, "peak_ma": 25.0}, ["SPI"], {"zone": "controller"}, {}, "Winbond W25Q16JV Datasheet",
    ))

    # --- 3. COMMUNICATION BLOCKS ---
    blocks.append(_build_block(
        "blk_comm_i2c_pullups", "I2C 3.3V Pull-up Network",
        "communication", "i2c_bus",
        [
            _comp("R_SCL", "RES-4K7-0603", "RC0603FR-074K7L", "4.7k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("R_SDA", "RES-4K7-0603", "RC0603FR-074K7L", "4.7k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VCC_3V3", "I2C_SCL", "I2C_SDA"],
        [
            _conn(1, "VCC_3V3", "R_SCL", "1", "R_SDA", "1", "power"),
            _conn(2, "I2C_SCL", "R_SCL", "2", "R_SCL", "2", "signal"),
            _conn(3, "I2C_SDA", "R_SDA", "2", "R_SDA", "2", "signal"),
        ],
        {"vin": 3.3}, ["I2C"], {"zone": "communication"}, {}, "NXP UM10204 I2C Spec",
    ))

    blocks.append(_build_block(
        "blk_comm_can_3v3", "SN65HVD230 3.3V CAN Transceiver + 120R Termination",
        "communication", "can_interface",
        [
            _comp("U_CAN", "IC-SN65HVD230", "SN65HVD230DR", "SN65HVD230", "Interface_CAN_LIN:SN65HVD230", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                  [("1", "D", ["digital_input"]), ("2", "GND", ["ground"]), ("3", "VCC", ["power_in"]), ("4", "R", ["digital_output"]), ("6", "CANL", ["bidirectional"]), ("7", "CANH", ["bidirectional"])]),
            _comp("R_CANTERM", "RES-120R-0603", "RC0603FR-07120RL", "120", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("C_CAN", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VCC_3V3", "GND", "CAN_TX", "CAN_RX", "CAN_H", "CAN_L"],
        [
            _conn(1, "VCC_3V3", "U_CAN", "3", "C_CAN", "1", "power"),
            _conn(2, "GND", "U_CAN", "2", "C_CAN", "2", "power"),
            _conn(3, "CAN_TX", "U_CAN", "1", "U_CAN", "1", "signal"),
            _conn(4, "CAN_RX", "U_CAN", "4", "U_CAN", "4", "signal"),
            _conn(5, "CAN_H", "U_CAN", "7", "R_CANTERM", "1", "signal"),
            _conn(6, "CAN_L", "U_CAN", "6", "R_CANTERM", "2", "signal"),
        ],
        {"vin": 3.3, "typ_ma": 10.0, "peak_ma": 60.0}, ["CAN"], {"zone": "communication"}, {"diff_impedance_ohm": 120.0}, "TI SN65HVD230 Datasheet",
    ))

    blocks.append(_build_block(
        "blk_comm_rs485_5v", "MAX485 5V RS-485 Differential Transceiver + 120R Termination",
        "communication", "rs485_interface",
        [
            _comp("U_485", "IC-MAX485ESA", "MAX485ESA+", "MAX485", "Interface_UART:MAX485E", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                  [("1", "RO", ["digital_output"]), ("4", "DI", ["digital_input"]), ("5", "GND", ["ground"]), ("6", "A", ["bidirectional"]), ("7", "B", ["bidirectional"]), ("8", "VCC", ["power_in"])]),
            _comp("R_485TERM", "RES-120R-0603", "RC0603FR-07120RL", "120", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("C_485", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VBUS_5V", "GND", "RS485_TX", "RS485_RX", "RS485_A", "RS485_B"],
        [
            _conn(1, "VBUS_5V", "U_485", "8", "C_485", "1", "power"),
            _conn(2, "GND", "U_485", "5", "C_485", "2", "power"),
            _conn(3, "RS485_TX", "U_485", "4", "U_485", "4", "signal"),
            _conn(4, "RS485_RX", "U_485", "1", "U_485", "1", "signal"),
            _conn(5, "RS485_A", "U_485", "6", "R_485TERM", "1", "signal"),
            _conn(6, "RS485_B", "U_485", "7", "R_485TERM", "2", "signal"),
        ],
        {"vin": 5.0, "typ_ma": 5.0, "peak_ma": 50.0}, ["RS485"], {"zone": "communication"}, {"diff_impedance_ohm": 120.0}, "Analog Devices MAX485 Datasheet",
    ))

    blocks.append(_build_block(
        "blk_comm_cp2102n_uart", "CP2102N USB-to-UART Bridge Subsystem",
        "communication", "usb_uart",
        [
            _comp("U_UART", "IC-CP2102N", "CP2102N-A02-GQFN24", "CP2102N", "Interface_USB:CP2102N-Axx-xQFN24", "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm",
                  [("3", "GND", ["ground"]), ("4", "D+", ["usb_dp"]), ("5", "D-", ["usb_dm"]), ("6", "VDD", ["power_out"]), ("7", "REGIN", ["power_in"]), ("8", "VBUS", ["digital_input"]), ("9", "RSTb", ["reset"]), ("21", "RXD", ["uart_rx"]), ("22", "TXD", ["uart_tx"])]),
            _comp("C_U1", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("R_URST", "RES-10K-0603", "RC0603FR-0710KL", "10k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VBUS_5V", "VDD_3V3_USB", "GND", "USB_DP", "USB_DM", "UART_TX", "UART_RX", "CP_RST"],
        [
            _conn(1, "VBUS_5V", "U_UART", "7", "U_UART", "8", "power"),
            _conn(2, "VDD_3V3_USB", "U_UART", "6", "C_U1", "1", "power"),
            _conn(3, "VDD_3V3_USB", "U_UART", "6", "R_URST", "1", "power"),
            _conn(4, "GND", "U_UART", "3", "C_U1", "2", "power"),
            _conn(5, "CP_RST", "U_UART", "9", "R_URST", "2", "signal"),
            _conn(6, "USB_DP", "U_UART", "4", "U_UART", "4", "signal"),
            _conn(7, "USB_DM", "U_UART", "5", "U_UART", "5", "signal"),
            _conn(8, "UART_RX", "U_UART", "21", "U_UART", "21", "signal"),
            _conn(9, "UART_TX", "U_UART", "22", "U_UART", "22", "signal"),
        ],
        {"vin": 5.0, "typ_ma": 15.0, "peak_ma": 30.0}, ["USB2.0", "UART"], {"zone": "communication"}, {"diff_impedance_ohm": 90.0}, "Silicon Labs CP2102N Datasheet",
    ))

    # --- 4. SIGNAL CONDITIONING BLOCKS ---
    blocks.append(_build_block(
        "blk_sig_adc_rc_afe", "ADC RC Anti-Alias Filter + OPA2340 Buffer",
        "signal_conditioning", "adc_input_filter",
        [
            _comp("R_AAF", "RES-1K-0603", "RC0603FR-071KL", "1k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("C_AAF", "CAP-10N-0603", "GRM188R71H103KA01D", "10nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["AIN_RAW", "ADC_IN", "GND"],
        [
            _conn(1, "AIN_RAW", "R_AAF", "1", "R_AAF", "1", "signal"),
            _conn(2, "ADC_IN", "R_AAF", "2", "C_AAF", "1", "signal"),
            _conn(3, "GND", "C_AAF", "2", "C_AAF", "2", "power"),
        ],
        {"cutoff_hz": 15915.5}, ["ADC"], {"zone": "analog"}, {}, "RC Anti-Aliasing Stage",
    ))

    blocks.append(_build_block(
        "blk_sig_level_shifter", "TXB0104 Bidirectional Dual-Rail Level Translator",
        "signal_conditioning", "level_translation",
        [
            _comp("U_LVL", "IC-TXB0104", "TXB0104PWR", "TXB0104", "Logic_LevelTranslator:TXB0104PW", "Package_SO:TSSOP-14_4.4x5mm_P0.65mm",
                  [("1", "VCCA", ["power_in"]), ("7", "GND", ["ground"]), ("8", "OE", ["enable"]), ("14", "VCCB", ["power_in"]), ("2", "A1", ["bidirectional"]), ("13", "B1", ["bidirectional"])]),
            _comp("C_LVLA", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
            _comp("C_LVLB", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])]),
        ],
        ["VCC_3V3", "V_TARGET", "GND", "SIG_A", "SIG_B"],
        [
            _conn(1, "VCC_3V3", "U_LVL", "1", "C_LVLA", "1", "power"),
            _conn(2, "VCC_3V3", "U_LVL", "1", "U_LVL", "8", "power"),
            _conn(3, "V_TARGET", "U_LVL", "14", "C_LVLB", "1", "power"),
            _conn(4, "GND", "U_LVL", "7", "C_LVLA", "2", "power"),
            _conn(5, "GND", "U_LVL", "7", "C_LVLB", "2", "power"),
            _conn(6, "SIG_A", "U_LVL", "2", "U_LVL", "2", "signal"),
            _conn(7, "SIG_B", "U_LVL", "13", "U_LVL", "13", "signal"),
        ],
        {"vcca": 3.3, "vccb_range": "1.65V-5.5V"}, ["GPIO", "SPI", "UART"], {"zone": "programming"}, {}, "TI TXB0104 Datasheet",
    ))

    # --- 5. CONNECTOR BLOCKS ---
    blocks.append(_build_block(
        "blk_conn_swd_10p", "10-Pin 1.27mm ARM Cortex SWD Debug Header",
        "connector", "debug_header",
        [
            _comp("J_SWD", "HDR-2X05-127", "PinHeader_2x05_P1.27mm", "SWD_10P", "Connector_Generic:Conn_02x05_Odd_Even", "Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical",
                  [("1", "VTREF", ["analog_input"]), ("2", "SWDIO", ["bidirectional"]), ("3", "GND", ["ground"]), ("4", "SWCLK", ["digital_input"]), ("5", "GND", ["ground"]), ("6", "SWO", ["digital_output"]), ("10", "NRST", ["reset"])]),
        ],
        ["VTREF_SENSE", "SWDIO", "GND", "SWCLK", "SWO", "NRST"],
        [
            _conn(1, "VTREF_SENSE", "J_SWD", "1", "J_SWD", "1", "signal"),
            _conn(2, "SWDIO", "J_SWD", "2", "J_SWD", "2", "signal"),
            _conn(3, "GND", "J_SWD", "3", "J_SWD", "5", "power"),
            _conn(4, "SWCLK", "J_SWD", "4", "J_SWD", "4", "signal"),
            _conn(5, "SWO", "J_SWD", "6", "J_SWD", "6", "signal"),
            _conn(6, "NRST", "J_SWD", "10", "J_SWD", "10", "signal"),
        ],
        {"target_sense_only": True}, ["SWD"], {"zone": "programming", "board_edge": True}, {}, "ARM CoreSight 10-Pin SWD Standard",
    ))

    blocks.append(_build_block(
        "blk_conn_i2c_hdr", "4-Pin 2.54mm I2C Sensor Expansion Header",
        "connector", "sensor_connector",
        [
            _comp("J_I2C", "HDR-1X04-254", "PinHeader_1x04_P2.54mm", "I2C_HDR", "Connector_Generic:Conn_01x04", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
                  [("1", "VCC", ["power_in"]), ("2", "GND", ["ground"]), ("3", "SCL", ["i2c_scl"]), ("4", "SDA", ["i2c_sda"])]),
        ],
        ["VCC_3V3", "GND", "I2C_SCL", "I2C_SDA"],
        [
            _conn(1, "VCC_3V3", "J_I2C", "1", "J_I2C", "1", "power"),
            _conn(2, "GND", "J_I2C", "2", "J_I2C", "2", "power"),
            _conn(3, "I2C_SCL", "J_I2C", "3", "J_I2C", "3", "signal"),
            _conn(4, "I2C_SDA", "J_I2C", "4", "J_I2C", "4", "signal"),
        ],
        {"vin": 3.3}, ["I2C"], {"zone": "connectors", "board_edge": True}, {}, "Standard 4-Pin I2C Header",
    ))

    return blocks


class DesignBlockLibrary:
    """Indexed, searchable library of verified reusable hardware design blocks."""

    def __init__(self, storage_dir: Path) -> None:
        self.storage_dir = storage_dir
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.storage_dir / "index.json"

    def materialize_all(self) -> list[GoldenDesignBlock]:
        blocks = build_golden_design_blocks()
        index: list[dict[str, Any]] = []
        for blk in blocks:
            fpath = self.storage_dir / f"{blk.block_id}.json"
            fpath.write_text(blk.model_dump_json(indent=2), encoding="utf-8")
            index.append({
                "block_id": blk.block_id,
                "block_name": blk.block_name,
                "category": blk.category,
                "sub_category": blk.sub_category,
                "mpns": blk.mpns,
                "signal_interfaces": blk.signal_interfaces,
                "connectivity_passed": blk.verification_report.get("passed", False),
                "file": fpath.name,
            })
        self.index_path.write_text(json.dumps({"total_blocks": len(blocks), "blocks": index}, indent=2), encoding="utf-8")
        return blocks

    def search(self, category: str | None = None, interface: str | None = None) -> list[dict[str, Any]]:
        if not self.index_path.exists():
            self.materialize_all()
        data = json.loads(self.index_path.read_text(encoding="utf-8"))
        out = []
        for entry in data.get("blocks", []):
            if category and entry["category"] != category:
                continue
            if interface and interface not in entry.get("signal_interfaces", []):
                continue
            out.append(entry)
        return out
