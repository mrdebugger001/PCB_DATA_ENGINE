"""End-to-end V2 External Dataset Integration & Expansion runner (EX-01..EX-10).

CPU-only, streaming/batched for 16 GB RAM, resumable across interruptions.
Does NOT launch any LLM training automatically.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from database.models.base import get_session_factory, init_db
from database.repositories.registry_repo import RegistryRepository
from src.component_registry.registry import ComponentRegistryService
from src.config import EngineConfig
from src.deduplication.cross_source import CrossSourceDeduplicator
from src.external_pipelines.abijah_processor import process_abijah_dataset
from src.external_pipelines.acquisition_runner import run_external_acquisition
from src.external_pipelines.core_sync import enrich_component_database, sync_verified_external_to_core_datasets
from src.external_pipelines.external_exporter import ExternalDatasetExporter
from src.external_pipelines.openschematics_processor import process_open_schematics_selective
from src.external_pipelines.pcb_schemagen_processor import process_pcb_schemagen_benchmarks
from src.external_pipelines.routing_processor import process_routing_datasets
from src.external_pipelines.schgen_processor import process_schgen_dataset
from src.external_pipelines.si7li_processor import process_si7li_analog
from src.ingestion.competitor_registry import update_competitor_import_counts


def run_all(
    skidl_target_count: int = 6500,
    max_seq_tokens: int = 1536,
    skip_acquisition: bool = False,
) -> dict[str, Any]:
    t0 = time.time()
    cfg = EngineConfig()
    cfg.ensure_directories()
    eng = init_db(cfg.database_url)
    sess = get_session_factory(eng)()
    repo = RegistryRepository(sess)
    repo.sync_sources_from_registry(cfg.load_source_registry())
    ComponentRegistryService(repo).seed_golden_library()

    results: dict[str, Any] = {}
    yaml_path = cfg.configs_dir / "sources" / "competitor_sources.yaml"

    if not skip_acquisition:
        results["acquisition"] = run_external_acquisition(cfg, repo, resume=True)

    results["component_enrichment"] = enrich_component_database(cfg, repo)
    results["abijah"] = process_abijah_dataset(
        cfg, repo, sandbox_target_count=skidl_target_count, max_seq_tokens=max_seq_tokens
    )
    results["schgen"] = process_schgen_dataset(cfg, repo, max_seq_tokens=max_seq_tokens)
    results["open_schematics"] = process_open_schematics_selective(cfg, repo)
    results["pcb_schemagen"] = process_pcb_schemagen_benchmarks(cfg, repo)
    results["si7li"] = process_si7li_analog(cfg, repo)
    results["routing"] = process_routing_datasets(cfg, repo)
    results["cross_source_dedup"] = CrossSourceDeduplicator(cfg, repo).run()
    results["external_exports"] = ExternalDatasetExporter(cfg, repo).export_all(max_seq_len=max_seq_tokens)
    results["core_sync"] = sync_verified_external_to_core_datasets(cfg, repo)

    # Update YAML actual_imported_count with verified/imported counts per source
    ab_counts = results["abijah"]["counts"]
    update_competitor_import_counts(yaml_path, "abijah_netlist_sft", ab_counts["quality_A"] + ab_counts["quality_B"])
    update_competitor_import_counts(yaml_path, "schgen", results["schgen"]["stats"]["accepted_count"])
    update_competitor_import_counts(yaml_path, "open_schematics_external", results["open_schematics"]["stats"]["accepted_projects"])
    update_competitor_import_counts(yaml_path, "pcb_schemagen_v2", results["pcb_schemagen"]["total_benchmark_tasks"])
    update_competitor_import_counts(yaml_path, "si7li_analog", results["si7li"]["stats"]["parsed_ok"])
    update_competitor_import_counts(yaml_path, "pcbench_routing", results["routing"]["pcbench_stats"]["boards_parsed"])
    update_competitor_import_counts(yaml_path, "pcbworld_external", results["routing"]["pcbworld_stats"]["configs_loaded"] + results["routing"]["pcbworld_stats"]["fixtures_parsed"])
    update_competitor_import_counts(yaml_path, "tscircuit_z01", results["routing"]["tscircuit_vision_train"] + results["routing"]["tscircuit_vision_test"])

    results["elapsed_seconds"] = round(time.time() - t0, 2)
    (cfg.reports_dir / "external_expansion_summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


def run_post_process(max_seq_tokens: int = 1536) -> dict[str, Any]:
    """Run EX-09 deduplication, EX-10 external exports, and core dataset synchronization."""
    t0 = time.time()
    cfg = EngineConfig()
    cfg.ensure_directories()
    eng = init_db(cfg.database_url)
    sess = get_session_factory(eng)()
    repo = RegistryRepository(sess)
    repo.sync_sources_from_registry(cfg.load_source_registry())

    dedup = CrossSourceDeduplicator(cfg, repo).run()
    exports = ExternalDatasetExporter(cfg, repo).export_all(max_seq_len=max_seq_tokens)
    core_sync = sync_verified_external_to_core_datasets(cfg, repo)
    results = {
        "cross_source_dedup": dedup,
        "external_exports": exports,
        "core_sync": core_sync,
        "elapsed_seconds": round(time.time() - t0, 2),
    }
    (cfg.reports_dir / "post_process_summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--skidl-target", type=int, default=6500)
    p.add_argument("--max-seq-len", type=int, default=1536)
    p.add_argument("--skip-acquisition", action="store_true")
    p.add_argument("--post-process-only", action="store_true")
    args = p.parse_args()
    if args.post_process_only:
        out = run_post_process(max_seq_tokens=args.max_seq_len)
    else:
        out = run_all(skidl_target_count=args.skidl_target, max_seq_tokens=args.max_seq_len, skip_acquisition=args.skip_acquisition)
    print(json.dumps(out, indent=2))
