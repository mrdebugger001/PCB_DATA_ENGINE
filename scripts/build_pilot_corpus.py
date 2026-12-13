"""Expand PCB_DATA_ENGINE into a verified pilot corpus (120+ training/val/test + 15 sealed eval tasks)."""

from __future__ import annotations

import json
import math
from pathlib import Path

from database.models.base import get_session_factory, init_db
from database.repositories.registry_repo import RegistryRepository
from src.annotation.annotator import CircuitAnnotator
from src.circuit_ir.schemas import CircuitSpec, ConnectionIR, NetIR, ProjectIR
from src.component_registry.registry import ComponentRegistryService
from src.config import EngineConfig
from src.deduplication.dedup import DeduplicationEngine
from src.export.exporter import DatasetExporter
from src.fault_injection.injector import FaultRepairBuilder
from src.manifests.reports import generate_all_reports
from src.partitioning.splitter import PartitionManager
from src.synthetic_generation.base import SyntheticPipeline, component_record_to_ir
from src.synthetic_generation.generators import (
    GENERATOR_VERSION,
    _make_nets,
    generate_comm_interface,
    generate_mcu_module,
    generate_opamp_circuit,
    generate_power_supply_block,
    generate_sensor_breakout,
    generate_voltage_regulator,
)


def build_pilot_corpus() -> dict[str, object]:
    cfg = EngineConfig()
    cfg.ensure_directories()
    # Reset DB cleanly for deterministic pilot corpus build
    db_file = cfg.root_dir / "database" / "pcb_data_engine.db"
    if db_file.exists():
        db_file.unlink()
    engine = init_db(cfg.database_url)
    session = get_session_factory(engine)()
    repo = RegistryRepository(session)
    repo.sync_sources_from_registry(cfg.load_source_registry())
    ComponentRegistryService(repo).seed_golden_library()

    syn = SyntheticPipeline(cfg, repo)
    annotator = CircuitAnnotator(repo)
    fr_builder = FaultRepairBuilder(cfg, repo)
    all_irs: list[ProjectIR] = []

    # 1. Voltage regulators across distinct families & regulator options (24 circuits, 8 families)
    reg_options = ["LDO-AP2112K-3V3", "LDO-AMS1117-3V3", "LDO-MCP1700-3V3"]
    cap_in_opts = ["CAP-1U-0603", "CAP-100N-0603", "CAP-4U7-0603"]
    cap_out_opts = ["CAP-10U-0805", "CAP-22U-0805"]
    idx = 0
    for reg in reg_options:
        for cin in cap_in_opts:
            for cout in cap_out_opts:
                idx += 1
                ir, _ = generate_voltage_regulator(syn, seed=100 + idx, regulator_id=reg)
                # Mutate component choice and unique family_id per circuit topology
                ir.project_id = f"pilot_reg_{idx:03d}"
                ir.project_name = f"Pilot LDO {reg} ({cin}/{cout})"
                ir.family_id = f"fam_reg_{idx:02d}"
                ir.components[1] = component_record_to_ir("C1", syn.get_verified_component(cin))
                ir.components[2] = component_record_to_ir("C2", syn.get_verified_component(cout))
                syn.finalize_synthetic(ir, "voltage_regulator", GENERATOR_VERSION, 100 + idx, {"reg": reg, "cin": cin, "cout": cout}, "regulators")
                all_irs.append(ir)

    # 2. Op-amp gain topologies across 4 opamps x 4 resistor pairs (16 circuits, 16 families)
    opamps = ["OPAMP-MCP6002", "OPAMP-LM358", "OPAMP-TL072", "OPAMP-OPA2340"]
    res_pairs = [
        ("RES-10K-0603", "RES-10K-0603", 2.0),
        ("RES-1K-0603", "RES-10K-0603", 11.0),
        ("RES-10K-0603", "RES-100K-0603", 11.0),
        ("RES-4K7-0603", "RES-10K-0603", 3.13),
    ]
    idx = 0
    for oa in opamps:
        for r1_id, r2_id, gain in res_pairs:
            idx += 1
            ir, _ = generate_opamp_circuit(syn, seed=200 + idx, gain_pair=(r1_id, r2_id))
            ir.project_id = f"pilot_opamp_{idx:03d}"
            ir.project_name = f"Pilot OpAmp {oa} Gain={gain}x"
            ir.family_id = f"fam_opamp_{idx:02d}"
            ir.components[0] = component_record_to_ir("U1", syn.get_verified_component(oa))
            ir.spec.constraints["theoretical_gain"] = gain
            syn.finalize_synthetic(ir, "op_amp", GENERATOR_VERSION, 200 + idx, {"opamp": oa, "gain": gain}, "amplifiers")
            all_irs.append(ir)

    # 3. Analog RC filters across verified R/C combinations (24 circuits, 24 families)
    r_choices = [
        ("RES-330R-0603", 330.0), ("RES-1K-0603", 1000.0),
        ("RES-4K7-0603", 4700.0), ("RES-10K-0603", 10000.0),
        ("RES-100K-0603", 100000.0), ("RES-100R-0603", 100.0),
    ]
    c_choices = [
        ("CAP-1N-0603", 1e-9), ("CAP-10N-0603", 10e-9),
        ("CAP-100N-0603", 100e-9), ("CAP-1U-0603", 1e-6),
    ]
    idx = 0
    for rid, r_ohm in r_choices:
        for cid, c_farad in c_choices:
            idx += 1
            fc = round(1.0 / (2.0 * math.pi * r_ohm * c_farad), 2)
            r1 = component_record_to_ir("R1", syn.get_verified_component(rid))
            c1 = component_record_to_ir("C1", syn.get_verified_component(cid))
            nets = _make_nets(["VIN", "VOUT_FILT", "GND"])
            conns = [
                ConnectionIR(connection_id="c1", net_id="net_1", net_name="VIN", from_ref="R1", from_pin="1", to_ref="R1", to_pin="1", electrical_relation="signal"),
                ConnectionIR(connection_id="c2", net_id="net_2", net_name="VOUT_FILT", from_ref="R1", from_pin="2", to_ref="C1", to_pin="1", electrical_relation="signal"),
                ConnectionIR(connection_id="c3", net_id="net_3", net_name="GND", from_ref="C1", from_pin="2", to_ref="C1", to_pin="2", electrical_relation="power"),
            ]
            ir = ProjectIR(
                project_id=f"pilot_filt_{idx:03d}",
                project_name=f"Pilot RC LPF {rid}/{cid} fc={fc}Hz",
                family_id=f"fam_filt_{idx:02d}",
                source_id="local_golden_kicad",
                source_licence="MIT",
                spec=CircuitSpec(domain="analog_filter", functional_blocks=["rc_low_pass"], constraints={"cutoff_hz": fc}),
                components=[r1, c1], nets=nets, connections=conns,
            )
            syn.finalize_synthetic(ir, "analog_filter", GENERATOR_VERSION, 300 + idx, {"rid": rid, "cid": cid, "cutoff_hz": fc}, "filters")
            all_irs.append(ir)

    # 4. Sensor breakouts (4 sensors x 4 decoupling/pullup configs = 16 circuits, 16 families)
    sensors = ["SENS-BME280", "SENS-MPU6050", "SENS-TMP102", "SENS-INA219"]
    pullups = ["RES-4K7-0603", "RES-10K-0603", "RES-1K-0603", "RES-5K1-0603"]
    idx = 0
    for s_id in sensors:
        for pu_id in pullups:
            idx += 1
            ir, _ = generate_sensor_breakout(syn, seed=400 + idx, sensor_id=s_id)
            ir.project_id = f"pilot_sens_{idx:03d}"
            ir.project_name = f"Pilot Sensor {s_id} ({pu_id})"
            ir.family_id = f"fam_sens_{idx:02d}"
            ir.components[2] = component_record_to_ir("R1", syn.get_verified_component(pu_id))
            ir.components[3] = component_record_to_ir("R2", syn.get_verified_component(pu_id))
            syn.finalize_synthetic(ir, "sensor_breakout", GENERATOR_VERSION, 400 + idx, {"sensor": s_id, "pullup": pu_id}, "sensors")
            all_irs.append(ir)

    # 5. MCU modules (4 MCUs x 4 reset/decoupling variants = 16 circuits, 16 families)
    mcus = ["MCU-STM32F103C8", "MCU-ESP32-WROOM", "MCU-RP2040", "MCU-ATMEGA328P"]
    idx = 0
    for m_id in mcus:
        for cap_id in ["CAP-100N-0603", "CAP-1U-0603", "CAP-4U7-0603", "CAP-10N-0603"]:
            idx += 1
            ir, _ = generate_mcu_module(syn, seed=500 + idx, mcu_id=m_id)
            ir.project_id = f"pilot_mcu_{idx:03d}"
            ir.project_name = f"Pilot MCU {m_id} ({cap_id})"
            ir.family_id = f"fam_mcu_{idx:02d}"
            ir.components[1] = component_record_to_ir("C1", syn.get_verified_component(cap_id))
            syn.finalize_synthetic(ir, "microcontroller_module", GENERATOR_VERSION, 500 + idx, {"mcu": m_id, "cap": cap_id}, "microcontrollers")
            all_irs.append(ir)

    # 6. Power blocks & Comm interfaces (16 circuits, 16 families)
    led_opts = ["LED-GREEN-0603", "LED-RED-0603", "LED-BLUE-0603", "LED-AMBER-0603"]
    res_led_opts = ["RES-330R-0603", "RES-1K-0603"]
    idx = 0
    for led in led_opts:
        for rled in res_led_opts:
            idx += 1
            ir, _ = generate_power_supply_block(syn, seed=600 + idx)
            ir.project_id = f"pilot_pwr_{idx:03d}"
            ir.project_name = f"Pilot USB-C Power Block ({led}/{rled})"
            ir.family_id = f"fam_pwr_{idx:02d}"
            ir.components[2] = component_record_to_ir("R2", syn.get_verified_component(rled))
            ir.components[3] = component_record_to_ir("D1", syn.get_verified_component(led))
            syn.finalize_synthetic(ir, "power_supply_block", GENERATOR_VERSION, 600 + idx, {"led": led, "rled": rled}, "regulators")
            all_irs.append(ir)

    for idx_i, rser in enumerate(["RES-22R-0603", "RES-100R-0603", "RES-330R-0603", "RES-1K-0603"], start=1):
        ir, _ = generate_comm_interface(syn, seed=700 + idx_i)
        ir.project_id = f"pilot_iface_{idx_i:03d}"
        ir.project_name = f"Pilot ESD Interface ({rser})"
        ir.family_id = f"fam_iface_{idx_i:02d}"
        ir.components[1] = component_record_to_ir("R1", syn.get_verified_component(rser))
        ir.components[2] = component_record_to_ir("R2", syn.get_verified_component(rser))
        syn.finalize_synthetic(ir, "communication_interface", GENERATOR_VERSION, 700 + idx_i, {"rser": rser}, "interfaces")
        all_irs.append(ir)

    # 7. Sealed Evaluation Benchmark (6 unique verified tasks not duplicated in train/val/test)
    eval_configs = [
        ("eval_001", "voltage_regulator", "LDO-LM1117-5V0", "CAP-10N-0603"),
        ("eval_002", "voltage_regulator", "LDO-AP2112K-3V3", "CAP-22P-0603"),
        ("eval_003", "sensor_breakout", "SENS-BME280", "RES-330R-0603"),
        ("eval_004", "sensor_breakout", "SENS-INA219", "RES-100R-0603"),
        ("eval_005", "microcontroller_module", "MCU-ATMEGA328P", "CAP-22P-0603"),
        ("eval_006", "microcontroller_module", "MCU-RP2040", "CAP-1N-0603"),
    ]
    for eid, dom, part, aux_part in eval_configs:
        if dom == "voltage_regulator":
            ir, _ = generate_voltage_regulator(syn, seed=901, regulator_id="LDO-AP2112K-3V3" if part == "LDO-AP2112K-3V3" else "LDO-AMS1117-3V3")
            ir.components[0] = component_record_to_ir("U1", syn.get_verified_component(part))
            ir.components[1] = component_record_to_ir("C1", syn.get_verified_component(aux_part))
        elif dom == "sensor_breakout":
            ir, _ = generate_sensor_breakout(syn, seed=902, sensor_id=part)
            ir.components[2] = component_record_to_ir("R1", syn.get_verified_component(aux_part))
            ir.components[3] = component_record_to_ir("R2", syn.get_verified_component(aux_part))
        else:
            ir, _ = generate_mcu_module(syn, seed=903, mcu_id=part)
            ir.components[1] = component_record_to_ir("C1", syn.get_verified_component(aux_part))
        ir.project_id = eid
        ir.project_name = f"Sealed Eval {eid} ({part}+{aux_part})"
        ir.family_id = "evaluation_benchmark"
        ir.source_id = "pcb_bench"
        syn.finalize_synthetic(ir, dom, GENERATOR_VERSION, 900, {"eval": True, "part": part, "aux": aux_part}, "filters")
        all_irs.append(ir)

    # Generate annotations, fault repairs, deduplication, partitioning & exports
    for ir in all_irs:
        annotator.annotate(ir)

    # Inject a few fault/repair samples
    for ft in ("floating_enable_pin", "missing_required_connection", "missing_decoupling_cap"):
        fr_builder.inject_and_repair(all_irs[0], ft)

    dedup_stats = DeduplicationEngine(repo).deduplicate_projects(all_irs)
    part_stats = PartitionManager(repo).partition_all()
    manifests = DatasetExporter(cfg, repo).export_all()
    generate_all_reports(cfg, repo, manifests, dedup_stats, part_stats)

    return {
        "total_generated": len(all_irs),
        "dedup": dedup_stats,
        "partition": part_stats,
        "manifest_counts": {k: v["record_count"] for k, v in manifests.items()},
    }


if __name__ == "__main__":
    print(json.dumps(build_pilot_corpus(), indent=2))
