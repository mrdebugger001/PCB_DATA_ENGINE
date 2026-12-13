"""Pin-role knowledge ontology for electronic components."""

from __future__ import annotations

from enum import Enum


class PinRole(str, Enum):
    POWER_IN = "power_in"
    POWER_OUT = "power_out"
    GROUND = "ground"
    ANALOG_INPUT = "analog_input"
    ANALOG_OUTPUT = "analog_output"
    DIGITAL_INPUT = "digital_input"
    DIGITAL_OUTPUT = "digital_output"
    BIDIRECTIONAL = "bidirectional"
    I2C_SDA = "i2c_sda"
    I2C_SCL = "i2c_scl"
    UART_TX = "uart_tx"
    UART_RX = "uart_rx"
    SPI_MOSI = "spi_mosi"
    SPI_MISO = "spi_miso"
    SPI_SCK = "spi_sck"
    SPI_CS = "spi_cs"
    RESET = "reset"
    ENABLE = "enable"
    OSCILLATOR = "oscillator"
    FEEDBACK = "feedback"
    PASSIVE = "passive"
    NO_CONNECT = "no_connect"
    USB_DP = "usb_dp"
    USB_DM = "usb_dm"
    USB_CC = "usb_cc"
    ESD_CLAMP = "esd_clamp"
    SHIELD = "shield"


VALID_PIN_ROLES: frozenset[str] = frozenset(role.value for role in PinRole)
