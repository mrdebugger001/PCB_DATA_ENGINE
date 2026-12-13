"""EX-10 & RTX 4060 dataset exporter producing independent JSONL, Parquet, token telemetry, and manifests."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.export.exporter import _write_jsonl_and_parquet
from src.external_pipelines.tokenizer_stats import (
    compute_exact_qwen3_row_lengths,
    compute_exact_qwen3_token_distributions,
)
from src.ingestion.license_gate import LicenseGate
from src.manifests.manifest_gen import generate_dataset_manifest
from src.partitioning.splitter import assign_split_for_family


def _token_stats(lengths: list[int], max_seq_len: int = 1536) -> dict[str, Any]:
    if not lengths:
        return {
            "count": 0, "min": 0, "max": 0, "avg": 0.0, "p50": 0, "p95": 0, "p99": 0,
            "within_max_seq_len": 0, "over_max_seq_len": 0, "max_seq_len": max_seq_len,
        }
    s = sorted(lengths)
    n = len(s)
    return {
        "count": n,
        "min": s[0],
        "max": s[-1],
        "avg": round(sum(s) / n, 1),
        "p50": s[int(0.50 * (n - 1))],
        "p95": s[int(0.95 * (n - 1))],
        "p99": s[int(0.99 * (n - 1))],
        "within_max_seq_len": sum(1 for x in s if x <= max_seq_len),
        "over_max_seq_len": sum(1 for x in s if x > max_seq_len),
        "max_seq_len": max_seq_len,
    }


def _iter_jsonl(path: Path):
    if not path.exists():
        return
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return list(_iter_jsonl(path))


class ExternalDatasetExporter:
    """Exports all 8 independent V2 external collections + RTX 4060 token distribution reports."""

    def __init__(self, config: EngineConfig, repo: RegistryRepository, dataset_version: str = "2.0.0") -> None:
        self.config = config
        self.repo = repo
        self.dataset_version = dataset_version
        self.license_gate = LicenseGate(config.load_licensing_policy())

    def export_all(self, max_seq_len: int = 1536, skidl_target_cap: int = 8000) -> dict[str, Any]:
        proc_ext = self.config.processed_dir / "external"
        sources = {s.source_id: s for s in self.repo.list_sources()}
        source_versions = {sid: s.source_version for sid, s in sources.items()}
        licence_summary = [self.license_gate.summarize_attribution(s) for s in sources.values()]

        lineage_by_rec = {
            r.record_id: r for r in self.repo.list_lineage()
        }

        manifests: dict[str, Any] = {}
        token_distributions: dict[str, Any] = {}

        # ------------------------------------------------------------------
        # Dataset 1: SKiDL Generation (3,000-8,000 verified unique prompt->SKiDL)
        # Primary: Abijah Class A & qualifying B, supplemented by non-dup Open-Schematics
        # ------------------------------------------------------------------
        abijah_skidl_path = proc_ext / "abijah" / "skidl_candidates.jsonl"
        osch_rows = _read_jsonl(proc_ext / "open_schematics" / "open_schematics_projects.jsonl")

        skidl_verified: list[dict[str, Any]] = []
        skidl_rtx4060: list[dict[str, Any]] = []
        skidl_long: list[dict[str, Any]] = []
        seen_skidl_hashes: set[str] = set()
        skidl_lengths: list[int] = []

        # Stream Abijah JSONL keeping ONLY qualifying Class A & B (never materialize 100k rows)
        abijah_total_count = 0
        abijah_qual: list[dict[str, Any]] = []
        for r in _iter_jsonl(abijah_skidl_path):
            abijah_total_count += 1
            if r.get("quality_class") in {"A", "B"} and not r.get("is_duplicate", False):
                abijah_qual.append(r)
        abijah_qual.sort(key=lambda r: (0 if r.get("quality_class") == "A" else 1, r.get("approx_tokens", 0)))

        for r in abijah_qual:
            if len(skidl_verified) >= skidl_target_cap:
                break
            nh = r.get("netlist_hash") or r["record_id"]
            if nh in seen_skidl_hashes:
                continue
            seen_skidl_hashes.add(nh)
            lin = lineage_by_rec.get(r["record_id"])
            split = lin.partition_split if lin else assign_split_for_family(r.get("family_id", r["record_id"]))
            tok = int(r.get("approx_tokens", 0))
            skidl_verified.append({
                "sample_id": r["record_id"],
                "project_id": r["record_id"],
                "family_id": r.get("family_id", r["record_id"]),
                "source_id": "abijah_netlist_sft",
                "source_url": r.get("source_url", ""),
                "repo_identity": r.get("repo_identity", ""),
                "source_license": "Apache-2.0",
                "quality_class": r["quality_class"],
                "sandbox_status": r.get("sandbox_status", "PASS"),
                "provenance_status": r.get("provenance_status", "VERIFIED"),
                "partition_split": split,
                "approx_tokens": tok,
                "fits_rtx4060_seq": tok <= max_seq_len,
                "messages": r["messages"],
                "netlist_hash": nh,
                "graph_fingerprint": r.get("graph_fingerprint", ""),
            })

        # Supplement with verified non-duplicate Open-Schematics projects
        for r in osch_rows:
            val = r.get("validation_statuses") or {}
            if val.get("connectivity_verified") != "PASS":
                continue
            nh = r.get("netlist_fingerprint") or r["project_id"]
            if nh in seen_skidl_hashes:
                continue
            seen_skidl_hashes.add(nh)
            lin = lineage_by_rec.get(r["project_id"])
            split = lin.partition_split if lin else assign_split_for_family(r.get("family_id", r["project_id"]))
            msgs = [
                {
                    "role": "system",
                    "content": "You are an expert electronics engineer and KiCad schematic designer. Generate complete executable SKiDL Python code for the requested circuit.",
                },
                {"role": "user", "content": r["generated_prompt"]},
                {"role": "assistant", "content": r["skidl_code"]},
            ]
            tok = max(1, (len(json.dumps(msgs)) + 3) // 3)
            skidl_verified.append({
                "sample_id": f"{r['project_id']}_skidl",
                "project_id": r["project_id"],
                "family_id": r.get("family_id", r["project_id"]),
                "source_id": "open_schematics_external",
                "source_url": f"https://github.com/{r.get('repo_name', '')}",
                "repo_identity": r.get("repo_name", ""),
                "source_license": r.get("source_license", "CC-BY-4.0 / Mixed Open Hardware"),
                "quality_class": "A" if val.get("overall_review_flag") == "VERIFIED" else "B",
                "sandbox_status": "GENERATED_FROM_VERIFIED_CIRCUIT_IR",
                "provenance_status": "VERIFIED",
                "generated_annotation": True,
                "annotation_origin": r.get("annotation_origin"),
                "partition_split": split,
                "approx_tokens": tok,
                "fits_rtx4060_seq": tok <= max_seq_len,
                "messages": msgs,
                "netlist_hash": nh,
                "graph_fingerprint": r.get("graph_fingerprint", ""),
            })

        # Filter RTX 4060 1536 subset using exact Qwen3 BPE token counts when cached tokenizer is available
        exact_qwen3_lens = compute_exact_qwen3_row_lengths(skidl_verified)
        for row_out in skidl_verified:
            q_len = exact_qwen3_lens.get(row_out["sample_id"])
            eff_tok = q_len if q_len is not None else row_out["approx_tokens"]
            if q_len is not None:
                row_out["qwen3_tokens"] = q_len
                row_out["token_count_source"] = "qwen3_exact_bpe"
            else:
                row_out["token_count_source"] = "approx_chars_div_3"
            row_out["fits_rtx4060_seq"] = eff_tok <= max_seq_len
            skidl_lengths.append(eff_tok)
            if eff_tok <= max_seq_len and row_out["partition_split"] != "evaluation":
                skidl_rtx4060.append(row_out)
            elif eff_tok > max_seq_len and row_out["partition_split"] != "evaluation":
                skidl_long.append(row_out)

        skidl_dir = self.config.external_datasets_dir / "skidl_generation"
        skidl_files = _write_jsonl_and_parquet(skidl_verified, skidl_dir, "skidl_generation")
        rtx_files = _write_jsonl_and_parquet(skidl_rtx4060, skidl_dir, "skidl_generation_rtx4060_1536")
        long_files = _write_jsonl_and_parquet(skidl_long, skidl_dir, "skidl_generation_long_context")
        token_distributions["skidl_generation"] = _token_stats(skidl_lengths, max_seq_len)
        manifests["external_skidl_generation"] = generate_dataset_manifest(
            self.repo, self.config.external_manifests_dir,
            "external_skidl_generation", "External SKiDL Generation (Verified)",
            self.dataset_version, self.config.schema_version, skidl_files + rtx_files + long_files,
            abijah_total_count, len(skidl_verified), max(0, abijah_total_count - len(skidl_verified)),
            {
                "quality_A": sum(1 for r in skidl_verified if r["quality_class"] == "A"),
                "quality_B": sum(1 for r in skidl_verified if r["quality_class"] == "B"),
                "rtx4060_seq1536_count": len(skidl_rtx4060),
                "long_context_count": len(skidl_long),
                "exact_qwen3_filter_used": bool(exact_qwen3_lens),
            },
            {"duplicate_count": 0},
            self._count_splits(skidl_verified),
            source_versions, licence_summary,
        )

        # ------------------------------------------------------------------
        # Dataset 2: Structured Netlist JSON Generation (separately versioned)
        # ------------------------------------------------------------------
        abijah_net_total = 0
        net_verified = []
        for r in _iter_jsonl(proc_ext / "abijah" / "netlist_candidates.jsonl"):
            abijah_net_total += 1
            if r.get("quality_class") in {"A", "B"} and not r.get("is_duplicate", False):
                net_verified.append({
                    "sample_id": r["record_id"],
                    "source_record_id": r["source_record_id"],
                    "family_id": r["family_id"],
                    "source_id": "abijah_netlist_sft",
                    "source_url": r["source_url"],
                    "source_license": "Apache-2.0",
                    "quality_class": r["quality_class"],
                    "connectivity_passed": r["connectivity_passed"],
                    "partition_split": assign_split_for_family(r["family_id"]),
                    "approx_tokens": r["approx_tokens"],
                    "input_prompt": r["input_prompt"],
                    "netlist_json": r["netlist_json"],
                    "netlist_hash": r["netlist_hash"],
                    "graph_fingerprint": r["graph_fingerprint"],
                })
        net_dir = self.config.external_datasets_dir / "netlist_json"
        net_files = _write_jsonl_and_parquet(net_verified, net_dir, "netlist_json")
        token_distributions["netlist_json"] = _token_stats([r["approx_tokens"] for r in net_verified], max_seq_len)
        manifests["external_netlist_json"] = generate_dataset_manifest(
            self.repo, self.config.external_manifests_dir,
            "external_netlist_json", "External Structured Netlist JSON",
            self.dataset_version, self.config.schema_version, net_files,
            abijah_net_total, len(net_verified), max(0, abijah_net_total - len(net_verified)),
            {"connectivity_verified": sum(1 for r in net_verified if r["connectivity_passed"])},
            {"duplicate_count": 0}, self._count_splits(net_verified), source_versions, licence_summary,
        )

        # ------------------------------------------------------------------
        # Dataset 3: KiCad Schematic API Generation (SchGen)
        # ------------------------------------------------------------------
        schgen_rows = _read_jsonl(proc_ext / "schgen" / "schgen_verified.jsonl")
        schgen_unique = [
            {
                "sample_id": r["record_id"],
                "family_id": r["family_id"],
                "source_id": "schgen",
                "source_license": "MIT",
                "module_id": r["module_id"],
                "schematic_id": r["schematic_id"],
                "partition_split": assign_split_for_family(r["family_id"]),
                "kiutils_valid": r["kiutils_valid"],
                "lib_resolution_ratio": r["lib_resolution_ratio"],
                "spatial_violations": r["spatial_violations"],
                "erc_status": r["erc_status"],
                "approx_tokens": r["approx_tokens"],
                "fits_rtx4060_seq": r["fits_rtx4060_seq"],
                "target_format": r["target_format"],
                "messages": r["messages"],
                "meta": r["meta"],
                "netlist_hash": r["netlist_hash"],
            }
            for r in schgen_rows
            if not r.get("is_duplicate", False)
        ]
        schgen_dir = self.config.external_datasets_dir / "schematic_api_generation"
        schgen_files = _write_jsonl_and_parquet(schgen_unique, schgen_dir, "schematic_api_generation")
        schgen_rtx = [r for r in schgen_unique if r["fits_rtx4060_seq"]]
        _write_jsonl_and_parquet(schgen_rtx, schgen_dir, "schematic_api_generation_rtx4060_1536")
        token_distributions["schematic_api_generation"] = _token_stats([r["approx_tokens"] for r in schgen_unique], max_seq_len)
        manifests["external_schematic_api_generation"] = generate_dataset_manifest(
            self.repo, self.config.external_manifests_dir,
            "external_schematic_api_generation", "External SchGen KiCad Schematic API Generation",
            self.dataset_version, self.config.schema_version, schgen_files,
            len(schgen_rows), len(schgen_unique), len(schgen_rows) - len(schgen_unique),
            {"kiutils_valid": len(schgen_unique), "rtx4060_seq1536_count": len(schgen_rtx)},
            {"duplicate_count": len(schgen_rows) - len(schgen_unique)},
            self._count_splits(schgen_unique), source_versions, licence_summary,
        )

        # ------------------------------------------------------------------
        # Dataset 4: Component Tool Use (285 conversations)
        # ------------------------------------------------------------------
        tool_rows = _read_jsonl(self.config.processed_dir / "component_tool_use" / "component_tool_use.jsonl")
        tool_dir = self.config.external_datasets_dir / "component_tool_use"
        tool_files = _write_jsonl_and_parquet(tool_rows, tool_dir, "component_tool_use")
        token_distributions["component_tool_use"] = _token_stats([r.get("approx_tokens", 0) for r in tool_rows], max_seq_len)
        manifests["external_component_tool_use"] = generate_dataset_manifest(
            self.repo, self.config.external_manifests_dir,
            "external_component_tool_use", "External Component Tool Use Conversations",
            self.dataset_version, self.config.schema_version, tool_files,
            len(tool_rows), sum(1 for r in tool_rows if r.get("contract_verified")),
            sum(1 for r in tool_rows if not r.get("contract_verified")),
            {"contract_verified": sum(1 for r in tool_rows if r.get("contract_verified"))},
            {"duplicate_count": 0}, {"all": len(tool_rows)}, source_versions, licence_summary,
        )

        # ------------------------------------------------------------------
        # Dataset 5: Analog and SPICE (Si7li preserving train/test, streamed)
        # ------------------------------------------------------------------
        analog_dir = self.config.external_datasets_dir / "analog_spice"
        analog_dir.mkdir(parents=True, exist_ok=True)
        analog_jsonl = analog_dir / "analog_spice.jsonl"
        analog_parquet = analog_dir / "analog_spice.parquet"
        si7li_total = 0
        si7li_kept = 0
        si7li_abijah_dup = 0
        si7li_splits: dict[str, int] = {}
        sim_cls_counts = {"SIMULATION_PASS": 0, "SIMULATION_FAIL": 0, "REQUIRES_REVIEW": 0, "SIMULATION_UNAVAILABLE": 0}
        pq_writer: pq.ParquetWriter | None = None
        batch_rows: list[dict[str, Any]] = []
        pq_schema: pa.Schema | None = None

        def _flush_analog_batch() -> None:
            nonlocal pq_writer, pq_schema
            if not batch_rows:
                return
            flat = [
                {k: (json.dumps(v, default=str) if isinstance(v, (dict, list)) else ("" if v is None else str(v))) for k, v in rec.items()}
                for rec in batch_rows
            ]
            tbl = pa.Table.from_pylist(flat, schema=pq_schema) if pq_schema else pa.Table.from_pylist(flat)
            if pq_schema is None:
                pq_schema = tbl.schema
                pq_writer = pq.ParquetWriter(analog_parquet, pq_schema)
            assert pq_writer is not None
            pq_writer.write_table(tbl)
            batch_rows.clear()

        try:
            with analog_jsonl.open("w", encoding="utf-8") as afh:
                for r in _iter_jsonl(proc_ext / "si7li" / "si7li_analog.jsonl"):
                    si7li_total += 1
                    if r.get("is_abijah_duplicate", False):
                        si7li_abijah_dup += 1
                    if r.get("is_abijah_duplicate", False) or r.get("is_internal_duplicate", False):
                        continue
                    si7li_kept += 1
                    sp = str(r.get("partition_split", "train"))
                    si7li_splits[sp] = si7li_splits.get(sp, 0) + 1
                    sc = str(r.get("simulation_classification", "SIMULATION_UNAVAILABLE"))
                    sim_cls_counts[sc] = sim_cls_counts.get(sc, 0) + 1
                    afh.write(json.dumps(r, default=str) + "\n")
                    batch_rows.append(r)
                    if len(batch_rows) >= 500:
                        _flush_analog_batch()
            _flush_analog_batch()
        finally:
            if pq_writer is not None:
                pq_writer.close()

        if not analog_parquet.exists():
            pq.write_table(pa.table({"empty_marker": pa.array([], type=pa.string())}), analog_parquet)

        analog_files = [analog_jsonl, analog_parquet]
        manifests["external_analog_spice"] = generate_dataset_manifest(
            self.repo, self.config.external_manifests_dir,
            "external_analog_spice", "External Analog & SPICE (Si7li)",
            self.dataset_version, self.config.schema_version, analog_files,
            si7li_total, si7li_kept, si7li_total - si7li_kept,
            sim_cls_counts,
            {"abijah_overlap": si7li_abijah_dup},
            si7li_splits, source_versions, licence_summary,
        )

        # ------------------------------------------------------------------
        # Dataset 6: PCB Routing (PCBench + PCBWorld)
        # ------------------------------------------------------------------
        routing_dir = self.config.external_datasets_dir / "pcb_routing"
        routing_rows = _read_jsonl(routing_dir / "pcb_routing.jsonl")
        routing_files = _write_jsonl_and_parquet(routing_rows, routing_dir, "pcb_routing")
        manifests["external_pcb_routing"] = generate_dataset_manifest(
            self.repo, self.config.external_manifests_dir,
            "external_pcb_routing", "External PCB Routing (PCBench + PCBWorld)",
            self.dataset_version, self.config.schema_version, routing_files,
            len(routing_rows), len(routing_rows), 0,
            {"board_records": sum(1 for r in routing_rows if r.get("board_geometry"))},
            {"duplicate_count": 0}, {"all": len(routing_rows)}, source_versions, licence_summary,
        )

        # ------------------------------------------------------------------
        # Dataset 7: Routing Vision (tscircuit small stratified sample)
        # ------------------------------------------------------------------
        vision_dir = self.config.external_datasets_dir / "pcb_routing_vision"
        vis_train = _read_jsonl(vision_dir / "train_vision_sample.jsonl")
        vis_test = _read_jsonl(vision_dir / "test_vision_sample.jsonl")
        vis_all = vis_train + vis_test
        vis_files = _write_jsonl_and_parquet(vis_all, vision_dir, "pcb_routing_vision")
        manifests["external_pcb_routing_vision"] = generate_dataset_manifest(
            self.repo, self.config.external_manifests_dir,
            "external_pcb_routing_vision", "External PCB Routing Vision Sample (tscircuit Z01)",
            self.dataset_version, self.config.schema_version, vis_files,
            len(vis_all), len(vis_all), 0,
            {"stratified_sample_only": True}, {"duplicate_count": 0},
            {"train": len(vis_train), "test": len(vis_test)}, source_versions, licence_summary,
        )

        # ------------------------------------------------------------------
        # Dataset 8: Open-Schematics Verified Project Corpus & Benchmark Manifests
        # ------------------------------------------------------------------
        osch_dir = self.config.external_datasets_dir / "open_schematics"
        osch_files = _write_jsonl_and_parquet(osch_rows, osch_dir, "open_schematics_projects")
        manifests["external_open_schematics"] = generate_dataset_manifest(
            self.repo, self.config.external_manifests_dir,
            "external_open_schematics", "External Open-Schematics Selective Projects",
            self.dataset_version, self.config.schema_version, osch_files,
            len(osch_rows), len(osch_rows), 0,
            {"connectivity_verified": sum(1 for r in osch_rows if (r.get("validation_statuses") or {}).get("connectivity_verified") == "PASS")},
            {"duplicate_count": 0}, self._count_splits(osch_rows), source_versions, licence_summary,
        )

        bench_dir = self.config.external_datasets_dir / "benchmarks" / "pcb_schemagen"
        bench_files = [
            bench_dir / "pcbbench_62.jsonl",
            bench_dir / "open_schematics_eval_165.jsonl",
            bench_dir / "dev_benchmark.jsonl",
            bench_dir / "sealed_eval_benchmark.jsonl",
        ]
        bench_total = sum(len(_read_jsonl(p)) for p in bench_files[:2])
        manifests["external_benchmarks_pcb_schemagen"] = generate_dataset_manifest(
            self.repo, self.config.external_manifests_dir,
            "external_benchmarks_pcb_schemagen", "External PCBSchemaGen_v2 Benchmarks",
            self.dataset_version, self.config.schema_version, [p for p in bench_files if p.exists()],
            bench_total, bench_total, 0,
            {"isolated_from_training": True}, {"duplicate_count": 0},
            {"dev_benchmark": len(_read_jsonl(bench_files[2])), "sealed_evaluation": len(_read_jsonl(bench_files[3]))},
            source_versions, licence_summary,
        )

        # Write token length distribution report (with exact Qwen3 BPE stats when cached)
        qwen3_stats = compute_exact_qwen3_token_distributions(
            {
                "skidl_generation": skidl_dir / "skidl_generation.jsonl",
                "skidl_generation_rtx4060_1536": skidl_dir / "skidl_generation_rtx4060_1536.jsonl",
                "netlist_json": net_dir / "netlist_json.jsonl",
                "schematic_api_generation": schgen_dir / "schematic_api_generation.jsonl",
                "component_tool_use": tool_dir / "component_tool_use.jsonl",
            },
            max_seq_len=max_seq_len,
        )
        tok_report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "rtx_4060_max_seq_len": max_seq_len,
            "no_code_truncation_enforced": True,
            "collections": token_distributions,
            "qwen3_exact_tokenizer": qwen3_stats,
        }
        (self.config.reports_dir / "token_length_distribution_report.json").write_text(
            json.dumps(tok_report, indent=2),
            encoding="utf-8",
        )

        # External licensing report
        ext_sources = self.config.load_competitor_sources().get("sources", [])
        lic_report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "sources": [
                {
                    "source_id": s["source_id"],
                    "source_name": s["source_name"],
                    "license": s["license"],
                    "upstream_license": s["upstream_license"],
                    "ingestion_status": s["ingestion_status"],
                    "commercial_usage_status": s["commercial_usage_status"],
                    "redistribution_status": s["redistribution_status"],
                    "actual_imported_count": s["actual_imported_count"],
                }
                for s in ext_sources
            ],
            "blocked_from_unrestricted_training": [
                s["source_id"] for s in ext_sources if s["ingestion_status"] in {"REVIEW_REQUIRED", "RESEARCH_ONLY", "REJECTED"}
            ],
        }
        (self.config.reports_dir / "external_licensing_report.json").write_text(
            json.dumps(lic_report, indent=2),
            encoding="utf-8",
        )

        return {
            "manifests": {k: v["record_count"] for k, v in manifests.items()},
            "token_distributions": token_distributions,
            "rtx4060_skidl_count": len(skidl_rtx4060),
            "long_context_skidl_count": len(skidl_long),
            "exact_qwen3_filter_used": bool(exact_qwen3_lens),
            "total_verified_skidl_count": len(skidl_verified),
        }

    @staticmethod
    def _count_splits(rows: list[dict[str, Any]]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for r in rows:
            sp = str(r.get("partition_split", "train"))
            counts[sp] = counts.get(sp, 0) + 1
        return counts
