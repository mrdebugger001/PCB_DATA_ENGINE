"""BCX-01: Board-level schemas extending CircuitIR without breaking existing 13 schemas."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, field_validator

from src.circuit_ir.schemas import (
    BoardIR,
    CircuitSpec,
    ComponentIR,
    ConnectionIR,
    NetIR,
    ValidationIR,
)


class PowerSourceIR(BaseModel):
    source_id: str
    source_type: str  # usb_5v | dc_barrel | external_header
    nominal_voltage_v: float
    min_voltage_v: float
    max_voltage_v: float
    max_current_a: float
    protection_ids: list[str] = Field(default_factory=list)
    mutually_exclusive_group: str | None = None

    @field_validator("max_voltage_v")
    @classmethod
    def check_low_voltage_safety(cls, v: float) -> float:
        if v > 24.0:
            raise ValueError(f"Safety policy violation: max_voltage_v={v}V exceeds 24V DC limit.")
        return v


class ProtectionCircuitIR(BaseModel):
    protection_id: str
    protection_type: str  # reverse_polarity | overcurrent_fuse | tvs_esd | lc_filter | inrush
    component_refs: list[str] = Field(default_factory=list)
    clamp_or_trip_rating: str = ""
    protected_net: str


class PowerConverterIR(BaseModel):
    converter_id: str
    ref: str
    mpn: str
    topology: str  # ldo | buck | boost | vref
    input_rail: str
    output_rail: str
    vin_min_v: float
    vin_max_v: float
    vout_v: float
    imax_a: float
    efficiency_est: float = 0.85
    dropout_v: float = 0.0
    required_external_refs: list[str] = Field(default_factory=list)
    pg_signal: str | None = None
    enable_signal: str | None = None


class PowerRailIR(BaseModel):
    rail_id: str
    net_name: str
    nominal_v: float
    tolerance_pct: float = 5.0
    min_v: float
    max_v: float
    max_ripple_mv: float = 50.0
    domain_id: str = "main_digital"
    source_converter_id: str | None = None
    decoupling_refs: list[str] = Field(default_factory=list)


class PowerDomainIR(BaseModel):
    domain_id: str
    domain_name: str
    nominal_v: float
    ground_net: str = "GND"
    isolated: bool = False
    rail_ids: list[str] = Field(default_factory=list)
    consumer_refs: list[str] = Field(default_factory=list)


class PowerBudgetIR(BaseModel):
    rail_net: str
    total_continuous_load_ma: float
    total_peak_load_ma: float
    available_capacity_ma: float
    regulator_efficiency: float
    estimated_power_dissipation_w: float
    thermal_margin_pct: float
    within_budget: bool
    consumer_breakdown: list[dict[str, Any]] = Field(default_factory=list)


class PowerSequenceIR(BaseModel):
    sequence_id: str
    ordered_rails: list[str] = Field(default_factory=list)
    enable_dependencies: dict[str, str] = Field(default_factory=dict)
    pg_signals: list[str] = Field(default_factory=list)
    reset_release_delay_ms: float = 10.0
    brownout_threshold_v: float | None = None
    verified: bool = False


class BoardPowerTreeIR(BaseModel):
    sources: list[PowerSourceIR] = Field(default_factory=list)
    protections: list[ProtectionCircuitIR] = Field(default_factory=list)
    converters: list[PowerConverterIR] = Field(default_factory=list)
    rails: list[PowerRailIR] = Field(default_factory=list)
    domains: list[PowerDomainIR] = Field(default_factory=list)
    budgets: list[PowerBudgetIR] = Field(default_factory=list)
    sequencing: PowerSequenceIR | None = None
    ground_strategy: str = "continuous_single_gnd"


class SignalNetIR(BaseModel):
    signal_id: str
    net_name: str
    source_component: str
    source_pin: str
    destination_component: str
    destination_pin: str
    interface_category: str  # UART | I2C | SPI | USB2 | SWD | JTAG | CAN | RS485 | ADC | GPIO | PWM
    direction: str  # unidirectional | bidirectional | differential
    logic_domain_v: float
    vmin_v: float
    vmax_v: float
    max_freq_hz: float = 0.0
    pull_config: str = "none"  # none | pullup_4k7 | pullup_10k | pulldown_5k1
    termination: str = "none"
    protection_required: bool = False
    connector_ref: str | None = None
    routing_priority: int = 1
    validation_status: str = "UNCHECKED"


class DifferentialPairIR(BaseModel):
    pair_id: str
    positive_signal: str
    negative_signal: str
    target_impedance_ohm: float
    max_skew_mm: float | None = None
    max_length_mm: float | None = None
    layer_assignment: str = "F.Cu"
    reference_plane: str = "GND"
    routing_class: str = "DIFF_PAIR"
    standard_reference: str


class InterfaceContractIR(BaseModel):
    interface_id: str
    interface_type: str
    controller_ref: str
    target_or_connector_ref: str
    voltage_v: float
    level_translator_ref: str | None = None
    signal_ids: list[str] = Field(default_factory=list)
    verified: bool = False
    notes: str = ""


class SignalMapIR(BaseModel):
    signals: list[SignalNetIR] = Field(default_factory=list)
    differential_pairs: list[DifferentialPairIR] = Field(default_factory=list)
    interface_contracts: list[InterfaceContractIR] = Field(default_factory=list)


class ClockDomainIR(BaseModel):
    clock_id: str
    net_name: str
    source_ref: str
    frequency_hz: float
    load_capacitance_pf: float | None = None
    crystal_ref: str | None = None
    consumer_refs: list[str] = Field(default_factory=list)


class ResetDomainIR(BaseModel):
    reset_id: str
    net_name: str
    active_low: bool = True
    driver_ref: str
    pull_resistor_ref: str | None = None
    filter_cap_ref: str | None = None
    target_refs: list[str] = Field(default_factory=list)


class ConnectorPinMapIR(BaseModel):
    connector_ref: str
    connector_mpn: str
    interface_role: str
    edge_location: str = "board_edge"
    pin_assignments: list[dict[str, str]] = Field(default_factory=list)


class PlacementConstraintIR(BaseModel):
    zone_id: str
    zone_type: str  # power_entry | power_conversion | controller | clock | programming | communication | analog | connectors
    component_refs: list[str] = Field(default_factory=list)
    keepout_or_proximity_mm: float | None = None
    board_edge_required: bool = False
    notes: str = ""


class ThermalBudgetIR(BaseModel):
    ambient_temp_c: float = 25.0
    max_board_temp_c: float = 85.0
    total_dissipation_w: float = 0.0
    hottest_component_ref: str | None = None
    estimated_junction_temp_c: float | None = None
    within_thermal_limits: bool = True


class BoardArchitectureIR(BaseModel):
    board_width_mm: float
    board_height_mm: float
    copper_layers: int = 2
    mounting_holes: list[tuple[float, float]] = Field(default_factory=list)
    enclosure_constraints: dict[str, Any] = Field(default_factory=dict)
    fabrication_constraints: dict[str, Any] = Field(
        default_factory=lambda: {"min_trace_mm": 0.15, "min_clearance_mm": 0.15, "copper_oz": 1.0}
    )
    functional_blocks: list[str] = Field(default_factory=list)
    clock_domains: list[ClockDomainIR] = Field(default_factory=list)
    reset_domains: list[ResetDomainIR] = Field(default_factory=list)
    connectors: list[ConnectorPinMapIR] = Field(default_factory=list)
    placement_constraints: list[PlacementConstraintIR] = Field(default_factory=list)


class BoardValidationIR(BaseModel):
    level1_circuit: dict[str, str] = Field(
        default_factory=lambda: {
            "file_valid": "UNCHECKED",
            "circuit_ir_complete": "UNCHECKED",
            "pin_mapping": "UNCHECKED",
            "connectivity": "UNCHECKED",
            "erc": "UNCHECKED",
        }
    )
    level2_power: dict[str, str] = Field(
        default_factory=lambda: {
            "power_tree_complete": "UNCHECKED",
            "rail_voltage_compat": "UNCHECKED",
            "current_budget": "UNCHECKED",
            "regulator_suitability": "UNCHECKED",
            "decoupling": "UNCHECKED",
            "sequencing": "UNCHECKED",
            "thermal": "UNCHECKED",
        }
    )
    level3_signal: dict[str, str] = Field(
        default_factory=lambda: {
            "logic_level_compat": "UNCHECKED",
            "interface_mapping": "UNCHECKED",
            "direction_checks": "UNCHECKED",
            "pull_termination": "UNCHECKED",
            "diff_pairs": "UNCHECKED",
            "mux_boot_conflicts": "UNCHECKED",
        }
    )
    level4_physical: dict[str, str] = Field(
        default_factory=lambda: {
            "drc": "UNCHECKED",
            "routing_complete": "UNCHECKED",
            "clearance": "UNCHECKED",
            "copper_zones": "UNCHECKED",
            "outline": "UNCHECKED",
            "collisions": "UNCHECKED",
            "layers": "UNCHECKED",
        }
    )
    level5_simulation: dict[str, str] = Field(
        default_factory=lambda: {"ngspice_power_analog": "UNCHECKED"}
    )
    level6_prototype: dict[str, str] = Field(
        default_factory=lambda: {"bench_tested": "UNCHECKED", "human_reviewed": "UNCHECKED"}
    )
    overall_status: str = "NEEDS_REVIEW"
    issues: list[str] = Field(default_factory=list)
    reports: dict[str, Any] = Field(default_factory=dict)


class BoardSpec(BaseModel):
    board_family: str
    complexity_level: str = "integrated_controller"
    description: str
    supply_inputs: list[str] = Field(default_factory=list)
    required_rails: list[str] = Field(default_factory=list)
    interfaces: list[str] = Field(default_factory=list)
    target_mcu_or_device: str | None = None
    copper_layers: int = 2
    dimensions_mm: tuple[float, float] = (70.0, 50.0)
    constraints: dict[str, Any] = Field(default_factory=dict)


class BoardSystemIR(BaseModel):
    schema_version: str = "3.0.0"
    board_id: str
    board_name: str
    board_family: str
    parent_board_id: str | None = None
    board_revision: str = "1.0"
    complexity_level: str = "integrated_controller"
    description: str
    source_id: str = "abae_v3_generator"
    source_licence: str = "MIT"
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    spec: BoardSpec
    circuit_spec: CircuitSpec = Field(default_factory=CircuitSpec)
    architecture: BoardArchitectureIR
    power_tree: BoardPowerTreeIR
    signal_map: SignalMapIR
    thermal_budget: ThermalBudgetIR = Field(default_factory=ThermalBudgetIR)

    components: list[ComponentIR] = Field(default_factory=list)
    nets: list[NetIR] = Field(default_factory=list)
    connections: list[ConnectionIR] = Field(default_factory=list)
    board_layout: BoardIR | None = None
    legacy_validation: ValidationIR = Field(default_factory=ValidationIR)
    board_validation: BoardValidationIR = Field(default_factory=BoardValidationIR)

    artifacts: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
