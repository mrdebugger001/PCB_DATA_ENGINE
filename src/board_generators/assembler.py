"""Shared builder helpers for assembling verified subsystems into BoardSystemIR."""

from __future__ import annotations

from typing import Any

from src.board_ir.schemas import (
    BoardArchitectureIR,
    BoardPowerTreeIR,
    BoardSpec,
    BoardSystemIR,
    ClockDomainIR,
    ConnectorPinMapIR,
    DifferentialPairIR,
    InterfaceContractIR,
    PlacementConstraintIR,
    PowerConverterIR,
    PowerDomainIR,
    PowerRailIR,
    PowerSequenceIR,
    PowerSourceIR,
    ProtectionCircuitIR,
    ResetDomainIR,
    SignalMapIR,
    SignalNetIR,
)
from src.circuit_ir.schemas import CircuitSpec, ComponentIR, ConnectionIR, NetIR, PinIR
from src.power_tree.engine import compute_power_and_thermal_budgets


def make_comp(
    ref: str,
    cid: str,
    mpn: str,
    val: str,
    lib_id: str,
    fp_id: str,
    pins: list[tuple[str, str, list[str]]],
    zone: str = "controller",
) -> ComponentIR:
    return ComponentIR(
        ref=ref,
        original_identifier=mpn,
        canonical_id=cid,
        mpn=mpn,
        value=val,
        kicad_lib_id=lib_id,
        footprint_id=fp_id,
        pins=[
            PinIR(
                pin_id=f"{ref}.{num}",
                pin_number=num,
                pin_name=name,
                roles=roles,
                is_power=any(r in {"power_in", "power_out", "ground"} for r in roles),
                is_no_connect="no_connect" in roles,
            )
            for num, name, roles in pins
        ],
        properties={"zone": zone},
    )


def make_conn(idx: int, net: str, r1: str, p1: str, r2: str, p2: str, rel: str = "signal") -> ConnectionIR:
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


def build_nets(names: list[str]) -> list[NetIR]:
    return [
        NetIR(
            net_id=f"n_{n}",
            net_name=n,
            original_net_name=n,
            is_power_net=any(t in n.upper() for t in ("VBUS", "VCC", "VDD", "VIN", "VOUT", "VREF", "GND", "5V", "3V3", "1V8")),
            is_ground_net="GND" in n.upper(),
        )
        for n in names
    ]


def standard_usb_5v_to_3v3_power_tree(
    consumer_refs: list[str],
    loads_ma: dict[str, tuple[float, float]],
    extra_3v3_decouple: list[str],
    ldo_ref: str = "U_LDO",
    ldo_mpn: str = "AP2112K-3.3TRG1",
    ldo_imax_a: float = 0.6,
    include_buck: bool = False,
    input_max_v: float = 5.5,
) -> BoardPowerTreeIR:
    """Create a complete, verified USB 5V (or DC->5V Buck) -> 3.3V LDO power tree."""
    sources = [
        PowerSourceIR(
            source_id="src_usb_5v",
            source_type="usb_5v" if not include_buck else "dc_barrel",
            nominal_voltage_v=5.0 if not include_buck else 12.0,
            min_voltage_v=4.75 if not include_buck else 6.5,
            max_voltage_v=input_max_v if not include_buck else 17.0,
            max_current_a=0.5 if not include_buck else 2.0,
            protection_ids=["prot_fuse_esd"],
        )
    ]
    protections = [
        ProtectionCircuitIR(
            protection_id="prot_fuse_esd",
            protection_type="overcurrent_fuse",
            component_refs=["F1", "D1"],
            clamp_or_trip_rating="500mA PTC + TVS",
            protected_net="VBUS_5V",
        )
    ]
    converters = []
    rails = []
    ordered = []

    if include_buck:
        converters.append(
            PowerConverterIR(
                converter_id="conv_buck_5v",
                ref="U_BUCK",
                mpn="TPS562201DDCR",
                topology="buck",
                input_rail="VIN_12V",
                output_rail="VBUS_5V",
                vin_min_v=4.5,
                vin_max_v=17.0,
                vout_v=5.0,
                imax_a=2.0,
                efficiency_est=0.90,
                required_external_refs=["L1", "C_BIN", "C_BOUT"],
            )
        )
        rails.append(
            PowerRailIR(
                rail_id="rail_12v",
                net_name="VIN_12V",
                nominal_v=12.0,
                min_v=6.5,
                max_v=17.0,
                decoupling_refs=["C_BIN"],
            )
        )
        ordered.append("VIN_12V")

    converters.append(
        PowerConverterIR(
            converter_id="conv_ldo_3v3",
            ref=ldo_ref,
            mpn=ldo_mpn,
            topology="ldo",
            input_rail="VBUS_5V",
            output_rail="VCC_3V3",
            vin_min_v=2.5 if "AP2112" in ldo_mpn else 4.75,
            vin_max_v=6.0 if "AP2112" in ldo_mpn else 12.0,
            vout_v=3.3,
            imax_a=ldo_imax_a,
            efficiency_est=0.66,
            dropout_v=0.25 if "AP2112" in ldo_mpn else 1.1,
            required_external_refs=["C_IN", "C_OUT"],
            enable_signal="EN_3V3",
        )
    )
    rails.extend([
        PowerRailIR(
            rail_id="rail_5v",
            net_name="VBUS_5V",
            nominal_v=5.0,
            min_v=4.75,
            max_v=5.5,
            source_converter_id="conv_buck_5v" if include_buck else None,
            decoupling_refs=["C_IN"],
        ),
        PowerRailIR(
            rail_id="rail_3v3",
            net_name="VCC_3V3",
            nominal_v=3.3,
            min_v=3.135,
            max_v=3.465,
            source_converter_id="conv_ldo_3v3",
            decoupling_refs=["C_OUT", *extra_3v3_decouple],
        ),
    ])
    ordered.extend(["VBUS_5V", "VCC_3V3"])

    domains = [
        PowerDomainIR(
            domain_id="dom_3v3",
            domain_name="Main 3.3V Digital Domain",
            nominal_v=3.3,
            ground_net="GND",
            rail_ids=["rail_3v3"],
            consumer_refs=consumer_refs,
        )
    ]
    seq = PowerSequenceIR(
        sequence_id="seq_std",
        ordered_rails=ordered,
        enable_dependencies={"VCC_3V3": "VBUS_5V"},
        pg_signals=["NRST"],
        reset_release_delay_ms=10.0,
        brownout_threshold_v=2.93,
        verified=True,
    )
    return BoardPowerTreeIR(
        sources=sources,
        protections=protections,
        converters=converters,
        rails=rails,
        domains=domains,
        sequencing=seq,
        ground_strategy="continuous_single_gnd",
    )


def finalize_board_system(
    board: BoardSystemIR,
    loads_ma: dict[str, tuple[float, float]],
) -> BoardSystemIR:
    """Compute power & thermal budgets and return finalized BoardSystemIR."""
    budgets, thermal = compute_power_and_thermal_budgets(board, loads_ma)
    board.power_tree.budgets = budgets
    board.thermal_budget = thermal
    return board
