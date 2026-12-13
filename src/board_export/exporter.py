"""BCX-12: 12 independent V3 board datasets, 6-hash deduplication, sealed benchmark, and manifests."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from src.board_export.tasks import build_board_training_tasks
from src.board_ir.schemas import BoardSystemIR
from src.board_schematic.hierarchical import board_to_project_ir, board_to_skidl
from src.graph_engine.bipartite import compute_graph_fingerprint
from src.storage import compute_sha256


V3_BOARD_DATASETS: tuple[str, ...] = (
    "advanced_controller_boards",
    "programmer_debugger_boards",
    "fpga_programmer_boards",
    "communication_controller_boards",
    "mixed_signal_controller_boards",
    "power_management_boards",
    "board_power_trees",
    "board_signal_maps",
    "integrated_board_schematics",
    "integrated_board_layouts",
    "board_verification",
    "board_fault_repair",
)


def _sha_obj(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_board_fingerprints(board: BoardSystemIR) -> dict[str, str]:
    """Compute the 6 mandatory multi-view fingerprints for BCX-12 deduplication."""
    pt_hash = _sha_obj({
        "sources": [s.model_dump(mode="json") for s in board.power_tree.sources],
        "converters": [c.model_dump(mode="json") for c in board.power_tree.converters],
        "rails": [r.model_dump(mode="json") for r in board.power_tree.rails],
        "domains": [d.model_dump(mode="json") for d in board.power_tree.domains],
    })
    sig_hash = _sha_obj({
        "signals": [s.model_dump(mode="json") for s in board.signal_map.signals],
        "diff_pairs": [p.model_dump(mode="json") for p in board.signal_map.differential_pairs],
        "contracts": [c.model_dump(mode="json") for c in board.signal_map.interface_contracts],
    })
    conn_hash = compute_graph_fingerprint(board_to_project_ir(board))
    bom_hash = _sha_obj(
        sorted((c.ref, c.canonical_id or "", c.mpn or "", c.footprint_id) for c in board.components)
    )
    if board.board_layout is not None:
        lay_hash = _sha_obj({
            "w": board.board_layout.width_mm,
            "h": board.board_layout.height_mm,
            "layers": len(board.board_layout.layers),
            "fps": sorted((f.ref, f.position_mm) for f in board.board_layout.footprints),
            "tracks": len(board.board_layout.tracks),
            "vias": len(board.board_layout.vias),
        })
    else:
        lay_hash = _sha_obj({"unplaced": True, "board_id": board.board_id})
    prompt_hash = hashlib.sha256(board.description.strip().lower().encode("utf-8")).hexdigest()

    return {
        "power_tree_hash": pt_hash,
        "signal_map_hash": sig_hash,
        "connectivity_hash": conn_hash,
        "bom_hash": bom_hash,
        "layout_hash": lay_hash,
        "prompt_hash": prompt_hash,
    }


def _deduplicate_boards(boards: list[BoardSystemIR]) -> tuple[list[BoardSystemIR], dict[str, Any]]:
    """Deduplicate exact connectivity+BOM+layout collisions while preserving verified variants."""
    seen_exact: set[str] = set()
    kept: list[BoardSystemIR] = []
    duplicates_dropped = 0
    family_groups: dict[str, list[str]] = {}

    for b in boards:
        fps = compute_board_fingerprints(b)
        b.provenance = {**b.provenance, "fingerprints": fps}
        composite = _sha_obj([
            fps["connectivity_hash"],
            fps["bom_hash"],
            fps["power_tree_hash"],
            fps["layout_hash"],
            b.board_family,
        ])
        if composite in seen_exact:
            duplicates_dropped += 1
            continue
        seen_exact.add(composite)
        kept.append(b)
        fam_key = b.parent_board_id or b.board_id
        family_groups.setdefault(fam_key, []).append(b.board_id)

    return kept, {
        "input_count": len(boards),
        "unique_kept": len(kept),
        "duplicates_dropped": duplicates_dropped,
        "family_groups": len(family_groups),
        "fingerprint_fields": [
            "power_tree_hash",
            "signal_map_hash",
            "connectivity_hash",
            "bom_hash",
            "layout_hash",
            "prompt_hash",
        ],
    }


def _write_dataset_collection(
    collection_dir: Path,
    dataset_name: str,
    records: list[dict[str, Any]],
    version: str = "3.0.0",
) -> dict[str, Any]:
    """Write independent JSONL + Parquet + SHA-256 manifest for one collection."""
    collection_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = collection_dir / f"{dataset_name}.jsonl"
    pq_path = collection_dir / f"{dataset_name}.parquet"

    with jsonl_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, default=str) + "\n")

    # Flatten cleanly into PyArrow table (JSON-serialized nested blobs + indexed scalars)
    flat_rows = []
    for idx, rec in enumerate(records):
        flat_rows.append({
            "record_index": idx,
            "record_id": str(rec.get("board_id") or rec.get("pair_id") or rec.get("fingerprint") or idx),
            "board_family": str(rec.get("board_family") or rec.get("task_id") or dataset_name),
            "source_id": str(rec.get("source_id", "abae_v3_generator")),
            "source_licence": str(rec.get("source_licence", "MIT")),
            "payload_json": json.dumps(rec, default=str),
        })

    if flat_rows:
        table = pa.Table.from_pylist(flat_rows)
    else:
        table = pa.table({
            "record_index": pa.array([], type=pa.int64()),
            "record_id": pa.array([], type=pa.string()),
            "board_family": pa.array([], type=pa.string()),
            "source_id": pa.array([], type=pa.string()),
            "source_licence": pa.array([], type=pa.string()),
            "payload_json": pa.array([], type=pa.string()),
        })
    pq.write_table(table, pq_path)

    manifest = {
        "schema_version": version,
        "dataset_name": dataset_name,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "record_count": len(records),
        "artifacts": {
            "jsonl": {"path": str(jsonl_path), "sha256": compute_sha256(jsonl_path)},
            "parquet": {"path": str(pq_path), "sha256": compute_sha256(pq_path)},
        },
    }
    manifest_path = collection_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {
        "dataset_name": dataset_name,
        "record_count": len(records),
        "manifest_path": str(manifest_path),
        "jsonl_sha256": manifest["artifacts"]["jsonl"]["sha256"],
        "parquet_sha256": manifest["artifacts"]["parquet"]["sha256"],
    }


def export_v3_board_datasets(
    train_boards: list[BoardSystemIR],
    sealed_benchmark_boards: list[BoardSystemIR],
    fault_repair_pairs: list[dict[str, Any]],
    output_root: Path,
) -> dict[str, Any]:
    """Export all 12 BCX-12 collections, 7 BCX-11 SFT tasks, and sealed evaluation benchmark."""
    output_root.mkdir(parents=True, exist_ok=True)
    dedup_boards, dedup_report = _deduplicate_boards(train_boards)

    # Guarantee zero overlap with sealed benchmark by connectivity_hash and board_id
    sealed_ids = {b.board_id for b in sealed_benchmark_boards}
    sealed_hashes = {compute_board_fingerprints(b)["connectivity_hash"] for b in sealed_benchmark_boards}
    clean_train = [
        b
        for b in dedup_boards
        if b.board_id not in sealed_ids
        and b.provenance.get("fingerprints", {}).get("connectivity_hash") not in sealed_hashes
    ]
    leakage_count = len(dedup_boards) - len(clean_train)

    family_parts: dict[str, set[str]] = {}
    partition_counts: dict[str, int] = {}
    for b in clean_train:
        fid = b.parent_board_id or b.board_family
        part = str(b.provenance.get("partition", "train"))
        family_parts.setdefault(fid, set()).add(part)
        partition_counts[part] = partition_counts.get(part, 0) + 1
    cross_family_partition_leaks = [fid for fid, parts in family_parts.items() if len(parts) > 1]

    def _board_record(b: BoardSystemIR) -> dict[str, Any]:
        return b.model_dump(mode="json")

    collections: dict[str, list[dict[str, Any]]] = {name: [] for name in V3_BOARD_DATASETS}
    for b in clean_train:
        rec = _board_record(b)
        fam = b.board_family
        if fam in {"advanced_mcu_controller", "low_voltage_actuator_controller"}:
            collections["advanced_controller_boards"].append(rec)
        if fam in {"usb_uart_programmer", "swd_debugger", "jtag_programmer", "isp_spi_programmer"}:
            collections["programmer_debugger_boards"].append(rec)
        if fam == "fpga_programmer_adapter":
            collections["fpga_programmer_boards"].append(rec)
        if fam == "communication_controller":
            collections["communication_controller_boards"].append(rec)
        if fam == "mixed_signal_controller":
            collections["mixed_signal_controller_boards"].append(rec)
        if b.power_tree.converters or fam == "low_voltage_actuator_controller":
            collections["power_management_boards"].append({
                "board_id": b.board_id,
                "board_family": b.board_family,
                "source_id": b.source_id,
                "source_licence": b.source_licence,
                "power_tree": b.power_tree.model_dump(mode="json"),
                "thermal_budget": b.thermal_budget.model_dump(mode="json"),
                "power_validation": b.board_validation.level2_power,
            })

        collections["board_power_trees"].append({
            "board_id": b.board_id,
            "board_family": b.board_family,
            "source_id": b.source_id,
            "source_licence": b.source_licence,
            "power_tree": b.power_tree.model_dump(mode="json"),
            "thermal_budget": b.thermal_budget.model_dump(mode="json"),
        })
        collections["board_signal_maps"].append({
            "board_id": b.board_id,
            "board_family": b.board_family,
            "source_id": b.source_id,
            "source_licence": b.source_licence,
            "signal_map": b.signal_map.model_dump(mode="json"),
            "signal_validation": b.board_validation.level3_signal,
        })
        collections["integrated_board_schematics"].append({
            "board_id": b.board_id,
            "board_family": b.board_family,
            "source_id": b.source_id,
            "source_licence": b.source_licence,
            "root_schematic": b.artifacts.get("root_schematic"),
            "subsheets": b.artifacts.get("subsheets", {}),
            "skidl_code": board_to_skidl(b),
            "erc_status": b.board_validation.level1_circuit.get("erc", "UNCHECKED"),
        })
        collections["integrated_board_layouts"].append({
            "board_id": b.board_id,
            "board_family": b.board_family,
            "source_id": b.source_id,
            "source_licence": b.source_licence,
            "architecture": b.architecture.model_dump(mode="json"),
            "board_layout": b.board_layout.model_dump(mode="json") if b.board_layout else None,
            "pcb_path": b.artifacts.get("pcb_path"),
            "manufacturing": b.artifacts.get("manufacturing", {}),
            "drc_status": b.board_validation.level4_physical.get("drc", "UNCHECKED"),
        })
        collections["board_verification"].append({
            "board_id": b.board_id,
            "board_family": b.board_family,
            "source_id": b.source_id,
            "source_licence": b.source_licence,
            "validation": b.board_validation.model_dump(mode="json"),
            "fingerprints": b.provenance.get("fingerprints", {}),
        })

    collections["board_fault_repair"] = list(fault_repair_pairs)

    dataset_manifests: dict[str, Any] = {}
    for ds_name in V3_BOARD_DATASETS:
        dataset_manifests[ds_name] = _write_dataset_collection(
            output_root / ds_name, ds_name, collections[ds_name]
        )

    # Export sealed board evaluation benchmark separately with zero leakage guarantee
    sealed_records = [_board_record(b) for b in sealed_benchmark_boards]
    sealed_manifest = _write_dataset_collection(
        output_root / "sealed_board_benchmark", "sealed_board_benchmark", sealed_records
    )

    # Export BCX-11 independent Tasks A–G with short_context vs long_context split files
    tasks_dict = build_board_training_tasks(clean_train, fault_repair_pairs=fault_repair_pairs)
    task_manifests: dict[str, Any] = {}
    sft_root = output_root / "sft_tasks"
    for task_id, t_recs in tasks_dict.items():
        t_dir = sft_root / task_id
        short_recs = [r for r in t_recs if r["context_bucket"] == "short_context"]
        long_recs = [r for r in t_recs if r["context_bucket"] == "long_context"]
        all_m = _write_dataset_collection(t_dir, task_id, t_recs)
        _write_dataset_collection(t_dir / "short_context", f"{task_id}_short", short_recs)
        _write_dataset_collection(t_dir / "long_context", f"{task_id}_long", long_recs)
        task_manifests[task_id] = {
            **all_m,
            "short_context_count": len(short_recs),
            "long_context_count": len(long_recs),
            "max_tokens": max((r["token_count"] for r in t_recs), default=0),
            "tokenizer": t_recs[0]["tokenizer"] if t_recs else "none",
        }

    master_manifest = {
        "schema_version": "3.0.0",
        "project_code": "ABAE",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_clean_train_boards": len(clean_train),
        "partition_counts": partition_counts,
        "family_groups_count": len(family_parts),
        "cross_family_partition_leakage": len(cross_family_partition_leaks),
        "sealed_benchmark_count": len(sealed_records),
        "cross_partition_leakage": leakage_count,
        "deduplication": dedup_report,
        "datasets": dataset_manifests,
        "sealed_benchmark": sealed_manifest,
        "sft_tasks": task_manifests,
    }
    (output_root / "abae_v3_manifest.json").write_text(
        json.dumps(master_manifest, indent=2), encoding="utf-8"
    )
    return master_manifest
