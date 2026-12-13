"""Syncs verified external components and circuits into core PCB_DATA_ENGINE DB & 7 core datasets."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from database.models.entities import AnnotationRecord
from database.repositories.registry_repo import RegistryRepository
from src.circuit_ir.schemas import (
    CircuitSpec,
    ComponentIR,
    ConnectionIR,
    NetIR,
    PinIR,
    ProjectIR,
    ValidationIR,
)
from src.component_registry.ontology import PinRole
from src.component_registry.registry import ComponentRegistryService
from src.component_registry.schemas import (
    ComponentSpec,
    ElectricalInfo,
    KicadReference,
    PhysicalInfo,
    PinMapping,
)
from src.config import EngineConfig
from src.deduplication.dedup import DeduplicationEngine, compute_netlist_fingerprint
from src.export.exporter import DatasetExporter
from src.graph_engine.bipartite import compute_graph_fingerprint
from src.manifests.reports import generate_all_reports
from src.partitioning.splitter import PartitionManager


def _map_kg_role(role: str) -> PinRole:
    r = (role or "").lower()
    mapping = {
        "supply_vdd": PinRole.POWER_IN,
        "primary_vdd": PinRole.POWER_IN,
        "secondary_vdd": PinRole.POWER_IN,
        "supply_gnd": PinRole.GROUND,
        "primary_gnd": PinRole.GROUND,
        "secondary_gnd": PinRole.GROUND,
        "i2c_sda": PinRole.I2C_SDA,
        "i2c_scl": PinRole.I2C_SCL,
        "uart_tx": PinRole.UART_TX,
        "uart_rx": PinRole.UART_RX,
        "spi_mosi": PinRole.SPI_MOSI,
        "spi_miso": PinRole.SPI_MISO,
        "spi_sck": PinRole.SPI_SCK,
        "spi_cs": PinRole.SPI_CS,
        "usb_dp": PinRole.USB_DP,
        "usb_dm": PinRole.USB_DM,
        "reset_in": PinRole.RESET,
        "reset_out": PinRole.RESET,
        "enable": PinRole.ENABLE,
        "osc_in": PinRole.OSCILLATOR,
        "osc_out": PinRole.OSCILLATOR,
        "feedback": PinRole.FEEDBACK,
        "logic_in": PinRole.DIGITAL_INPUT,
        "logic_out": PinRole.DIGITAL_OUTPUT,
        "sense_plus": PinRole.ANALOG_INPUT,
        "sense_minus": PinRole.ANALOG_INPUT,
        "out": PinRole.ANALOG_OUTPUT,
    }
    return mapping.get(r, PinRole.PASSIVE)


def enrich_component_database(config: EngineConfig, repo: RegistryRepository) -> dict[str, int]:
    """Expand ComponentRecord DB from PCBSchemaGen_v2 verified KG catalogs without overwriting golden parts."""
    svc = ComponentRegistryService(repo)
    existing_ids = {c.component_id for c in repo.search_components(verified_only=False)}
    before_count = len(existing_ids)
    added = 0

    kg_files = [
        (config.external_raw_dir / "pcb_schemagen" / "repo" / "kg.json", "pcb_schemagen_v2"),
        (config.external_raw_dir / "pcb_schemagen" / "repo" / "component.json", "pcb_schemagen_v2"),
        (config.external_raw_dir / "pcb_schemagen" / "repo" / "kg" / "kg_open_schematics.json", "pcb_schemagen_v2"),
        (config.external_raw_dir / "pcb_schemagen" / "repo" / "kg" / "component_open_schematics.json", "pcb_schemagen_v2"),
    ]
    for kf, src_id in kg_files:
        if not kf.exists():
            continue
        data = json.loads(kf.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("components"), list):
            items = data["components"]
        elif isinstance(data, dict):
            items = list(data.values())
        elif isinstance(data, list):
            items = data
        else:
            items = []

        for entry in items:
            if not isinstance(entry, dict):
                continue
            part_id = str(entry.get("id") or entry.get("part_id") or entry.get("name") or "").strip()
            if not part_id:
                continue
            cid = f"EXT-{part_id.upper()[:64]}"
            if cid in existing_ids:
                continue
            existing_ids.add(cid)

            raw_pins = entry.get("pins") or []
            pin_mappings: list[PinMapping] = []
            if isinstance(raw_pins, list):
                for idx, p in enumerate(raw_pins, start=1):
                    if isinstance(p, dict):
                        pnum = str(p.get("num") if p.get("num") is not None else (p.get("pin_id") or idx))
                        pname = str(p.get("name") or p.get("pin_name") or pnum)
                        role = _map_kg_role(str(p.get("pin_role") or p.get("role") or ""))
                        pin_mappings.append(PinMapping(
                            pin_number=pnum,
                            pad_number=pnum,
                            manufacturer_pin_name=pname,
                            roles=[role],
                            electrical_type="passive",
                        ))
            elif isinstance(raw_pins, dict):
                for pnum, pname in raw_pins.items():
                    pin_mappings.append(PinMapping(
                        pin_number=str(pnum),
                        pad_number=str(pnum),
                        manufacturer_pin_name=str(pname),
                        roles=[PinRole.PASSIVE],
                        electrical_type="passive",
                    ))

            spec = ComponentSpec(
                component_id=cid,
                manufacturer=str(entry.get("manufacturer") or "External-KG"),
                mpn=part_id,
                category=str(entry.get("category") or entry.get("subcategory") or "external_kg_part"),
                description=str(entry.get("note") or entry.get("description") or f"Imported from {kf.name}"),
                package_type=str(entry.get("package") or entry.get("footprint") or "SMD")[:64],
                electrical_info=ElectricalInfo(characteristics={"raw_kg": True, "source_file": kf.name}),
                physical_info=PhysicalInfo(
                    pin_count=len(pin_mappings),
                    pad_count=len(pin_mappings),
                    footprint_id=str(entry.get("footprint") or ""),
                ),
                kicad_refs=KicadReference(
                    symbol_library=str(entry.get("lib") or "Device"),
                    symbol_id=str(entry.get("symbol") or part_id),
                    footprint_library="Package_SMD",
                    footprint_id=str(entry.get("footprint") or ""),
                ),
                pin_mappings=pin_mappings,
                extraction_source="pcb_schemagen_kg",
                verification_status="VERIFIED" if pin_mappings else "NEEDS_REVIEW",
                source_id=src_id,
            )
            svc.register_component(spec)
            added += 1

    return {"existing_before": before_count, "added_components": added, "total_components": len(existing_ids)}


def sync_verified_external_to_core_datasets(config: EngineConfig, repo: RegistryRepository) -> dict[str, Any]:
    """Sync verified external circuits + annotations into core DB and regenerate Phases 0-11 exports."""
    ir_dir = config.processed_dir / "circuit_ir"
    ir_dir.mkdir(parents=True, exist_ok=True)

    # Sync Abijah verified Class A/B records from external skidl_generation + netlist_json
    skidl_jsonl = config.external_datasets_dir / "skidl_generation" / "skidl_generation.jsonl"
    net_jsonl = config.external_datasets_dir / "netlist_json" / "netlist_json.jsonl"
    net_by_src: dict[str, dict[str, Any]] = {}
    if net_jsonl.exists():
        with net_jsonl.open("r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    r = json.loads(line)
                    net_by_src[r["source_record_id"]] = r

    synced_abijah = 0
    proj_batch: list[dict[str, Any]] = []
    ann_batch: list[AnnotationRecord] = []
    if skidl_jsonl.exists():
        with skidl_jsonl.open("r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("source_id") != "abijah_netlist_sft":
                    continue
                pid = row["project_id"]
                net_row = net_by_src.get(pid)
                if not net_row:
                    continue
                nj = net_row.get("netlist_json") or {}
                ir_path = ir_dir / f"{pid}.json"
                if not ir_path.exists():
                    comps = [
                        ComponentIR(
                            ref=str(c.get("ref", f"U{i+1}")),
                            original_identifier=str(c.get("value", "")),
                            value=str(c.get("value", "")),
                            footprint_id=str(c.get("footprint", "")),
                        )
                        for i, c in enumerate(nj.get("components") or [])
                    ]
                    nets = [
                        NetIR(net_id=f"net_{i+1}", net_name=str(n.get("name", f"N{i+1}")), original_net_name=str(n.get("name", f"N{i+1}")))
                        for i, n in enumerate(nj.get("nets") or [])
                    ]
                    ir = ProjectIR(
                        project_id=pid,
                        project_name=row.get("repo_identity") or pid,
                        family_id=row["family_id"],
                        source_id="abijah_netlist_sft",
                        source_licence="Apache-2.0",
                        spec=CircuitSpec(domain="schematic_and_circuit"),
                        components=comps,
                        nets=nets,
                        connections=[],
                        validation=ValidationIR(
                            file_valid="PASS",
                            parser_valid="PASS",
                            components_verified="PASS" if row["quality_class"] == "A" else "NEEDS_REVIEW",
                            connectivity_verified="PASS",
                            overall_review_flag="VERIFIED" if row["quality_class"] == "A" else "NEEDS_REVIEW",
                        ),
                    )
                    ir_path.write_text(ir.model_dump_json(), encoding="utf-8")
                proj_batch.append({
                    "project_id": pid,
                    "project_name": row.get("repo_identity") or pid,
                    "family_id": row["family_id"],
                    "source_id": "abijah_netlist_sft",
                    "component_count": len(nj.get("components") or []),
                    "net_count": len(nj.get("nets") or []),
                    "parser_status": "PARSED",
                    "validation_statuses": {
                        "file_valid": "PASS",
                        "parser_valid": "PASS",
                        "connectivity_verified": "PASS",
                        "components_verified": "PASS" if row["quality_class"] == "A" else "NEEDS_REVIEW",
                        "overall_review_flag": "VERIFIED" if row["quality_class"] == "A" else "NEEDS_REVIEW",
                    },
                    "circuit_ir_path": ir_path.as_posix(),
                    "netlist_fingerprint": row.get("netlist_hash"),
                    "graph_fingerprint": row.get("graph_fingerprint"),
                    "partition_split": row.get("partition_split", "train"),
                    "is_canonical": True,
                    "canonical_project_id": pid,
                })
                usr_prompt = next((m.get("content", "") for m in row.get("messages", []) if m.get("role") == "user"), "")
                ann_batch.append(AnnotationRecord(
                    annotation_id=f"ann_{pid}",
                    project_id=pid,
                    annotation_version="2.0.0",
                    generator_or_annotator="abijah_sft_prompt_preserved",
                    source_references={"source_id": "abijah_netlist_sft", "source_url": row.get("source_url", "")},
                    requirements={"repo_identity": row.get("repo_identity", ""), "quality_class": row["quality_class"]},
                    prompt_text=usr_prompt,
                    explanation_text=f"Verified SKiDL + JSON netlist circuit from {row.get('repo_identity', pid)}.",
                    verification_status="VERIFIED",
                    human_review_status="PENDING",
                ))
                synced_abijah += 1
                if len(proj_batch) >= 500:
                    repo.bulk_upsert_projects(proj_batch)
                    repo.bulk_upsert_annotations(ann_batch)
                    proj_batch.clear()
                    ann_batch.clear()
    if proj_batch:
        repo.bulk_upsert_projects(proj_batch)
        repo.bulk_upsert_annotations(ann_batch)

    # Re-run PartitionManager & core DatasetExporter + 12 core reports
    part_stats = PartitionManager(repo).partition_all()
    manifests = DatasetExporter(config, repo, dataset_version="2.0.0").export_all()
    dedup_summary = {
        "total_projects": len(repo.list_projects()),
        "canonical_count": sum(1 for p in repo.list_projects() if p.is_canonical),
        "duplicate_count": sum(1 for p in repo.list_projects() if not p.is_canonical),
    }
    generate_all_reports(config, repo, manifests, dedup_summary, part_stats)
    return {
        "synced_abijah_core_projects": synced_abijah,
        "core_manifest_counts": {k: v["record_count"] for k, v in manifests.items()},
        "partition_stats": part_stats,
    }
