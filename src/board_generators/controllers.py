"""BCX-05: Four Independent Integrated Controller Board Generators."""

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
    ClockDomainIR,
    ConnectorPinMapIR,
    DifferentialPairIR,
    InterfaceContractIR,
    PlacementConstraintIR,
    PowerDomainIR,
    PowerRailIR,
    ResetDomainIR,
    SignalMapIR,
    SignalNetIR,
)
from src.circuit_ir.schemas import CircuitSpec


def _base_mcu_core_parts(mcu_id: str = "STM32F103C8T6"):
    mcu_map = {
        "STM32F103C8T6": ("MCU-STM32F103C8", "MCU_ST_STM32F1:STM32F103C8T6", "Package_QFP:LQFP-48_7x7mm_P0.5mm"),
        "RP2040": ("MCU-RP2040", "MCU_RaspberryPi_and_Boards:RP2040", "Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm"),
        "ESP32-WROOM-32E-N4": ("MCU-ESP32-WROOM", "RF_Module:ESP32-WROOM-32", "RF_Module:ESP32-WROOM-32"),
    }
    cid, lib, fp = mcu_map.get(mcu_id, mcu_map["STM32F103C8T6"])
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
        make_comp("U1", cid, mcu_id, mcu_id, lib, fp,
                  [("1", "VDD", ["power_in"]), ("2", "GND", ["ground"]), ("3", "NRST", ["reset"]), ("4", "SCL", ["i2c_scl"]), ("5", "SDA", ["i2c_sda"]), ("6", "TX", ["uart_tx"]), ("7", "RX", ["uart_rx"]), ("14", "OSC_IN", ["oscillator"]), ("15", "OSC_OUT", ["oscillator"])], zone="controller"),
        make_comp("C_DEC1", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="controller"),
        make_comp("R_RST", "RES-10K-0603", "RC0603FR-0710KL", "10k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="clock"),
        make_comp("Y1", "XTAL-8MHZ-3225", "ABM8-8.000MHZ-B2-T", "8MHz", "Device:Crystal_GND24", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
                  [("1", "X1", ["oscillator"]), ("2", "GND", ["ground"]), ("3", "X2", ["oscillator"]), ("4", "GND", ["ground"])], zone="clock"),
        make_comp("C_X1", "CAP-22P-0603", "GRM1885C1H220JA01D", "22pF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="clock"),
        make_comp("C_X2", "CAP-22P-0603", "GRM1885C1H220JA01D", "22pF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="clock"),
        make_comp("R_SCL", "RES-4K7-0603", "RC0603FR-074K7L", "4.7k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="communication"),
        make_comp("R_SDA", "RES-4K7-0603", "RC0603FR-074K7L", "4.7k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="communication"),
        make_comp("J_SWD", "HDR-2X05-127", "PinHeader_2x05_P1.27mm", "SWD", "Connector_Generic:Conn_02x05_Odd_Even", "Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical",
                  [("1", "VTREF", ["analog_input"]), ("2", "SWDIO", ["bidirectional"]), ("3", "GND", ["ground"]), ("4", "SWCLK", ["digital_input"]), ("10", "NRST", ["reset"])], zone="programming"),
        make_comp("J_EXP", "HDR-1X04-254", "PinHeader_1x04_P2.54mm", "I2C_UART", "Connector_Generic:Conn_01x04", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
                  [("1", "VCC", ["power_in"]), ("2", "GND", ["ground"]), ("3", "SCL", ["i2c_scl"]), ("4", "SDA", ["i2c_sda"])], zone="connectors"),
        make_comp("D_PWR", "LED-GREEN-0603", "APT1608SGC", "PWR_LED", "Device:LED", "LED_SMD:LED_0603_1608Metric", [("1", "K", ["passive"]), ("2", "A", ["passive"])], zone="connectors"),
        make_comp("R_LED", "RES-1K-0603", "RC0603FR-071KL", "1k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="connectors"),
    ]


def _base_mcu_connections():
    return [
        make_conn(1, "VBUS_RAW", "J_USB", "A4", "F1", "1", "power"),
        make_conn(2, "VBUS_5V", "F1", "2", "U_LDO", "1", "power"),
        make_conn(3, "VBUS_5V", "U_LDO", "1", "U_LDO", "3", "power"),
        make_conn(4, "VBUS_5V", "U_LDO", "1", "C_IN", "1", "power"),
        make_conn(5, "CC1", "J_USB", "A5", "R_CC1", "1"),
        make_conn(6, "USB_DP", "J_USB", "A6", "D_ESD", "1"),
        make_conn(7, "USB_DM", "J_USB", "A7", "D_ESD", "3"),
        make_conn(8, "VCC_3V3", "U_LDO", "5", "C_OUT", "1", "power"),
        make_conn(9, "VCC_3V3", "U_LDO", "5", "U1", "1", "power"),
        make_conn(10, "VCC_3V3", "U1", "1", "C_DEC1", "1", "power"),
        make_conn(11, "VCC_3V3", "U1", "1", "R_RST", "1", "power"),
        make_conn(12, "VCC_3V3", "U1", "1", "R_SCL", "1", "power"),
        make_conn(13, "VCC_3V3", "U1", "1", "R_SDA", "1", "power"),
        make_conn(14, "VCC_3V3", "U1", "1", "J_EXP", "1", "power"),
        make_conn(15, "VCC_3V3", "U1", "1", "J_SWD", "1", "power"),
        make_conn(16, "VCC_3V3", "U1", "1", "R_LED", "1", "power"),
        make_conn(17, "LED_A", "R_LED", "2", "D_PWR", "2"),
        make_conn(18, "NRST", "U1", "3", "R_RST", "2"),
        make_conn(19, "NRST", "U1", "3", "J_SWD", "10"),
        make_conn(20, "I2C_SCL", "U1", "4", "R_SCL", "2"),
        make_conn(21, "I2C_SCL", "U1", "4", "J_EXP", "3"),
        make_conn(22, "I2C_SDA", "U1", "5", "R_SDA", "2"),
        make_conn(23, "I2C_SDA", "U1", "5", "J_EXP", "4"),
        make_conn(24, "UART_TX", "U1", "6", "J_SWD", "2"),
        make_conn(25, "UART_RX", "U1", "7", "J_SWD", "4"),
        make_conn(26, "OSC_IN", "Y1", "1", "C_X1", "1"),
        make_conn(27, "OSC_IN", "Y1", "1", "U1", "14"),
        make_conn(28, "OSC_OUT", "Y1", "3", "C_X2", "1"),
        make_conn(29, "OSC_OUT", "Y1", "3", "U1", "15"),
        make_conn(30, "GND", "J_USB", "A1", "R_CC1", "2", "power"),
        make_conn(31, "GND", "J_USB", "SH", "D_ESD", "2", "power"),
        make_conn(30, "GND", "U_LDO", "2", "C_IN", "2", "power"),
        make_conn(31, "GND", "U_LDO", "2", "C_OUT", "2", "power"),
        make_conn(32, "GND", "U1", "2", "C_DEC1", "2", "power"),
        make_conn(33, "GND", "Y1", "2", "C_X1", "2", "power"),
        make_conn(34, "GND", "Y1", "4", "C_X2", "2", "power"),
        make_conn(35, "GND", "J_SWD", "3", "J_EXP", "2", "power"),
        make_conn(36, "GND", "J_EXP", "2", "D_PWR", "1", "power"),
    ]


def generate_advanced_mcu_controller(board_id: str = "brd_mcu_ctrl_01", mcu_id: str = "STM32F103C8T6", seed: int = 42) -> BoardSystemIR:
    """BCX-05 Generator A: Integrated Advanced MCU Controller Board."""
    from src.circuit_ir.schemas import PinIR

    comps = _base_mcu_core_parts(mcu_id)
    for c in comps:
        if c.ref == "U1":
            c.pins.extend([
                PinIR(pin_id="U1.8", pin_number="8", pin_name="SPI_CS", roles=["spi_cs"]),
                PinIR(pin_id="U1.9", pin_number="9", pin_name="SPI_MOSI", roles=["spi_mosi"]),
                PinIR(pin_id="U1.10", pin_number="10", pin_name="SPI_MISO", roles=["spi_miso"]),
                PinIR(pin_id="U1.11", pin_number="11", pin_name="SPI_SCK", roles=["spi_sck"]),
            ])
    # Add SPI Flash W25Q16JV
    comps.append(make_comp("U_FL", "MEM-W25Q16JV", "W25Q16JVSSIQ", "W25Q16JV", "Memory_Flash:W25Q16JVSS", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm",
                           [("1", "/CS", ["spi_cs"]), ("2", "DO", ["spi_miso"]), ("4", "GND", ["ground"]), ("5", "DI", ["spi_mosi"]), ("6", "CLK", ["spi_sck"]), ("8", "VCC", ["power_in"])], zone="controller"))
    conns = _base_mcu_connections() + [
        make_conn(39, "VCC_3V3", "U1", "1", "U_FL", "8", "power"),
        make_conn(40, "GND", "U1", "2", "U_FL", "4", "power"),
        make_conn(41, "SPI_CS", "U1", "8", "U_FL", "1"),
        make_conn(42, "SPI_MOSI", "U1", "9", "U_FL", "5"),
        make_conn(43, "SPI_MISO", "U1", "10", "U_FL", "2"),
        make_conn(44, "SPI_SCK", "U1", "11", "U_FL", "6"),
    ]
    nets = build_nets(["VBUS_RAW", "VBUS_5V", "VCC_3V3", "GND", "CC1", "USB_DP", "USB_DM", "LED_A", "NRST", "I2C_SCL", "I2C_SDA", "UART_TX", "UART_RX", "OSC_IN", "OSC_OUT", "SPI_CS", "SPI_MOSI", "SPI_MISO", "SPI_SCK"])

    pt = standard_usb_5v_to_3v3_power_tree(["U1", "U_FL", "D_PWR"], {"U1": (36.0, 75.0), "U_FL": (5.0, 25.0), "D_PWR": (5.0, 10.0)}, ["C_DEC1"])
    sm = SignalMapIR(
        signals=[
            SignalNetIR(signal_id="s_usb_dp", net_name="USB_DP", source_component="J_USB", source_pin="A6", destination_component="D_ESD", destination_pin="1", interface_category="USB2", direction="differential", logic_domain_v=3.3, vmin_v=0.0, vmax_v=3.6, max_freq_hz=12e6, protection_required=True, connector_ref="J_USB"),
            SignalNetIR(signal_id="s_usb_dm", net_name="USB_DM", source_component="J_USB", source_pin="A7", destination_component="D_ESD", destination_pin="3", interface_category="USB2", direction="differential", logic_domain_v=3.3, vmin_v=0.0, vmax_v=3.6, max_freq_hz=12e6, protection_required=True, connector_ref="J_USB"),
            SignalNetIR(signal_id="s_i2c_scl", net_name="I2C_SCL", source_component="U1", source_pin="4", destination_component="J_EXP", destination_pin="3", interface_category="I2C", direction="bidirectional", logic_domain_v=3.3, vmin_v=2.0, vmax_v=3.6, max_freq_hz=400e3, pull_config="pullup_4k7", connector_ref="J_EXP"),
            SignalNetIR(signal_id="s_i2c_sda", net_name="I2C_SDA", source_component="U1", source_pin="5", destination_component="J_EXP", destination_pin="4", interface_category="I2C", direction="bidirectional", logic_domain_v=3.3, vmin_v=2.0, vmax_v=3.6, max_freq_hz=400e3, pull_config="pullup_4k7", connector_ref="J_EXP"),
            SignalNetIR(signal_id="s_swd_io", net_name="UART_TX", source_component="U1", source_pin="6", destination_component="J_SWD", destination_pin="2", interface_category="SWD", direction="bidirectional", logic_domain_v=3.3, vmin_v=2.0, vmax_v=3.6, max_freq_hz=4e6, connector_ref="J_SWD"),
        ],
        differential_pairs=[DifferentialPairIR(pair_id="dp_usb", positive_signal="USB_DP", negative_signal="USB_DM", target_impedance_ohm=90.0, max_skew_mm=1.5, standard_reference="USB 2.0 Spec")],
        interface_contracts=[
            InterfaceContractIR(interface_id="ic_i2c", interface_type="I2C", controller_ref="U1", target_or_connector_ref="J_EXP", voltage_v=3.3, signal_ids=["s_i2c_scl", "s_i2c_sda"], verified=True),
            InterfaceContractIR(interface_id="ic_swd", interface_type="SWD", controller_ref="U1", target_or_connector_ref="J_SWD", voltage_v=3.3, signal_ids=["s_swd_io"], verified=True),
        ],
    )
    arch = BoardArchitectureIR(
        board_width_mm=80.0, board_height_mm=55.0, copper_layers=2,
        mounting_holes=[(4.0, 4.0), (76.0, 4.0), (76.0, 51.0), (4.0, 51.0)],
        functional_blocks=["usb_5v_entry", "ldo_3v3", "mcu_core", "clock_8mhz", "spi_flash", "i2c_pullups", "swd_debug"],
        clock_domains=[ClockDomainIR(clock_id="clk_hse", net_name="OSC_IN", source_ref="Y1", frequency_hz=8e6, load_capacitance_pf=18.0, crystal_ref="Y1", consumer_refs=["U1"])],
        reset_domains=[ResetDomainIR(reset_id="rst_main", net_name="NRST", driver_ref="J_SWD", pull_resistor_ref="R_RST", target_refs=["U1"])],
        connectors=[
            ConnectorPinMapIR(connector_ref="J_USB", connector_mpn="TYPE-C-31-M-12", interface_role="USB_POWER_DATA"),
            ConnectorPinMapIR(connector_ref="J_SWD", connector_mpn="PinHeader_2x05_P1.27mm", interface_role="SWD_DEBUG"),
            ConnectorPinMapIR(connector_ref="J_EXP", connector_mpn="PinHeader_1x04_P2.54mm", interface_role="I2C_EXPANSION"),
        ],
        placement_constraints=[
            PlacementConstraintIR(zone_id="z_pwr", zone_type="power_entry", component_refs=["J_USB", "F1", "D_ESD", "R_CC1"], board_edge_required=True),
            PlacementConstraintIR(zone_id="z_reg", zone_type="power_conversion", component_refs=["U_LDO", "C_IN", "C_OUT"]),
            PlacementConstraintIR(zone_id="z_mcu", zone_type="controller", component_refs=["U1", "C_DEC1", "U_FL"]),
            PlacementConstraintIR(zone_id="z_clk", zone_type="clock", component_refs=["Y1", "C_X1", "C_X2", "R_RST"], keepout_or_proximity_mm=5.0),
        ],
    )
    brd = BoardSystemIR(
        board_id=board_id, board_name=f"Advanced MCU Controller ({mcu_id})", board_family="advanced_mcu_controller",
        description=f"Integrated 3.3V {mcu_id} controller board with USB-C, 8MHz HSE, SPI Flash, I2C, and SWD.",
        spec=BoardSpec(board_family="advanced_mcu_controller", description=f"{mcu_id} controller", supply_inputs=["USB_5V"], required_rails=["VBUS_5V", "VCC_3V3"], interfaces=["USB2", "I2C", "SPI", "SWD"], target_mcu_or_device=mcu_id),
        circuit_spec=CircuitSpec(domain="advanced_mcu_controller", supply_voltages=["VBUS_5V", "VCC_3V3"], interfaces=["USB2", "I2C", "SPI", "SWD"]),
        architecture=arch, power_tree=pt, signal_map=sm, components=comps, nets=nets, connections=conns,
        provenance={"generator": "generate_advanced_mcu_controller", "seed": seed},
    )
    return finalize_board_system(brd, {"U1": (36.0, 75.0), "U_FL": (5.0, 25.0), "D_PWR": (5.0, 10.0)})


def generate_communication_controller(board_id: str = "brd_comm_can_01", comm_type: str = "CAN", seed: int = 42) -> BoardSystemIR:
    """BCX-05 Generator B: Communication Controller (CAN / RS-485 + MCU + Termination)."""
    comps = _base_mcu_core_parts("STM32F103C8T6")
    if comm_type.upper() == "RS485":
        comps.extend([
            make_comp("U_485", "IC-MAX485ESA", "MAX485ESA+", "MAX485", "Interface_UART:MAX485E", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                      [("1", "RO", ["digital_output"]), ("4", "DI", ["digital_input"]), ("5", "GND", ["ground"]), ("6", "A", ["bidirectional"]), ("7", "B", ["bidirectional"]), ("8", "VCC", ["power_in"])], zone="communication"),
            make_comp("R_TERM", "RES-120R-0603", "RC0603FR-07120RL", "120", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="communication"),
            make_comp("C_485", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="communication"),
            make_comp("J_BUS", "HDR-1X04-254", "PinHeader_1x04_P2.54mm", "RS485_BUS", "Connector_Generic:Conn_01x04", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
                      [("1", "A", ["bidirectional"]), ("2", "B", ["bidirectional"]), ("3", "GND", ["ground"]), ("4", "VCC", ["power_in"])], zone="connectors"),
        ])
        extra_conns = [
            make_conn(39, "VBUS_5V", "U_LDO", "1", "U_485", "8", "power"),
            make_conn(40, "VBUS_5V", "U_485", "8", "C_485", "1", "power"),
            make_conn(41, "GND", "U_485", "5", "C_485", "2", "power"),
            make_conn(42, "GND", "U_485", "5", "J_BUS", "3", "power"),
            make_conn(43, "VBUS_5V", "U_485", "8", "J_BUS", "4", "power"),
            make_conn(44, "UART_TX", "U1", "6", "U_485", "4"),
            make_conn(45, "UART_RX", "U1", "7", "U_485", "1"),
            make_conn(46, "BUS_P", "U_485", "6", "R_TERM", "1"),
            make_conn(47, "BUS_P", "U_485", "6", "J_BUS", "1"),
            make_conn(48, "BUS_N", "U_485", "7", "R_TERM", "2"),
            make_conn(49, "BUS_N", "U_485", "7", "J_BUS", "2"),
        ]
        iface, diff_std, bus_v = "RS485", "TIA/EIA-485", 5.0
    else:
        comps.extend([
            make_comp("U_CAN", "IC-SN65HVD230", "SN65HVD230DR", "SN65HVD230", "Interface_CAN_LIN:SN65HVD230", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                      [("1", "D", ["digital_input"]), ("2", "GND", ["ground"]), ("3", "VCC", ["power_in"]), ("4", "R", ["digital_output"]), ("6", "CANL", ["bidirectional"]), ("7", "CANH", ["bidirectional"])], zone="communication"),
            make_comp("R_TERM", "RES-120R-0603", "RC0603FR-07120RL", "120", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="communication"),
            make_comp("C_CAN", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="communication"),
            make_comp("J_BUS", "HDR-1X04-254", "PinHeader_1x04_P2.54mm", "CAN_BUS", "Connector_Generic:Conn_01x04", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
                      [("1", "CANH", ["bidirectional"]), ("2", "CANL", ["bidirectional"]), ("3", "GND", ["ground"]), ("4", "NC", ["no_connect"])], zone="connectors"),
        ])
        extra_conns = [
            make_conn(39, "VCC_3V3", "U1", "1", "U_CAN", "3", "power"),
            make_conn(40, "VCC_3V3", "U_CAN", "3", "C_CAN", "1", "power"),
            make_conn(41, "GND", "U_CAN", "2", "C_CAN", "2", "power"),
            make_conn(42, "GND", "U_CAN", "2", "J_BUS", "3", "power"),
            make_conn(43, "UART_TX", "U1", "6", "U_CAN", "1"),
            make_conn(44, "UART_RX", "U1", "7", "U_CAN", "4"),
            make_conn(45, "BUS_P", "U_CAN", "7", "R_TERM", "1"),
            make_conn(46, "BUS_P", "U_CAN", "7", "J_BUS", "1"),
            make_conn(47, "BUS_N", "U_CAN", "6", "R_TERM", "2"),
            make_conn(48, "BUS_N", "U_CAN", "6", "J_BUS", "2"),
        ]
        iface, diff_std, bus_v = "CAN", "ISO 11898-2", 3.3

    conns = _base_mcu_connections() + extra_conns
    nets = build_nets(["VBUS_RAW", "VBUS_5V", "VCC_3V3", "GND", "CC1", "USB_DP", "USB_DM", "LED_A", "NRST", "I2C_SCL", "I2C_SDA", "UART_TX", "UART_RX", "OSC_IN", "OSC_OUT", "BUS_P", "BUS_N"])
    pt = standard_usb_5v_to_3v3_power_tree(["U1", "U_CAN" if iface == "CAN" else "U_485", "D_PWR"], {"U1": (36.0, 75.0), "U_CAN": (10.0, 60.0), "U_485": (5.0, 50.0), "D_PWR": (5.0, 10.0)}, ["C_DEC1"])
    sm = SignalMapIR(
        signals=[
            SignalNetIR(signal_id="s_bus_p", net_name="BUS_P", source_component="U_CAN" if iface == "CAN" else "U_485", source_pin="7" if iface == "CAN" else "6", destination_component="J_BUS", destination_pin="1", interface_category=iface, direction="differential", logic_domain_v=bus_v, vmin_v=0.0, vmax_v=5.5, max_freq_hz=1e6, termination="120R_parallel", connector_ref="J_BUS"),
            SignalNetIR(signal_id="s_bus_n", net_name="BUS_N", source_component="U_CAN" if iface == "CAN" else "U_485", source_pin="6" if iface == "CAN" else "7", destination_component="J_BUS", destination_pin="2", interface_category=iface, direction="differential", logic_domain_v=bus_v, vmin_v=0.0, vmax_v=5.5, max_freq_hz=1e6, termination="120R_parallel", connector_ref="J_BUS"),
        ],
        differential_pairs=[DifferentialPairIR(pair_id="dp_bus", positive_signal="BUS_P", negative_signal="BUS_N", target_impedance_ohm=120.0, max_skew_mm=5.0, standard_reference=diff_std)],
        interface_contracts=[InterfaceContractIR(interface_id="ic_bus", interface_type=iface, controller_ref="U1", target_or_connector_ref="J_BUS", voltage_v=bus_v, signal_ids=["s_bus_p", "s_bus_n"], verified=True)],
    )
    arch = BoardArchitectureIR(
        board_width_mm=85.0, board_height_mm=55.0, copper_layers=2,
        functional_blocks=["usb_5v_entry", "ldo_3v3", "mcu_core", f"{iface.lower()}_transceiver", "termination_120r"],
        connectors=[ConnectorPinMapIR(connector_ref="J_BUS", connector_mpn="PinHeader_1x04_P2.54mm", interface_role=f"{iface}_BUS")],
        placement_constraints=[
            PlacementConstraintIR(zone_id="z_comm", zone_type="communication", component_refs=["U_CAN" if iface == "CAN" else "U_485", "R_TERM", "J_BUS"], board_edge_required=True),
        ],
    )
    brd = BoardSystemIR(
        board_id=board_id, board_name=f"Communication Controller ({iface})", board_family="communication_controller",
        description=f"Integrated STM32 {iface} communication controller with 120R differential termination and USB-C power.",
        spec=BoardSpec(board_family="communication_controller", description=f"{iface} controller", supply_inputs=["USB_5V"], required_rails=["VBUS_5V", "VCC_3V3"], interfaces=[iface, "UART", "I2C", "SWD"]),
        architecture=arch, power_tree=pt, signal_map=sm, components=comps, nets=nets, connections=conns,
        provenance={"generator": "generate_communication_controller", "comm_type": iface, "seed": seed},
    )
    return finalize_board_system(brd, {"U1": (36.0, 75.0), "U_CAN": (10.0, 60.0), "U_485": (5.0, 50.0), "D_PWR": (5.0, 10.0)})


def generate_mixed_signal_controller(board_id: str = "brd_mixed_sig_01", seed: int = 42) -> BoardSystemIR:
    """BCX-05 Generator C: Mixed-Signal Controller (MCU + REF3030 VREF + OPA2340 AFE + RC Filter)."""
    comps = _base_mcu_core_parts("STM32F103C8T6") + [
        make_comp("U_VREF", "VREF-REF3030", "REF3030AIDBZR", "REF3030", "Reference_Voltage:REF3030", "Package_TO_SOT_SMD:SOT-23",
                  [("1", "IN", ["power_in"]), ("2", "OUT", ["power_out"]), ("3", "GND", ["ground"])], zone="analog"),
        make_comp("C_VREF", "CAP-100N-0603", "GRM188R71H104KA93D", "100nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="analog"),
        make_comp("U_AFE", "OPAMP-OPA2340", "OPA2340UA", "OPA2340", "Amplifier_Operational:LM358", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                  [("1", "OUT1", ["analog_output"]), ("2", "IN1-", ["analog_input"]), ("3", "IN1+", ["analog_input"]), ("4", "V-", ["ground"]), ("8", "V+", ["power_in"])], zone="analog"),
        make_comp("R_AAF", "RES-1K-0603", "RC0603FR-071KL", "1k", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="analog"),
        make_comp("C_AAF", "CAP-10N-0603", "GRM188R71H103KA01D", "10nF", "Device:C", "Capacitor_SMD:C_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="analog"),
    ]
    from src.circuit_ir.schemas import PinIR

    for c in comps:
        if c.ref == "U1":
            c.pins.append(PinIR(pin_id="U1.12", pin_number="12", pin_name="ADC_IN", roles=["analog_input"]))
    conns = _base_mcu_connections() + [
        make_conn(39, "VCC_3V3", "U1", "1", "U_VREF", "1", "power"),
        make_conn(40, "VREF_3V0", "U_VREF", "2", "C_VREF", "1", "power"),
        make_conn(41, "VCC_3V3", "U1", "1", "U_AFE", "8", "power"),
        make_conn(42, "GND", "U_VREF", "3", "C_VREF", "2", "power"),
        make_conn(43, "GND", "U_AFE", "4", "C_AAF", "2", "power"),
        make_conn(44, "AIN_BUF", "U_AFE", "1", "U_AFE", "2"),
        make_conn(45, "AIN_BUF", "U_AFE", "1", "R_AAF", "1"),
        make_conn(46, "VREF_3V0", "U_VREF", "2", "U_AFE", "3", "power"),
        make_conn(47, "ADC_IN", "R_AAF", "2", "C_AAF", "1"),
        make_conn(48, "ADC_IN", "R_AAF", "2", "U1", "12"),
    ]
    nets = build_nets(["VBUS_RAW", "VBUS_5V", "VCC_3V3", "VREF_3V0", "GND", "CC1", "USB_DP", "USB_DM", "LED_A", "NRST", "I2C_SCL", "I2C_SDA", "UART_TX", "UART_RX", "OSC_IN", "OSC_OUT", "AIN_BUF", "ADC_IN"])
    pt = standard_usb_5v_to_3v3_power_tree(["U1", "U_VREF", "U_AFE", "D_PWR"], {"U1": (36.0, 75.0), "U_VREF": (1.0, 5.0), "U_AFE": (2.0, 5.0), "D_PWR": (5.0, 10.0)}, ["C_DEC1"])
    pt.rails.append(PowerRailIR(rail_id="rail_vref", net_name="VREF_3V0", nominal_v=3.0, min_v=2.99, max_v=3.01, domain_id="dom_analog", decoupling_refs=["C_VREF"]))
    pt.domains.append(PowerDomainIR(domain_id="dom_analog", domain_name="Low-Noise Analog Domain", nominal_v=3.0, ground_net="GND", rail_ids=["rail_vref"], consumer_refs=["U_AFE"]))

    sm = SignalMapIR(
        signals=[SignalNetIR(signal_id="s_adc", net_name="ADC_IN", source_component="U_AFE", source_pin="1", destination_component="U1", destination_pin="12", interface_category="ADC", direction="unidirectional", logic_domain_v=3.0, vmin_v=0.0, vmax_v=3.3, max_freq_hz=15915.0)],
        interface_contracts=[InterfaceContractIR(interface_id="ic_adc", interface_type="ADC", controller_ref="U1", target_or_connector_ref="U_AFE", voltage_v=3.0, signal_ids=["s_adc"], verified=True)],
    )
    arch = BoardArchitectureIR(
        board_width_mm=85.0, board_height_mm=60.0, copper_layers=4,
        functional_blocks=["usb_5v_entry", "ldo_3v3", "mcu_core", "vref_3v0", "opa2340_afe", "rc_antialias"],
        placement_constraints=[
            PlacementConstraintIR(zone_id="z_analog", zone_type="analog", component_refs=["U_VREF", "C_VREF", "U_AFE", "R_AAF", "C_AAF"], keepout_or_proximity_mm=3.0),
            PlacementConstraintIR(zone_id="z_digital", zone_type="controller", component_refs=["U1", "C_DEC1"]),
        ],
    )
    brd = BoardSystemIR(
        board_id=board_id, board_name="Mixed-Signal Sensor Controller", board_family="mixed_signal_controller",
        description="4-layer mixed-signal controller with REF3030 3.0V precision reference, OPA2340 buffer, and RC anti-alias ADC input.",
        spec=BoardSpec(board_family="mixed_signal_controller", description="Mixed-signal controller", copper_layers=4, supply_inputs=["USB_5V"], required_rails=["VBUS_5V", "VCC_3V3", "VREF_3V0"], interfaces=["ADC", "I2C", "SWD"]),
        architecture=arch, power_tree=pt, signal_map=sm, components=comps, nets=nets, connections=conns,
        provenance={"generator": "generate_mixed_signal_controller", "seed": seed},
    )
    return finalize_board_system(brd, {"U1": (36.0, 75.0), "U_VREF": (1.0, 5.0), "U_AFE": (2.0, 5.0), "D_PWR": (5.0, 10.0)})


def generate_low_voltage_actuator_controller(board_id: str = "brd_actuator_lv_01", seed: int = 42) -> BoardSystemIR:
    """BCX-05 Generator D: Low-Voltage (<=24V) Actuator Controller with PWM & INA219 Current Monitor."""
    comps = _base_mcu_core_parts("STM32F103C8T6") + [
        make_comp("U_MON", "SENS-INA219", "INA219AIDCNR", "INA219", "Sensor_Current:INA219", "Package_TO_SOT_SMD:SOT-23-8",
                  [("1", "VDD", ["power_in"]), ("2", "GND", ["ground"]), ("3", "SCL", ["i2c_scl"]), ("4", "SDA", ["i2c_sda"])], zone="power_conversion"),
        make_comp("Q1", "MOS-AO3400A", "AO3400A", "AO3400A", "Device:Q_NMOS_GSD", "Package_TO_SOT_SMD:SOT-23",
                  [("1", "G", ["digital_input"]), ("2", "S", ["ground"]), ("3", "D", ["passive"])], zone="connectors"),
        make_comp("R_GATE", "RES-100R-0603", "RC0603FR-07100RL", "100", "Device:R", "Resistor_SMD:R_0603_1608Metric", [("1", "1", ["passive"]), ("2", "2", ["passive"])], zone="connectors"),
        make_comp("D_FLY", "DIO-SS34", "SS34-E3/57T", "SS34", "Device:D_Schottky", "Diode_SMD:D_SMA", [("1", "K", ["passive"]), ("2", "A", ["passive"])], zone="connectors"),
        make_comp("J_OUT", "HDR-1X04-254", "PinHeader_1x04_P2.54mm", "LOAD_OUT", "Connector_Generic:Conn_01x04", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
                  [("1", "VPLUS", ["power_in"]), ("2", "DRAIN", ["passive"]), ("3", "GND", ["ground"]), ("4", "FB", ["analog_input"])], zone="connectors"),
    ]
    from src.circuit_ir.schemas import PinIR

    for c in comps:
        if c.ref == "U1":
            c.pins.extend([
                PinIR(pin_id="U1.13", pin_number="13", pin_name="PWM_OUT", roles=["digital_output"]),
                PinIR(pin_id="U1.16", pin_number="16", pin_name="ADC_FB", roles=["analog_input"]),
            ])
    conns = _base_mcu_connections() + [
        make_conn(39, "VCC_3V3", "U1", "1", "U_MON", "1", "power"),
        make_conn(40, "GND", "U_MON", "2", "Q1", "2", "power"),
        make_conn(41, "GND", "Q1", "2", "J_OUT", "3", "power"),
        make_conn(42, "I2C_SCL", "U1", "4", "U_MON", "3"),
        make_conn(43, "I2C_SDA", "U1", "5", "U_MON", "4"),
        make_conn(44, "PWM_DRV", "U1", "13", "R_GATE", "1"),
        make_conn(45, "GATE_Q1", "R_GATE", "2", "Q1", "1"),
        make_conn(46, "LOAD_DRAIN", "Q1", "3", "D_FLY", "2"),
        make_conn(47, "LOAD_DRAIN", "Q1", "3", "J_OUT", "2"),
        make_conn(48, "VBUS_5V", "U_LDO", "1", "D_FLY", "1", "power"),
        make_conn(49, "VBUS_5V", "D_FLY", "1", "J_OUT", "1", "power"),
        make_conn(50, "ADC_FB", "U1", "16", "J_OUT", "4"),
    ]
    nets = build_nets(["VBUS_RAW", "VBUS_5V", "VCC_3V3", "GND", "CC1", "USB_DP", "USB_DM", "LED_A", "NRST", "I2C_SCL", "I2C_SDA", "UART_TX", "UART_RX", "OSC_IN", "OSC_OUT", "PWM_DRV", "GATE_Q1", "LOAD_DRAIN", "ADC_FB"])
    pt = standard_usb_5v_to_3v3_power_tree(["U1", "U_MON", "D_PWR"], {"U1": (36.0, 75.0), "U_MON": (1.0, 2.0), "D_PWR": (5.0, 10.0)}, ["C_DEC1"])
    sm = SignalMapIR(
        signals=[SignalNetIR(signal_id="s_pwm", net_name="PWM_DRV", source_component="U1", source_pin="13", destination_component="Q1", destination_pin="1", interface_category="PWM", direction="unidirectional", logic_domain_v=3.3, vmin_v=1.5, vmax_v=12.0, max_freq_hz=25000.0, connector_ref="J_OUT")],
        interface_contracts=[InterfaceContractIR(interface_id="ic_pwm", interface_type="PWM", controller_ref="U1", target_or_connector_ref="Q1", voltage_v=3.3, signal_ids=["s_pwm"], verified=True)],
    )
    arch = BoardArchitectureIR(
        board_width_mm=80.0, board_height_mm=55.0, copper_layers=2,
        functional_blocks=["usb_5v_entry", "ldo_3v3", "mcu_core", "ina219_monitor", "low_side_mosfet_stage"],
        connectors=[ConnectorPinMapIR(connector_ref="J_OUT", connector_mpn="PinHeader_1x04_P2.54mm", interface_role="LOW_VOLTAGE_ACTUATOR")],
    )
    brd = BoardSystemIR(
        board_id=board_id, board_name="Low-Voltage Actuator Controller", board_family="low_voltage_actuator_controller",
        description="Low-voltage <=24V MOSFET PWM actuator controller with flyback diode and INA219 current monitoring.",
        spec=BoardSpec(board_family="low_voltage_actuator_controller", description="Low-voltage PWM actuator controller", supply_inputs=["USB_5V"], required_rails=["VBUS_5V", "VCC_3V3"], interfaces=["PWM", "I2C", "SWD"]),
        architecture=arch, power_tree=pt, signal_map=sm, components=comps, nets=nets, connections=conns,
        provenance={"generator": "generate_low_voltage_actuator_controller", "seed": seed},
    )
    return finalize_board_system(brd, {"U1": (36.0, 75.0), "U_MON": (1.0, 2.0), "D_PWR": (5.0, 10.0)})
