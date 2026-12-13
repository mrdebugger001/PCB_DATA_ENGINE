"""Orchestrates EX-02 external source acquisition with license gating and checkpointing."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.ingestion.competitor_registry import (
    load_competitor_registry,
    sync_competitor_sources,
    update_competitor_import_counts,
)
from src.ingestion.license_gate import LicenseGateError
from src.ingestion.pipeline import IngestionManager
from src.source_adapters.pcbbench_qa_adapter import PcbBenchQaAdapter


def run_external_acquisition(
    config: EngineConfig,
    repo: RegistryRepository,
    source_ids: list[str] | None = None,
    resume: bool = True,
) -> dict[str, Any]:
    """Sync competitor registry and run automated acquisition for all permitted external sources."""
    config.ensure_directories()
    yaml_path = config.configs_dir / "sources" / "competitor_sources.yaml"
    entries = sync_competitor_sources(yaml_path, repo)
    mgr = IngestionManager(config, repo)

    results: list[dict[str, Any]] = []
    for entry in entries:
        if source_ids and entry.source_id not in source_ids:
            continue

        if entry.ingestion_status in {"REVIEW_REQUIRED", "REJECTED"}:
            audit_path = None
            blocked_msg = ""
            try:
                mgr.ingest(entry.source_id, resume=resume)
            except LicenseGateError as exc:
                blocked_msg = str(exc)
                if entry.source_id == "pcb_bench_qa":
                    audit_path = PcbBenchQaAdapter(config, repo).inspect_license_and_metadata().as_posix()
            results.append({
                "source_id": entry.source_id,
                "ingestion_status": entry.ingestion_status,
                "status": "BLOCKED_BY_LICENSE_GATE",
                "reason": blocked_msg,
                "audit_path": audit_path,
                "accepted_files": 0,
            })
            continue

        summary = mgr.ingest(entry.source_id, resume=resume)
        # Update YAML actual_imported_count after raw acquisition (later updated to processed record count)
        update_competitor_import_counts(
            yaml_path,
            entry.source_id,
            actual_imported_count=summary.accepted_count + summary.skipped_duplicates,
            dataset_revision=summary.source_commit,
        )
        results.append({
            "source_id": entry.source_id,
            "ingestion_status": entry.ingestion_status,
            "status": "ACQUIRED",
            "source_commit": summary.source_commit,
            "imported_files": summary.imported_count,
            "accepted_files": summary.accepted_count,
            "skipped_duplicates": summary.skipped_duplicates,
            "rejected_files": summary.rejected_count,
            "resumed_from_checkpoint": summary.resumed_from_checkpoint,
            "errors": summary.errors,
        })

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "registry_version": load_competitor_registry(yaml_path).version,
        "total_registered_sources": len(entries),
        "processed_sources": len(results),
        "results": results,
    }
    out_report = config.reports_dir / "external_acquisition_report.json"
    out_report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
