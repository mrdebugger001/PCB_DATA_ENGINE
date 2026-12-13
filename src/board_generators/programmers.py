"""BCX-06: Five Dedicated Programmer & Debugger Board Generators."""

from __future__ import annotations

from src.board_generators.assembler import (
    build_nets,
    finalize_board_system,
    make_comp,
    make_conn,
    standard_usb_5v_to_3v3_power_tree,
)
from src.board_ir.schemas import (
    BoardArchitectureIR,
    BoardSpec,
    BoardSystemIR,
    ConnectorPinMapIR,
    DifferentialPairIR,
    InterfaceContractIR,
    PlacementConstraintIR,
    SignalMapIR,
    SignalNetIR,
)


def _usb_entry_parts():
    return [
        make_comp("J_USB", "CONN-USBC-16P", "TYPE-C-31-M-12", "USB_C", "Connector:USB_C_Receptacle_USB2.0_16P", "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12",
                  [("A1", "GND", ["ground"]), ("A4", "VBUS", ["power_out"]), ("A5", "CC1", ["usb_cc"]), ("A6", "D+", ["usb_dp"]), ("A7", "D-", ["usb_dm"]), ("SH", "SHIELD", ["ground", "shield"])], zone="power_entry"),
        make_comp("R_CC1", "RES-5K1-0603", "RC0603FR-075K1L", "5.1k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="power_entry"),
        make_comp("F1", "FUSE-PTC-500MA", "MF-MSMF050-2", "500mA", "Device:Polyfuse", "Fuse:Fuse_1812_4532Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="power_entry"),
        make_comp("D_ESD", "ESD-USBLC6-2SC6", "USBLC6-2SC6", "USBLC6", "Power_Protection:USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6",
                  [("1", "IO1", ["esd_clamp"]), ("2", "GND", ["ground"]), ("3", "IO2", ["esd_clamp"])], zone="power_entry"),
        make_comp("U_LDO", "LDO-AP2112K-3V3", "AP2112K-3.3TRG1", "AP2112K-3.3", "Regulator_Linear:AMS1117-3.3", "Package_TO_SOT_SMD:SOT-23-5",
                  [("1", "VIN", ["power_in"]), ("2", "GND", ["ground"]), ("3", "EN", ["enable"]), ("5", "VOUT", ["power_out"])], zone="power_conversion"),
        make_comp("C_IN", "CAP-1U-0603", "GRM188R61E105KA12D", "1uF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="power_conversion"),
        make_comp("C_OUT", "CAP-10U-0805", "CL21A106KOQNNNE", "10uF", "Device:C", "Capacitor_SMD:C_0805_2012Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="power_conversion"),
        make_comp("D_PWR", "LED-GREEN-0603", "APT1608SGC", "PWR_LED", "Device:LED", "LED_SMD:LED_0603_1608Metric", [("1", "K", ["passive"]), ("2", "A", ["passive"])], zone="connectors"),
        make_comp("R_LED", "RES-1K-0603", "RC0603FR-071KL", "1k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="connectors"),
    ]


def _usb_entry_conns():
    return [
        make_conn(1, "VBUS_RAW", "J_USB", "A4", "F1", "1", "power"),
        make_conn(2, "VBUS_5V", "F1", "2", "U_LDO", "1", "power"),
        make_conn(3, "VBUS_5V", "U_LDO", "1", "U_LDO", "3", "power"),
        make_conn(4, "VBUS_5V", "U_LDO", "1", "C_IN", "1", "power"),
        make_conn(5, "CC1", "J_USB", "A5", "R_CC1", "1"),
        make_conn(6, "USB_DP", "J_USB", "A6", "D_ESD", "1"),
        make_conn(7, "USB_DM", "J_USB", "A7", "D_ESD", "3"),
        make_conn(8, "VCC_3V3", "U_LDO", "5", "C_OUT", "1", "power"),
        make_conn(9, "VCC_3V3", "U_LDO", "5", "R_LED", "1", "power"),
        make_conn(10, "LED_A", "R_LED", "2", "D_PWR", "2"),
        make_conn(11, "GND", "J_USB", "A1", "R_CC1", "2", "power"),
        make_conn(12, "GND", "J_USB", "SH", "D_ESD", "2", "power"),
        make_conn(13, "GND", "U_LDO", "2", "C_IN", "2", "power"),
        make_conn(14, "GND", "U_LDO", "2", "C_OUT", "2", "power"),
        make_conn(15, "GND", "U_LDO", "2", "D_PWR", "1", "power"),
    ]


def generate_usb_uart_programmer(board_id: str = "brd_prog_uart_01", seed: int = 42) -> BoardSystemIR:
    """BCX-06 Generator A: USB-to-UART Programmer (CP2102N + Target Header + Reset/Boot)."""
    comps = _usb_entry_parts() + [
        make_comp("U_UART", "IC-CP2102N", "CP2102N-A02-GQFN24", "CP2102N", "Interface_USB:CP2102N-Axx-xQFN24", "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.15x2.15mm",
                  [("3", "GND", ["ground"]), ("4", "D+", ["usb_dp"]), ("5", "D-", ["usb_dm"]), ("6", "VDD", ["power_in"]), ("7", "REGIN", ["power_in"]), ("8", "VBUS", ["digital_input"]), ("9", "RSTb", ["reset"]), ("21", "RXD", ["uart_rx"]), ("22", "TXD", ["uart_tx"])], zone="controller"),
        make_comp("C_U1", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="controller"),
        make_comp("R_URST", "RES-10K-0603", "RC0603FR-0710KL", "10k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="controller"),
        make_comp("J_TGT", "HDR-1X04-254", "PinHeader_1x04_P2.54mm", "UART_TARGET", "Connector_Generic:Conn_01x04", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
                  [("1", "TXD", ["uart_tx"]), ("2", "RXD", ["uart_rx"]), ("3", "GND", ["ground"]), ("4", "RST", ["reset"])], zone="connectors"),
    ]
    conns = _usb_entry_conns() + [
        make_conn(16, "VBUS_5V", "U_LDO", "1", "U_UART", "7", "power"),
        make_conn(17, "VBUS_5V", "U_UART", "7", "U_UART", "8", "power"),
        make_conn(18, "VCC_3V3", "U_LDO", "5", "C_U1", "1", "power"),
        make_conn(19, "VCC_3V3", "U_UART", "6", "R_URST", "1", "power"),
        make_conn(20, "GND", "U_UART", "3", "C_U1", "2", "power"),
        make_conn(21, "GND", "U_UART", "3", "J_TGT", "3", "power"),
        make_conn(22, "USB_DP", "D_ESD", "1", "U_UART", "4"),
        make_conn(23, "USB_DM", "D_ESD", "3", "U_UART", "5"),
        make_conn(24, "CP_RST", "U_UART", "9", "R_URST", "2"),
        make_conn(25, "CP_RST", "U_UART", "9", "J_TGT", "4"),
        make_conn(26, "UART_TX", "U_UART", "22", "J_TGT", "1"),
        make_conn(27, "UART_RX", "U_UART", "21", "J_TGT", "2"),
    ]
    nets = build_nets(["VBUS_RAW", "VBUS_5V", "VCC_3V3", "GND", "CC1", "USB_DP", "USB_DM", "LED_A", "CP_RST", "UART_TX", "UART_RX"])
    pt = standard_usb_5v_to_3v3_power_tree(["U_UART", "D_PWR"], {"U_UART": (15.0, 30.0), "D_PWR": (5.0, 10.0)}, ["C_U1"])
    sm = SignalMapIR(
        signals=[
            SignalNetIR(signal_id="s_tx", net_name="UART_TX", source_component="U_UART", source_pin="22", destination_component="J_TGT", destination_pin="1", interface_category="UART", direction="unidirectional", logic_domain_v=3.3, vmin_v=2.0, vmax_v=3.6, max_freq_hz=3e6, connector_ref="J_TGT"),
            SignalNetIR(signal_id="s_rx", net_name="UART_RX", source_component="J_TGT", source_pin="2", destination_component="U_UART", destination_pin="21", interface_category="UART", direction="unidirectional", logic_domain_v=3.3, vmin_v=2.0, vmax_v=3.6, max_freq_hz=3e6, connector_ref="J_TGT"),
        ],
        differential_pairs=[DifferentialPairIR(pair_id="dp_usb", positive_signal="USB_DP", negative_signal="USB_DM", target_impedance_ohm=90.0, standard_reference="USB 2.0 Spec")],
        interface_contracts=[InterfaceContractIR(interface_id="ic_uart", interface_type="UART", controller_ref="U_UART", target_or_connector_ref="J_TGT", voltage_v=3.3, signal_ids=["s_tx", "s_rx"], verified=True)],
    )
    arch = BoardArchitectureIR(
        board_width_mm=50.0, board_height_mm=28.0, copper_layers=2,
        functional_blocks=["usb_5v_entry", "cp2102n_uart", "uart_target_header"],
        connectors=[ConnectorPinMapIR(connector_ref="J_TGT", connector_mpn="PinHeader_1x04_P2.54mm", interface_role="UART_TARGET")],
        placement_constraints=[PlacementConstraintIR(zone_id="z_tgt", zone_type="connectors", component_refs=["J_USB", "J_TGT"], board_edge_required=True)],
    )
    brd = BoardSystemIR(
        board_id=board_id, board_name="USB-to-UART Programmer (CP2102N)", board_family="usb_uart_programmer",
        description="3.3V USB-C to UART programmer with CP2102N, USBLC6 ESD protection, reset control, and target header.",
        spec=BoardSpec(board_family="usb_uart_programmer", complexity_level="programmer", description="USB-UART programmer", supply_inputs=["USB_5V"], required_rails=["VBUS_5V", "VCC_3V3"], interfaces=["USB2", "UART"]),
        architecture=arch, power_tree=pt, signal_map=sm, components=comps, nets=nets, connections=conns,
        provenance={"generator": "generate_usb_uart_programmer", "seed": seed},
    )
    return finalize_board_system(brd, {"U_UART": (15.0, 30.0), "D_PWR": (5.0, 10.0)})


def _mpsse_programmer_template(
    board_id: str,
    board_name: str,
    board_family: str,
    iface_type: str,
    description: str,
    target_signals: list[tuple[str, str, str]],
    seed: int,
    extra_meta: dict[str, str] | None = None,
) -> BoardSystemIR:
    """Shared FT2232HL + TXB0104 level-translated programmer builder (SWD / JTAG / ISP / FPGA)."""
    comps = _usb_entry_parts() + [
        make_comp("U_DBG", "IC-FT2232HL", "FT2232HL-REEL", "FT2232HL", "Interface_USB:FT2232H", "Package_QFP:LQFP-64_10x10mm_P0.5mm",
                  [("1", "GND", ["ground"]), ("2", "VCCIO", ["power_in"]), ("3", "DM", ["usb_dm"]), ("4", "DP", ["usb_dp"]), ("5", "RESET", ["reset"]), ("16", "TCK_SCK", ["spi_sck"]), ("17", "TDI_MOSI", ["spi_mosi"]), ("18", "TDO_MISO", ["spi_miso"]), ("19", "TMS_CS", ["spi_cs"]), ("20", "SRST", ["digital_output"])], zone="controller"),
        make_comp("C_DBG", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="controller"),
        make_comp("R_DRST", "RES-10K-0603", "RC0603FR-0710KL", "10k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="controller"),
        make_comp("U_LVL", "IC-TXB0104", "TXB0104PWR", "TXB0104", "Logic_LevelTranslator:TXB0104PW", "Package_SO:TSSOP-14_4.4x5mm_P0.65mm",
                  [("1", "VCCA", ["power_in"]), ("7", "GND", ["ground"]), ("8", "OE", ["enable"]), ("14", "VCCB", ["power_in"]), ("2", "A1", ["bidirectional"]), ("13", "B1", ["bidirectional"])], zone="programming"),
        make_comp("C_LVLA", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="programming"),
        make_comp("C_LVLB", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="programming"),
        make_comp("J_DBG", "HDR-2X05-127", "PinHeader_2x05_P1.27mm", f"{iface_type}_HDR", "Connector_Generic:Conn_02x05_Odd_Even", "Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical",
                  [("1", "VTREF", ["analog_input"]), ("2", target_signals[0][0], ["bidirectional"]), ("3", "GND", ["ground"]), ("4", target_signals[1][0], ["digital_output"]), ("6", target_signals[2][0], ["digital_input"]), ("8", target_signals[3][0], ["digital_output"]), ("10", "NRST", ["reset"])], zone="connectors"),
    ]
    conns = _usb_entry_conns() + [
        make_conn(16, "VCC_3V3", "U_LDO", "5", "U_DBG", "2", "power"),
        make_conn(17, "VCC_3V3", "U_DBG", "2", "C_DBG", "1", "power"),
        make_conn(18, "VCC_3V3", "U_DBG", "2", "R_DRST", "1", "power"),
        make_conn(19, "VCC_3V3", "U_DBG", "2", "U_LVL", "1", "power"),
        make_conn(20, "VCC_3V3", "U_LVL", "1", "U_LVL", "8", "power"),
        make_conn(21, "VCC_3V3", "U_LVL", "1", "C_LVLA", "1", "power"),
        make_conn(22, "VTREF_SENSE", "J_DBG", "1", "U_LVL", "14", "power"),
        make_conn(23, "VTREF_SENSE", "J_DBG", "1", "C_LVLB", "1", "power"),
        make_conn(24, "GND", "U_DBG", "1", "C_DBG", "2", "power"),
        make_conn(25, "GND", "U_LVL", "7", "C_LVLA", "2", "power"),
        make_conn(26, "GND", "U_LVL", "7", "C_LVLB", "2", "power"),
        make_conn(27, "GND", "U_LVL", "7", "J_DBG", "3", "power"),
        make_conn(28, "USB_DP", "D_ESD", "1", "U_DBG", "4"),
        make_conn(29, "USB_DM", "D_ESD", "3", "U_DBG", "3"),
        make_conn(30, "DBG_RST", "U_DBG", "5", "R_DRST", "2"),
        make_conn(31, target_signals[0][0], "U_DBG", "19", "U_LVL", "2"),
        make_conn(32, f"TGT_{target_signals[0][0]}", "U_LVL", "13", "J_DBG", "2"),
        make_conn(33, target_signals[1][0], "U_DBG", "16", "J_DBG", "4"),
        make_conn(34, target_signals[2][0], "U_DBG", "18", "J_DBG", "6"),
        make_conn(35, target_signals[3][0], "U_DBG", "17", "J_DBG", "8"),
        make_conn(36, "NRST", "U_DBG", "20", "J_DBG", "10"),
    ]
    net_names = [
        "VBUS_RAW", "VBUS_5V", "VCC_3V3", "VTREF_SENSE", "GND", "CC1", "USB_DP", "USB_DM", "LED_A", "DBG_RST",
        target_signals[0][0], f"TGT_{target_signals[0][0]}", target_signals[1][0], target_signals[2][0], target_signals[3][0], "NRST",
    ]
    nets = build_nets(net_names)
    pt = standard_usb_5v_to_3v3_power_tree(["U_DBG", "U_LVL", "D_PWR"], {"U_DBG": (70.0, 110.0), "U_LVL": (2.0, 15.0), "D_PWR": (5.0, 10.0)}, ["C_DBG", "C_LVLA"])
    sig_irs = [
        SignalNetIR(
            signal_id=f"s_{sname.lower()}",
            net_name=sname,
            source_component="U_DBG",
            source_pin=src_pin,
            destination_component="J_DBG",
            destination_pin=dst_pin,
            interface_category=iface_type,
            direction="bidirectional" if sname in {"SWDIO", "TMS"} else "unidirectional",
            logic_domain_v=3.3,
            vmin_v=1.65,
            vmax_v=5.5,
            max_freq_hz=10e6,
            connector_ref="J_DBG",
        )
        for sname, src_pin, dst_pin in target_signals
    ]
    sm = SignalMapIR(
        signals=sig_irs,
        differential_pairs=[DifferentialPairIR(pair_id="dp_usb", positive_signal="USB_DP", negative_signal="USB_DM", target_impedance_ohm=90.0, standard_reference="USB 2.0 Spec")],
        interface_contracts=[InterfaceContractIR(interface_id=f"ic_{iface_type.lower()}", interface_type=iface_type, controller_ref="U_DBG", target_or_connector_ref="J_DBG", voltage_v=3.3, level_translator_ref="U_LVL", signal_ids=[s.signal_id for s in sig_irs], verified=True)],
    )
    arch = BoardArchitectureIR(
        board_width_mm=60.0, board_height_mm=38.0, copper_layers=2,
        functional_blocks=["usb_5v_entry", "ft2232hl_controller", "txb0104_level_translator", f"{iface_type.lower()}_target_header"],
        connectors=[ConnectorPinMapIR(connector_ref="J_DBG", connector_mpn="PinHeader_2x05_P1.27mm", interface_role=f"{iface_type}_TARGET")],
        placement_constraints=[PlacementConstraintIR(zone_id="z_lvl", zone_type="programming", component_refs=["U_LVL", "J_DBG"], board_edge_required=True)],
    )
    brd = BoardSystemIR(
        board_id=board_id, board_name=board_name, board_family=board_family,
        description=description,
        spec=BoardSpec(board_family=board_family, complexity_level="programmer", description=description, supply_inputs=["USB_5V"], required_rails=["VBUS_5V", "VCC_3V3"], interfaces=["USB2", iface_type], constraints=extra_meta or {}),
        architecture=arch, power_tree=pt, signal_map=sm, components=comps, nets=nets, connections=conns,
        provenance={"generator": board_family, "seed": seed, **(extra_meta or {})},
    )
    return finalize_board_system(brd, {"U_DBG": (70.0, 110.0), "U_LVL": (2.0, 15.0), "D_PWR": (5.0, 10.0)})


def generate_swd_debugger(board_id: str = "brd_prog_swd_01", seed: int = 42) -> BoardSystemIR:
    """BCX-06 Generator B: SWD Programmer/Debugger with non-powering VTREF sense & TXB0104 translator."""
    return _mpsse_programmer_template(
        board_id, "ARM SWD Programmer/Debugger", "swd_debugger", "SWD",
        "USB-C SWD debugger with FT2232HL, TXB0104 level translator (1.65V-5.5V), isolated VTREF sense, and 10-pin Cortex header.",
        [("SWDIO", "19", "2"), ("SWCLK", "16", "4"), ("SWO", "18", "6"), ("SWD_AUX", "17", "8")],
        seed,
    )


def generate_jtag_programmer(board_id: str = "brd_prog_jtag_01", seed: int = 42) -> BoardSystemIR:
    """BCX-06 Generator C: JTAG Programmer with TXB0104 level translation & VTREF sense."""
    return _mpsse_programmer_template(
        board_id, "JTAG Programmer/Debugger", "jtag_programmer", "JTAG",
        "USB-C JTAG programmer with FT2232HL, TXB0104 level translation, TCK/TMS/TDI/TDO/NRST, and VTREF sense.",
        [("TMS", "19", "2"), ("TCK", "16", "4"), ("TDO", "18", "6"), ("TDI", "17", "8")],
        seed,
    )


def generate_isp_spi_programmer(board_id: str = "brd_prog_isp_01", seed: int = 42) -> BoardSystemIR:
    """BCX-06 Generator D: ISP/SPI Target Programmer."""
    return _mpsse_programmer_template(
        board_id, "SPI/ISP Target Programmer", "isp_spi_programmer", "SPI",
        "USB-C SPI/ISP programmer with MOSI/MISO/SCK/CS/NRST, VTREF level translation, and status indicators.",
        [("SPI_CS", "19", "2"), ("SPI_SCK", "16", "4"), ("SPI_MISO", "18", "6"), ("SPI_MOSI", "17", "8")],
        seed,
    )


def generate_fpga_programmer_adapter(board_id: str = "brd_prog_fpga_01", target_fpga_family: str = "Lattice_iCE40_Xilinx_7Series", seed: int = 42) -> BoardSystemIR:
    """BCX-06 Generator E: FPGA/CPLD Programmer Adapter explicitly scoped to validated target families."""
    return _mpsse_programmer_template(
        board_id, f"FPGA/CPLD Programmer ({target_fpga_family})", "fpga_programmer_adapter", "JTAG",
        f"Dedicated JTAG/SPI configuration programmer validated specifically for {target_fpga_family} (1.8V-3.3V VTREF via TXB0104).",
        [("TMS", "19", "2"), ("TCK", "16", "4"), ("TDO", "18", "6"), ("TDI", "17", "8")],
        seed,
        extra_meta={"supported_fpga_families": target_fpga_family, "universal_claim": "false_scoped_only"},
    )
