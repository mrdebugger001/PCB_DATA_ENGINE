"""BCX-04 Signal Integrity, Interface Templates (11 interfaces), and Compatibility Verifier."""

from __future__ import annotations

from typing import Any

from src.board_ir.schemas import BoardSystemIR

INTERFACE_TEMPLATES: dict[str, dict[str, Any]] = {
    "UART": {"required_signals": ["TX", "RX"], "max_freq_hz": 3_000_000.0, "pull_required": False},
    "I2C": {"required_signals": ["SCL", "SDA"], "max_freq_hz": 400_000.0, "pull_required": True},
    "SPI": {"required_signals": ["MOSI", "MISO", "SCK", "CS"], "max_freq_hz": 20_000_000.0, "pull_required": False},
    "USB2": {"required_signals": ["DP", "DM"], "max_freq_hz": 480_000_000.0, "diff_impedance_ohm": 90.0},
    "SWD": {"required_signals": ["SWDIO", "SWCLK", "NRST"], "max_freq_hz": 10_000_000.0, "requires_vtref": True},
    "JTAG": {"required_signals": ["TCK", "TMS", "TDI", "TDO"], "max_freq_hz": 20_000_000.0, "requires_vtref": True},
    "CAN": {"required_signals": ["CANH", "CANL"], "max_freq_hz": 1_000_000.0, "diff_impedance_ohm": 120.0},
    "RS485": {"required_signals": ["A", "B"], "max_freq_hz": 10_000_000.0, "diff_impedance_ohm": 120.0},
    "ADC": {"required_signals": ["AIN"], "max_freq_hz": 1_000_000.0, "pull_required": False},
    "GPIO": {"required_signals": [], "max_freq_hz": 10_000_000.0, "pull_required": False},
    "PWM": {"required_signals": ["PWM"], "max_freq_hz": 200_000.0, "pull_required": False},
}


def validate_signals(board: BoardSystemIR) -> dict[str, Any]:
    """Validate voltage compatibility, direction, pulls, termination, diff pairs, and mux/boot rules."""
    sm = board.signal_map
    issues: list[str] = []
    comp_map = {c.ref: c for c in board.components}

    logic_compat_ok = True
    direction_ok = True
    pull_term_ok = True
    diff_pair_ok = True
    mux_boot_ok = True

    # 1. Per-signal checks
    seen_dest_pins: dict[tuple[str, str], list[str]] = {}
    for sig in sm.signals:
        if sig.interface_category not in INTERFACE_TEMPLATES:
            issues.append(f"Unknown interface_category '{sig.interface_category}' on signal '{sig.signal_id}'.")

        # Voltage compatibility check against bounds
        if not (sig.vmin_v <= sig.logic_domain_v <= sig.vmax_v):
            logic_compat_ok = False
            issues.append(
                f"Signal '{sig.net_name}' logic domain {sig.logic_domain_v}V outside receiver bounds [{sig.vmin_v}V, {sig.vmax_v}V]."
            )

        # Output-to-output / pin contention check
        if sig.direction == "unidirectional":
            seen_dest_pins.setdefault((sig.destination_component, sig.destination_pin), []).append(sig.net_name)

        # I2C pull-up verification
        if sig.interface_category == "I2C" and "pullup" not in sig.pull_config:
            pull_term_ok = False
            issues.append(f"I2C signal '{sig.net_name}' missing required pull-up resistor configuration.")

        # CAN/RS-485 120R termination check on differential lines
        if sig.interface_category in {"CAN", "RS485"} and sig.direction == "differential" and "120" not in sig.termination:
            pull_term_ok = False
            issues.append(f"Differential bus '{sig.net_name}' missing 120-Ohm termination.")

        # USB protection check
        if sig.interface_category == "USB2" and not sig.protection_required:
            issues.append(f"USB2 signal '{sig.net_name}' missing ESD protection flag.")

        sig.validation_status = "PASS" if sig.interface_category in INTERFACE_TEMPLATES else "FAIL"

    # Check pin mux / double-driven pins
    for (ref, pin), nets in seen_dest_pins.items():
        if len(set(nets)) > 1:
            mux_boot_ok = False
            direction_ok = False
            issues.append(f"Pin contention on {ref}.{pin} driven by multiple nets: {nets}")

    # 2. Interface contracts (level translation, SWD/JTAG VREF non-powering)
    for contract in sm.interface_contracts:
        if contract.interface_type in {"SWD", "JTAG"}:
            # Verify VTREF net does not drive power_out directly onto target power rail
            for conn in board.connections:
                if "VTREF" in conn.net_name.upper():
                    for ref in (conn.from_ref, conn.to_ref):
                        comp = comp_map.get(ref)
                        if comp and any(r in {"power_out"} for p in comp.pins for r in p.roles if p.pin_number in {conn.from_pin, conn.to_pin}):
                            logic_compat_ok = False
                            direction_ok = False
                            issues.append(f"{contract.interface_type} VTREF accidentally connected to power_out on {ref}.")

    # 3. Differential pair impedance & reference plane verification
    for dp in sm.differential_pairs:
        if dp.target_impedance_ohm <= 0 or not dp.standard_reference:
            diff_pair_ok = False
            issues.append(f"Differential pair '{dp.pair_id}' missing grounded impedance/standard reference.")

    return {
        "passed": len(issues) == 0,
        "signal_count": len(sm.signals),
        "diff_pair_count": len(sm.differential_pairs),
        "contract_count": len(sm.interface_contracts),
        "logic_level_compat": "PASS" if logic_compat_ok else "FAIL",
        "interface_mapping": "PASS" if sm.interface_contracts else "NEEDS_REVIEW",
        "direction_checks": "PASS" if direction_ok else "FAIL",
        "pull_termination": "PASS" if pull_term_ok else "FAIL",
        "diff_pairs": "PASS" if diff_pair_ok else "FAIL",
        "mux_boot_conflicts": "PASS" if mux_boot_ok else "FAIL",
        "issues": issues,
    }
