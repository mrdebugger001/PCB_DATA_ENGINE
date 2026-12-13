"""EX-09 cross-source deduplication, lineage graph, and leakage verification."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.partitioning.splitter import assign_split_for_family


def _norm_repo(val: str) -> str:
    s = (val or "").strip().lower().rstrip("/")
    if "github.com/" in s:
        s = s.split("github.com/", 1)[1]
    if s.endswith(".git"):
        s = s[:-4]
    return s


def _norm_prompt_hash(text: str) -> str:
    return hashlib.sha256(" ".join((text or "").lower().split()).encode("utf-8")).hexdigest()


class CrossSourceDeduplicator:
    """Computes cross-source overlaps, retains duplicates mapped to canonicals, and builds lineage."""

    def __init__(self, config: EngineConfig, repo: RegistryRepository) -> None:
        self.config = config
        self.repo = repo

    def run(self) -> dict[str, Any]:
        proc_ext = self.config.processed_dir / "external"
        proc_ext.mkdir(parents=True, exist_ok=True)
        abijah_skidl_path = proc_ext / "abijah" / "skidl_candidates.jsonl"
        schgen_rows = self._read_jsonl(proc_ext / "schgen" / "schgen_verified.jsonl")
        osch_rows = self._read_jsonl(proc_ext / "open_schematics" / "open_schematics_projects.jsonl")
        si7li_path = proc_ext / "si7li" / "si7li_analog.jsonl"
        routing_rows = self._read_jsonl(self.config.external_datasets_dir / "pcb_routing" / "pcb_routing.jsonl")

        # Existing core PCB_DATA_ENGINE projects (exclude synced external imports for idempotency)
        existing_projects = self.repo.list_projects()
        core_projects = [
            p for p in existing_projects
            if p.source_id not in {"abijah_netlist_sft", "open_schematics_external"}
            and not p.project_id.startswith(("osch_", "abijah_"))
        ]
        existing_graph_fps = {p.graph_fingerprint for p in core_projects if p.graph_fingerprint}
        existing_net_fps = {p.netlist_fingerprint for p in core_projects if p.netlist_fingerprint}
        existing_names = {p.project_name.lower().strip() for p in core_projects}

        # Benchmark prompt hashes for leakage check (EX-06 / EX-09)
        bench_dir = self.config.external_datasets_dir / "benchmarks" / "pcb_schemagen"
        bench_prompt_hashes: set[str] = set()
        for bfile in ("pcbbench_62.jsonl", "open_schematics_eval_165.jsonl"):
            for r in self._iter_jsonl(bench_dir / bfile):
                if r.get("prompt_sha256"):
                    bench_prompt_hashes.add(r["prompt_sha256"])

        # Stream Abijah JSONL extracting lightweight fingerprint sets & qualifying A/B metadata only
        abijah_repos: set[str] = set()
        abijah_net_hashes: set[str] = set()
        abijah_graph_fps: set[str] = set()
        abijah_prompt_hashes: set[str] = set()
        abijah_qualifying: list[dict[str, Any]] = []
        for r in self._iter_jsonl(abijah_skidl_path):
            if r.get("repo_identity"):
                abijah_repos.add(_norm_repo(r["repo_identity"]))
            if r.get("netlist_hash"):
                abijah_net_hashes.add(r["netlist_hash"])
            if r.get("graph_fingerprint"):
                abijah_graph_fps.add(r["graph_fingerprint"])
            if r.get("prompt_hash"):
                abijah_prompt_hashes.add(r["prompt_hash"])
            if r.get("quality_class") in {"A", "B"}:
                abijah_qualifying.append({
                    "record_id": r["record_id"],
                    "repo_identity": r.get("repo_identity", ""),
                    "source_url": r.get("source_url", ""),
                    "netlist_hash": r.get("netlist_hash", ""),
                    "graph_fingerprint": r.get("graph_fingerprint"),
                    "prompt_hash": r.get("prompt_hash"),
                    "quality_class": r.get("quality_class", "B"),
                    "sandbox_status": r.get("sandbox_status", "PASS"),
                    "family_id": r.get("family_id", r["record_id"]),
                })

        osch_repos = {_norm_repo(r.get("repo_name", "")) for r in osch_rows if r.get("repo_name")}
        osch_net_fps = {r.get("netlist_fingerprint") for r in osch_rows if r.get("netlist_fingerprint")}
        osch_graph_fps = {r.get("graph_fingerprint") for r in osch_rows if r.get("graph_fingerprint")}

        schgen_modules = {str(r.get("module_id", "")).lower().strip() for r in schgen_rows if r.get("module_id")}
        schgen_prompt_hashes = {r.get("prompt_hash") for r in schgen_rows if r.get("prompt_hash")}

        si7li_net_fps: set[str] = set()
        si7li_meta_rows: list[dict[str, Any]] = []
        for r in self._iter_jsonl(si7li_path):
            if r.get("netlist_fingerprint"):
                si7li_net_fps.add(r["netlist_fingerprint"])
            si7li_meta_rows.append({
                "record_id": r["record_id"],
                "netlist_fingerprint": r.get("netlist_fingerprint"),
                "graph_fingerprint": r.get("graph_fingerprint"),
                "simulation_classification": r.get("simulation_classification", "UNCHECKED"),
                "family_id": r.get("family_id", r["record_id"]),
                "partition_split": r.get("partition_split", "train"),
            })

        pcbench_repos = {
            _norm_repo(r.get("upstream_repo", ""))
            for r in routing_rows
            if r.get("source_id") == "pcbench_routing" and r.get("upstream_repo")
        }
        pcbworld_boards = {
            str(r.get("board_name", "")).lower()
            for r in routing_rows
            if r.get("source_id") == "pcbworld_external"
        }
        pcbench_names = {
            str(r.get("board_name", "")).lower()
            for r in routing_rows
            if r.get("source_id") == "pcbench_routing"
        }

        osch_report_path = proc_ext / "open_schematics" / "open_schematics_processing_report.json"
        osch_raw = json.loads(osch_report_path.read_text(encoding="utf-8")) if osch_report_path.exists() else {}
        osch_stats = osch_raw.get("stats") or osch_raw
        si7li_report_path = proc_ext / "si7li" / "si7li_processing_report.json"
        si7li_raw = json.loads(si7li_report_path.read_text(encoding="utf-8")) if si7li_report_path.exists() else {}
        si7li_stats = si7li_raw.get("stats") or si7li_raw

        overlaps = {
            "abijah_vs_open_schematics": {
                "pre_ingestion_filtered_repo_overlap": int(osch_stats.get("skipped_abijah_repo_overlap", 0)),
                "pre_ingestion_filtered_netlist_overlap": int(osch_stats.get("skipped_netlist_duplicate", 0)),
                "repo_identity_overlap": len(abijah_repos & osch_repos),
                "netlist_fingerprint_overlap": len(abijah_net_hashes & osch_net_fps),
                "graph_fingerprint_overlap": len(abijah_graph_fps & osch_graph_fps),
            },
            "abijah_vs_si7li": {
                "netlist_fingerprint_overlap": len(abijah_net_hashes & si7li_net_fps),
                "pre_ingestion_reported_overlap": int(si7li_stats.get("abijah_overlap_count", 0)),
            },
            "si7li_internal_deduplication": {
                "internal_duplicates_flagged": int(si7li_stats.get("internal_duplicate_count", 0)),
            },
            "schgen_vs_open_schematics": {
                "module_vs_repo_overlap": len({m for m in schgen_modules if any(m in r for r in osch_repos)}),
                "prompt_overlap": len(schgen_prompt_hashes & {_norm_prompt_hash(r.get("original_description", "")) for r in osch_rows}),
            },
            "pcbworld_vs_pcbench": {
                "board_name_overlap": len(pcbworld_boards & pcbench_names),
                "shared_repo_overlap": len(pcbworld_boards & pcbench_repos),
            },
            "existing_pcb_data_engine_vs_external": {
                "graph_fingerprint_overlap": len(existing_graph_fps & (abijah_graph_fps | osch_graph_fps)),
                "netlist_fingerprint_overlap": len(existing_net_fps & (abijah_net_hashes | osch_net_fps | si7li_net_fps)),
                "project_name_overlap": len(existing_names & (osch_repos | pcbench_names)),
            },
            "benchmark_prompt_leakage": {
                "abijah_vs_pcbschemagen": len(abijah_prompt_hashes & bench_prompt_hashes),
                "schgen_vs_pcbschemagen": len(schgen_prompt_hashes & bench_prompt_hashes),
                "open_schematics_vs_pcbschemagen": len(
                    {_norm_prompt_hash(r.get("generated_prompt", "")) for r in osch_rows} & bench_prompt_hashes
                ),
            },
        }

        # Canonical lineage registry across qualifying/verified records (preserving duplicates with canonical pointer)
        empty_net_sha = hashlib.sha256(b"[]").hexdigest()
        canonical_by_net: dict[str, str] = {}
        canonical_by_graph: dict[str, str] = {}
        canonical_split: dict[str, str] = {}
        seen_lineage_ids: set[str] = set()
        lineage_rows: list[dict[str, Any]] = []
        lineage_graph_edges: list[dict[str, Any]] = []

        def _register_lineage(
            record_id: str,
            target_dataset: str,
            source_id: str,
            orig_proj: str,
            orig_repo: str,
            commit: str,
            orig_lic: str,
            upstream_id: str,
            raw_hash: str,
            net_fp: str | None,
            graph_fp: str | None,
            prompt_h: str | None,
            qclass: str,
            ver_status: str,
            family_id: str,
            fixed_split: str | None = None,
        ) -> tuple[bool, str, str]:
            lid = f"lin_{target_dataset}_{record_id}"
            if lid in seen_lineage_ids:
                return False, record_id, fixed_split or assign_split_for_family(family_id)
            seen_lineage_ids.add(lid)

            eff_net = net_fp if (net_fp and net_fp != empty_net_sha) else None
            canon_id = None
            if eff_net and eff_net in canonical_by_net:
                canon_id = canonical_by_net[eff_net]
            elif graph_fp and graph_fp in canonical_by_graph:
                canon_id = canonical_by_graph[graph_fp]

            if canon_id is not None:
                is_dup = True
                split = fixed_split or canonical_split.get(canon_id) or assign_split_for_family(family_id)
            else:
                canon_id = record_id
                is_dup = False
                split = fixed_split or assign_split_for_family(family_id)
                canonical_split[canon_id] = split

            if eff_net:
                canonical_by_net.setdefault(eff_net, canon_id)
            if graph_fp:
                canonical_by_graph.setdefault(graph_fp, canon_id)
            lineage_rows.append({
                "lineage_id": lid,
                "record_id": record_id,
                "canonical_record_id": canon_id,
                "target_dataset": target_dataset,
                "source_id": source_id,
                "original_project": orig_proj[:250],
                "original_repository": orig_repo[:500],
                "source_commit": commit[:120],
                "original_license": orig_lic[:250],
                "upstream_dataset_id": upstream_id[:250],
                "raw_file_hash": raw_hash[:64],
                "netlist_fingerprint": eff_net,
                "graph_fingerprint": graph_fp,
                "prompt_hash": prompt_h,
                "quality_class": qclass,
                "verification_status": ver_status,
                "is_duplicate": is_dup,
                "duplicate_reason": "canonical_net_or_graph_match" if is_dup else None,
                "partition_split": split,
            })
            if len(lineage_graph_edges) < 15000:
                lineage_graph_edges.append({
                    "record_id": record_id,
                    "canonical_record_id": canon_id,
                    "source_id": source_id,
                    "target_dataset": target_dataset,
                    "split": split,
                    "is_duplicate": is_dup,
                })
            return is_dup, canon_id, split

        # Register lineage in batches for qualifying Abijah, Open-Schematics, SchGen, Si7li, Routing
        for r in abijah_qualifying:
            _register_lineage(
                r["record_id"], "skidl_generation", "abijah_netlist_sft",
                r.get("repo_identity", ""), r.get("source_url", ""),
                "c9afde03747f16c840e31193a6ef31e69c94c22a", "Apache-2.0",
                "AbijahKaj/kicad-netlist-sft-dataset", r.get("netlist_hash", ""),
                r.get("netlist_hash"), r.get("graph_fingerprint"), r.get("prompt_hash"),
                r.get("quality_class", "B"), r.get("sandbox_status", "PASS"),
                r.get("family_id", r["record_id"]),
            )
        for r in osch_rows:
            _register_lineage(
                r["project_id"], "open_schematics", "open_schematics_external",
                r.get("repo_name", ""), f"https://github.com/{r.get('repo_name', '')}",
                str(r.get("source_revision", "5c74c364")), "CC-BY-4.0 / Mixed Open Hardware",
                "bshada/open-schematics", r.get("netlist_fingerprint", ""),
                r.get("netlist_fingerprint"), r.get("graph_fingerprint"),
                _norm_prompt_hash(r.get("generated_prompt", "")),
                "A" if (r.get("validation_statuses") or {}).get("connectivity_verified") == "PASS" else "B",
                str((r.get("validation_statuses") or {}).get("overall_review_flag", "NEEDS_REVIEW")),
                r.get("family_id", r["project_id"]),
            )
        for r in schgen_rows:
            _register_lineage(
                r["record_id"], "schematic_api_generation", "schgen",
                r.get("module_id", ""), "https://huggingface.co/datasets/microsoft/SchGen_dataset",
                "32d4cd7488e76ea7988c57912f9d87b78a6bbcbf", "MIT",
                "microsoft/SchGen_dataset", r.get("netlist_hash", ""),
                r.get("netlist_hash"), None, r.get("prompt_hash"),
                "A" if r.get("kiutils_valid") and not r.get("spatial_violations") else "B",
                "VERIFIED" if r.get("kiutils_valid") else "NEEDS_REVIEW",
                r.get("family_id", r["record_id"]),
            )
        for r in si7li_meta_rows:
            _register_lineage(
                r["record_id"], "analog_spice", "si7li_analog",
                r["record_id"], "https://huggingface.co/datasets/Si7li/ltspice-spice-circuits",
                "2edbaf3972a0507f2331875d29a613d475a0d487", "MIT",
                "Si7li/ltspice-spice-circuits", r.get("netlist_fingerprint", ""),
                r.get("netlist_fingerprint"), r.get("graph_fingerprint"), None,
                "A" if r.get("simulation_classification") == "SIMULATION_PASS" else "B",
                r.get("simulation_classification", "UNCHECKED"),
                r.get("family_id", r["record_id"]),
                fixed_split=r.get("partition_split", "train"),
            )
        for r in routing_rows:
            _register_lineage(
                r["record_id"], "pcb_routing", r["source_id"],
                r.get("board_name", ""), r.get("upstream_repo", ""),
                "routing_v2", r.get("source_license", ""),
                r["source_id"], hashlib.sha256(r["record_id"].encode()).hexdigest(),
                None, None, None, "A", "PARSED",
                r.get("family_id", r["record_id"]),
            )

        # Persist in batches of 500
        for i in range(0, len(lineage_rows), 500):
            self.repo.bulk_upsert_lineage(lineage_rows[i : i + 500])

        # Verify family split isolation (no canonical net or graph fingerprint crosses train/validation/test)
        split_map: dict[str, set[str]] = {}
        for lr in lineage_rows:
            if lr.get("target_dataset") in {"skidl_generation", "open_schematics", "schematic_api_generation"}:
                for fp_key in (lr.get("netlist_fingerprint"), lr.get("graph_fingerprint")):
                    if fp_key and fp_key != empty_net_sha:
                        split_map.setdefault(fp_key, set()).add(lr["partition_split"])
        leakage = {fp: sorted(sps) for fp, sps in split_map.items() if len(sps) > 1}

        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "total_lineage_records": len(lineage_rows),
            "unique_canonical_records": sum(1 for r in lineage_rows if not r["is_duplicate"]),
            "mapped_duplicate_records": sum(1 for r in lineage_rows if r["is_duplicate"]),
            "cross_source_overlaps": overlaps,
            "cross_partition_leakage_count": len(leakage),
            "cross_partition_leakage_sample": dict(list(leakage.items())[:10]),
        }
        (proc_ext / "source_lineage_graph.json").write_text(
            json.dumps({"summary": report, "edges_sample": lineage_graph_edges}, indent=2),
            encoding="utf-8",
        )
        (self.config.reports_dir / "cross_source_dedup_report.json").write_text(
            json.dumps(report, indent=2),
            encoding="utf-8",
        )
        return report

    @staticmethod
    def _iter_jsonl(path: Path):
        if not path.exists():
            return
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    yield json.loads(line)

    @classmethod
    def _read_jsonl(cls, path: Path) -> list[dict[str, Any]]:
        return list(cls._iter_jsonl(path))
