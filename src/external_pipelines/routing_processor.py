"""EX-08 processor for physical PCB routing, vision routing, and routing QA datasets.

Covers:
1. PCBench (real .kicad_pcb boards + PCB-RDL final.json + per-board attribution/license)
2. PCBWorld (BSD-3-Clause synthetic configs, real-board benchmark lists, fixture boards; excludes GPLv3 engine)
3. PCB-Bench (REVIEW_REQUIRED license audit only; isolated from training)
4. tscircuit/zero-obstacle-high-density-z01 (small stratified vision sample preserving train/test)
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.parsers.pcb_parser import parse_kicad_pcb


def process_routing_datasets(
    config: EngineConfig,
    repo: RegistryRepository,
    pcbench_board_cap: int = 300,
) -> dict[str, Any]:
    """Process PCBench, PCBWorld, PCB-Bench audit, and tscircuit into separated EX-08 directories."""
    out_routing = config.external_datasets_dir / "pcb_routing"
    out_vision = config.external_datasets_dir / "pcb_routing_vision"
    out_bench_qa = config.external_datasets_dir / "pcb_reasoning_benchmark"
    for d in (out_routing, out_vision, out_bench_qa):
        d.mkdir(parents=True, exist_ok=True)

    routing_rows: list[dict[str, Any]] = []
    pcbench_stats = {"boards_scanned": 0, "boards_parsed": 0, "errors": 0}
    pcbworld_stats = {"configs_loaded": 0, "fixtures_parsed": 0}

    # 1. PCBench
    pcbench_dir = config.external_raw_dir / "pcbench" / "repo" / "PCBs"
    if pcbench_dir.exists():
        board_dirs = sorted(p for p in pcbench_dir.iterdir() if p.is_dir())[:pcbench_board_cap]
        for bdir in board_dirs:
            pcbench_stats["boards_scanned"] += 1
            meta_file = bdir / "metadata.json"
            rdl_file = bdir / "final.json"
            pcb_file = bdir / "processed.kicad_pcb"
            if not pcb_file.exists():
                pcb_file = bdir / "raw.kicad_pcb"

            board_meta = {}
            if meta_file.exists():
                try:
                    board_meta = json.loads(meta_file.read_text(encoding="utf-8", errors="replace"))
                except Exception:
                    board_meta = {}

            rdl_summary: dict[str, Any] = {}
            if rdl_file.exists():
                try:
                    rdl_data = json.loads(rdl_file.read_text(encoding="utf-8", errors="replace"))
                    rdl_summary = {
                        "keys": sorted(rdl_data.keys()) if isinstance(rdl_data, dict) else [],
                        "net_count_rdl": len(rdl_data.get("nets", [])) if isinstance(rdl_data, dict) else 0,
                    }
                except Exception:
                    rdl_summary = {}

            parsed_pcb: dict[str, Any] | None = None
            if pcb_file.exists():
                try:
                    parsed_pcb = parse_kicad_pcb(pcb_file)
                    pcbench_stats["boards_parsed"] += 1
                except Exception:
                    pcbench_stats["errors"] += 1

            if parsed_pcb or rdl_summary:
                repo_url = str(board_meta.get("source") or "")
                fam = f"pcbench_{hashlib.sha256((repo_url or bdir.name).encode()).hexdigest()[:12]}"
                routing_rows.append({
                    "record_id": f"pcbench_{bdir.name}",
                    "board_name": bdir.name,
                    "source_id": "pcbench_routing",
                    "source_license": str(board_meta.get("licenses") or "MIT (PCBench repo) / Upstream Open Hardware"),
                    "upstream_repo": repo_url,
                    "author_org": str(board_meta.get("org") or board_meta.get("author") or ""),
                    "family_id": fam,
                    "board_width_mm": parsed_pcb.get("width_mm", 0.0) if parsed_pcb else 0.0,
                    "board_height_mm": parsed_pcb.get("height_mm", 0.0) if parsed_pcb else 0.0,
                    "layer_count": parsed_pcb.get("copper_layer_count", 0) if parsed_pcb else 0,
                    "footprint_count": len(parsed_pcb.get("footprints", [])) if parsed_pcb else 0,
                    "track_count": len(parsed_pcb.get("tracks", [])) if parsed_pcb else 0,
                    "via_count": len(parsed_pcb.get("vias", [])) if parsed_pcb else 0,
                    "net_count": len(parsed_pcb.get("nets", [])) if parsed_pcb else rdl_summary.get("net_count_rdl", 0),
                    "pcb_rdl_summary": rdl_summary,
                    "board_geometry": parsed_pcb,
                })

    # 2. PCBWorld (BSD-3-Clause specs, eval splits, fixture boards; no GPLv3 engine)
    pw_repo = config.external_raw_dir / "pcbworld" / "repo"
    if pw_repo.exists():
        for cfg_file in sorted((pw_repo / "configs").rglob("*.yaml")):
            try:
                content = yaml.safe_load(cfg_file.read_text(encoding="utf-8", errors="replace"))
                pcbworld_stats["configs_loaded"] += 1
                rel_slug = cfg_file.relative_to(pw_repo).as_posix().replace("/", "_").replace(".yaml", "")
                routing_rows.append({
                    "record_id": f"pcbworld_cfg_{rel_slug}",
                    "board_name": cfg_file.relative_to(pw_repo).as_posix(),
                    "source_id": "pcbworld_external",
                    "source_license": "BSD-3-Clause (environment/config); GPLv3 engine excluded",
                    "upstream_repo": "https://github.com/LGAI-Research/PCBWorld",
                    "family_id": f"pcbworld_{rel_slug}",
                    "config_spec": content,
                })
            except Exception:
                pass
        for pcb_fix in sorted(pw_repo.rglob("*.kicad_pcb")):
            try:
                parsed = parse_kicad_pcb(pcb_fix)
                pcbworld_stats["fixtures_parsed"] += 1
                routing_rows.append({
                    "record_id": f"pcbworld_board_{pcb_fix.stem}",
                    "board_name": pcb_fix.name,
                    "source_id": "pcbworld_external",
                    "source_license": "BSD-3-Clause (PCBWorld benchmark fixture)",
                    "upstream_repo": "https://github.com/LGAI-Research/PCBWorld",
                    "family_id": f"pcbworld_{pcb_fix.stem}",
                    "board_width_mm": parsed.get("width_mm", 0.0),
                    "board_height_mm": parsed.get("height_mm", 0.0),
                    "layer_count": parsed.get("copper_layer_count", 0),
                    "footprint_count": len(parsed.get("footprints", [])),
                    "track_count": len(parsed.get("tracks", [])),
                    "via_count": len(parsed.get("vias", [])),
                    "net_count": len(parsed.get("nets", [])),
                    "board_geometry": parsed,
                })
            except Exception:
                pass

    routing_jsonl = out_routing / "pcb_routing.jsonl"
    with routing_jsonl.open("w", encoding="utf-8") as fh:
        for r in routing_rows:
            fh.write(json.dumps(r, default=str) + "\n")

    # 3. tscircuit stratified vision sample preserving train/test split
    tsc_dir = config.external_raw_dir / "tscircuit"
    vision_rows = {"train": [], "test": []}
    for sp in ("train", "test"):
        sp_path = tsc_dir / f"{sp}_sample.jsonl"
        if sp_path.exists():
            with sp_path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        row = json.loads(line)
                        row["source_id"] = "tscircuit_z01"
                        row["license"] = "MIT"
                        vision_rows[sp].append(row)
    with (out_vision / "train_vision_sample.jsonl").open("w", encoding="utf-8") as fh:
        for r in vision_rows["train"]:
            fh.write(json.dumps(r, default=str) + "\n")
    with (out_vision / "test_vision_sample.jsonl").open("w", encoding="utf-8") as fh:
        for r in vision_rows["test"]:
            fh.write(json.dumps(r, default=str) + "\n")

    # 4. PCB-Bench license-gated audit placeholder (0 training rows imported)
    audit_src = config.external_raw_dir / "pcb_bench" / "license_audit.json"
    audit_payload = (
        json.loads(audit_src.read_text(encoding="utf-8"))
        if audit_src.exists()
        else {"source_id": "pcb_bench_qa", "ingestion_status": "REVIEW_REQUIRED", "imported_records": 0}
    )
    audit_payload["training_records_exported"] = 0
    (out_bench_qa / "pcb_bench_license_audit.json").write_text(json.dumps(audit_payload, indent=2), encoding="utf-8")

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "pcbench_stats": pcbench_stats,
        "pcbworld_stats": pcbworld_stats,
        "total_pcb_routing_records": len(routing_rows),
        "tscircuit_vision_train": len(vision_rows["train"]),
        "tscircuit_vision_test": len(vision_rows["test"]),
        "pcb_bench_status": audit_payload.get("ingestion_status", "REVIEW_REQUIRED"),
        "pcb_bench_imported_records": 0,
    }
    (out_routing / "routing_processing_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
