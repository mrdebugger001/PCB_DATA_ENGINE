"""EX-04 processor for microsoft/SchGen_dataset (8,420 schematic API examples).

Streams SchGen_dataset.jsonl line-by-line, preserves original Python-to-KiCad
target format (never rewrites into SKiDL), runs all 9 EX-04 validation checks,
and stores verified records for data/datasets/external/schematic_api_generation/.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.external_pipelines.kicad_symbol_catalog import KicadSymbolCatalog
from src.external_pipelines.schgen_runtime import execute_schgen_in_memory
from src.external_pipelines.skidl_sandbox import extract_python_code
from src.validation.kicad_cli import KicadCliRunner


def _estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 3)


def _schgen_connectivity_hash(symbols: list[dict[str, Any]], connections: list[tuple[str, str, str, str]]) -> str:
    syms = sorted(f"{s['reference']}:{s['symbol_lib']}:{s['symbol_name']}:{s['value']}" for s in symbols)
    conns = sorted(f"{a}.{pa}->{b}.{pb}" for a, pa, b, pb in connections)
    return hashlib.sha256(json.dumps({"symbols": syms, "connections": conns}).encode("utf-8")).hexdigest()


def process_schgen_dataset(
    config: EngineConfig,
    repo: RegistryRepository,
    max_seq_tokens: int = 1536,
    erc_sample_cap: int = 50,
) -> dict[str, Any]:
    """Stream and validate microsoft/SchGen_dataset preserving its native KiCad API schema."""
    jsonl_path = config.external_raw_dir / "schgen" / "SchGen_dataset.jsonl"
    if not jsonl_path.exists():
        raise FileNotFoundError(f"SchGen JSONL not found: {jsonl_path}")

    catalog = KicadSymbolCatalog(
        Path(config.kicad_symbol_dir),
        Path(config.kicad_footprint_dir),
        cache_path=config.staging_dir / "kicad10_symbol_catalog.json",
    )
    kicad_cli = KicadCliRunner(config.kicad_cli_path)

    out_proc = config.processed_dir / "external" / "schgen"
    out_proc.mkdir(parents=True, exist_ok=True)
    sch_art_dir = out_proc / "generated_kicad_sch"
    sch_art_dir.mkdir(parents=True, exist_ok=True)

    accepted_path = out_proc / "schgen_verified.jsonl"
    rejected_path = out_proc / "schgen_rejected.jsonl"

    stats = {
        "total_rows": 0,
        "syntax_ok": 0,
        "api_executed_ok": 0,
        "kiutils_valid": 0,
        "spatial_clean": 0,
        "accepted_count": 0,
        "rejected_count": 0,
        "unique_count": 0,
        "duplicate_count": 0,
        "fits_rtx4060_seq": 0,
        "long_context_count": 0,
        "erc_sampled": 0,
        "erc_passed": 0,
    }

    seen_hashes: set[str] = set()
    with (
        jsonl_path.open("r", encoding="utf-8") as in_fh,
        accepted_path.open("w", encoding="utf-8") as acc_fh,
        rejected_path.open("w", encoding="utf-8") as rej_fh,
    ):
        for idx, line in enumerate(in_fh, start=1):
            line = line.strip()
            if not line:
                continue
            stats["total_rows"] += 1
            row = json.loads(line)
            messages = row.get("messages") or []
            meta = row.get("meta") or {}

            sys_msg = next((m.get("content", "") for m in messages if m.get("role") == "system"), "")
            usr_msg = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
            ast_msg = next((m.get("content", "") for m in messages if m.get("role") == "assistant"), "")
            code = extract_python_code(ast_msg or "")

            rec_id = f"schgen_{idx:05d}"
            # Generate .kicad_sch to disk for a bounded sample so KiCad ERC can inspect them too
            sch_out = (sch_art_dir / f"{rec_id}.kicad_sch") if stats["erc_sampled"] < erc_sample_cap else None
            res = execute_schgen_in_memory(code, catalog, sch_out_path=sch_out)

            if res.get("ast_info", {}).get("syntax_ok"):
                stats["syntax_ok"] += 1

            if not res.get("valid"):
                stats["rejected_count"] += 1
                rej_fh.write(json.dumps({"record_id": rec_id, "meta": meta, "error": res.get("error", "invalid")}) + "\n")
                continue

            stats["api_executed_ok"] += 1
            if res.get("kiutils_valid"):
                stats["kiutils_valid"] += 1
            if not res.get("spatial_violations"):
                stats["spatial_clean"] += 1

            erc_status = "UNCHECKED"
            if sch_out is not None and sch_out.exists() and kicad_cli.is_available():
                stats["erc_sampled"] += 1
                erc_rep = kicad_cli.run_erc(sch_out, out_proc / "erc_reports" / f"{rec_id}_erc.json")
                erc_status = erc_rep.get("status", "UNCHECKED")
                if erc_status == "PASS":
                    stats["erc_passed"] += 1

            conn_hash = _schgen_connectivity_hash(res["symbols"], res["connections"])
            is_dup = conn_hash in seen_hashes
            seen_hashes.add(conn_hash)
            if is_dup:
                stats["duplicate_count"] += 1
            else:
                stats["unique_count"] += 1

            module_id = str(meta.get("module") or "unknown_module")
            schematic_id = str(meta.get("schematic") or rec_id)
            family_id = f"schgen_mod_{hashlib.sha256(module_id.encode()).hexdigest()[:12]}"
            prompt_hash = hashlib.sha256(" ".join((usr_msg or "").lower().split()).encode("utf-8")).hexdigest()
            approx_tok = _estimate_tokens(f"{sys_msg}\n{usr_msg}\n{code}")
            fits_seq = approx_tok <= max_seq_tokens
            if fits_seq:
                stats["fits_rtx4060_seq"] += 1
            else:
                stats["long_context_count"] += 1

            stats["accepted_count"] += 1
            out_rec = {
                "record_id": rec_id,
                "source_id": "schgen",
                "source_license": "MIT",
                "family_id": family_id,
                "module_id": module_id,
                "schematic_id": schematic_id,
                "meta": meta,
                "netlist_hash": conn_hash,
                "prompt_hash": prompt_hash,
                "is_duplicate": is_dup,
                "symbol_count": res["symbol_count"],
                "label_count": res["label_count"],
                "connection_count": res["connection_count"],
                "lib_resolution_ratio": res["lib_resolution_ratio"],
                "spatial_violations": res["spatial_violations"],
                "kiutils_valid": res["kiutils_valid"],
                "erc_status": erc_status,
                "approx_tokens": approx_tok,
                "fits_rtx4060_seq": fits_seq,
                "messages": [
                    {"role": "system", "content": sys_msg},
                    {"role": "user", "content": usr_msg},
                    {"role": "assistant", "content": code},
                ],
                "target_format": "kicad_schematic_python_api",
            }
            acc_fh.write(json.dumps(out_rec, default=str) + "\n")

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_id": "schgen",
        "stats": stats,
        "outputs": {
            "verified_jsonl": accepted_path.as_posix(),
            "rejected_jsonl": rejected_path.as_posix(),
        },
    }
    (out_proc / "schgen_processing_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
