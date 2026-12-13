"""EX-06 processor importing PCBSchemaGen_v2 benchmarks, KG, pin-role rules, and running verifier comparison."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.synthetic_generation.base import SyntheticPipeline
from src.synthetic_generation.generators import (
    generate_analog_filter,
    generate_comm_interface,
    generate_mcu_module,
    generate_opamp_circuit,
    generate_power_supply_block,
    generate_sensor_breakout,
    generate_voltage_regulator,
)
from src.validation.pcb_schemagen_verifier import PcbSchemaGenVerifierAdapter


def _load_tsv_rows(tsv_path: Path) -> list[dict[str, str]]:
    with tsv_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def process_pcb_schemagen_benchmarks(
    config: EngineConfig,
    repo: RegistryRepository,
) -> dict[str, Any]:
    """Import PCBBench (62) + Open-Schematics-Eval (165) + KG + isolated dev/eval benchmark splits."""
    repo_root = config.external_raw_dir / "pcb_schemagen" / "repo"
    if not repo_root.exists():
        raise FileNotFoundError(f"PCBSchemaGen_v2 repo not found at {repo_root}")

    out_dir = config.external_datasets_dir / "benchmarks" / "pcb_schemagen"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. PCBBench (62 tasks)
    pcbbench_tsv = repo_root / "benchmarks" / "pcbbench" / "benchmark.tsv"
    pcbbench_tiers = json.loads((repo_root / "benchmarks" / "pcbbench" / "tiers.json").read_text(encoding="utf-8"))
    pcbbench_rows = _load_tsv_rows(pcbbench_tsv)
    pcbbench_records: list[dict[str, Any]] = []
    for r in pcbbench_rows:
        tid = str(r.get("Id", ""))
        prompt = str(r.get("Task", "")).strip()
        pcbbench_records.append({
            "benchmark_id": f"pcbbench_{tid}",
            "suite": "PCBBench",
            "task_id": tid,
            "difficulty": r.get("Level", ""),
            "domain": r.get("Type", ""),
            "prompt": prompt,
            "prompt_sha256": hashlib.sha256(" ".join(prompt.lower().split()).encode("utf-8")).hexdigest(),
            "input_nodes": r.get("InputNodes", ""),
            "output_nodes": r.get("OutputNodes", ""),
            "input_voltage": r.get("InputVoltage", ""),
            "output_voltage": r.get("OutputVoltage", ""),
            "components": r.get("Components", ""),
            "submodule_name": r.get("SubModuleName", ""),
            "source_id": "pcb_schemagen_v2",
            "license": "MIT (LICENSE-DATA)",
            "training_forbidden": True,
        })

    # 2. Open-Schematics-Eval (165 tasks)
    ose_specs = json.loads((repo_root / "benchmarks" / "open_schematics" / "ose_165_task_specs.json").read_text(encoding="utf-8"))
    ose_records: list[dict[str, Any]] = []
    for item in ose_specs:
        tid = str(item.get("id", ""))
        prompt = str(item.get("task", "")).strip()
        ose_records.append({
            "benchmark_id": f"ose165_{tid}",
            "suite": "Open-Schematics-Eval",
            "task_id": tid,
            "difficulty": item.get("level", ""),
            "domain": item.get("type", ""),
            "prompt": prompt,
            "prompt_sha256": hashlib.sha256(" ".join(prompt.lower().split()).encode("utf-8")).hexdigest(),
            "input_nodes": item.get("input_nodes", ""),
            "output_nodes": item.get("output_nodes", ""),
            "input_voltage": item.get("input_voltage", ""),
            "output_voltage": item.get("output_voltage", ""),
            "components": item.get("components", ""),
            "submodule_name": item.get("sub_module_name", ""),
            "source_id": "pcb_schemagen_v2",
            "license": "MIT (LICENSE-DATA)",
            "training_forbidden": True,
        })

    # 3. Deterministic Dev vs Sealed Evaluation benchmark split (isolated from all SFT sets)
    all_bench = pcbbench_records + ose_records
    dev_bench: list[dict[str, Any]] = []
    sealed_eval: list[dict[str, Any]] = []
    for rec in all_bench:
        bucket = int(hashlib.sha256(rec["benchmark_id"].encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
        rec_copy = dict(rec)
        if bucket < 0.30:
            rec_copy["benchmark_split"] = "dev_benchmark"
            dev_bench.append(rec_copy)
        else:
            rec_copy["benchmark_split"] = "sealed_evaluation"
            sealed_eval.append(rec_copy)

    def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
        with path.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    _write_jsonl(out_dir / "pcbbench_62.jsonl", pcbbench_records)
    _write_jsonl(out_dir / "open_schematics_eval_165.jsonl", ose_records)
    _write_jsonl(out_dir / "dev_benchmark.jsonl", dev_bench)
    _write_jsonl(out_dir / "sealed_eval_benchmark.jsonl", sealed_eval)

    # 4. Knowledge graph, pin-role definitions & topology rules
    kg_payload = {
        "source_id": "pcb_schemagen_v2",
        "data_license": "MIT (LICENSE-DATA)",
        "verifier_code_license": "PolyForm-Noncommercial-1.0.0",
        "pcbbench_kg": json.loads((repo_root / "kg.json").read_text(encoding="utf-8")),
        "pcbbench_components": json.loads((repo_root / "component.json").read_text(encoding="utf-8")),
        "ose_kg": json.loads((repo_root / "kg" / "kg_open_schematics.json").read_text(encoding="utf-8")),
        "ose_kg_extension_changelog": json.loads((repo_root / "kg" / "ose_kg_extension" / "EXTENSION_CHANGELOG.json").read_text(encoding="utf-8")),
        "role_compatibility": yaml.safe_load((repo_root / "framework" / "role_compatibility.yaml").read_text(encoding="utf-8")),
        "subcategory_templates": yaml.safe_load((repo_root / "framework" / "subcategory_templates.yaml").read_text(encoding="utf-8")),
        "pcbbench_tiers": pcbbench_tiers,
    }
    (out_dir / "knowledge_graph_and_rules.json").write_text(json.dumps(kg_payload, indent=2), encoding="utf-8")

    # 5. Side-by-side comparison: PCBSchemaGen_v2 L1-L4 vs native NetworkX verifier on synthetic reference circuits
    verifier = PcbSchemaGenVerifierAdapter(repo_root)
    syn = SyntheticPipeline(config, repo)
    comparisons = []
    for gen_fn, seed in [
        (generate_voltage_regulator, 11),
        (generate_opamp_circuit, 12),
        (generate_analog_filter, 13),
        (generate_sensor_breakout, 14),
        (generate_mcu_module, 15),
        (generate_power_supply_block, 16),
        (generate_comm_interface, 17),
    ]:
        ir, _ = gen_fn(syn, seed=seed)
        comparisons.append(verifier.compare_with_native(ir))

    comp_report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "verifier_version": verifier.UPSTREAM_VERSION,
        "code_license": verifier.CODE_LICENSE,
        "comparisons": comparisons,
    }
    (config.reports_dir / "verifier_comparison_report.json").write_text(json.dumps(comp_report, indent=2), encoding="utf-8")

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "pcbbench_tasks": len(pcbbench_records),
        "ose_165_tasks": len(ose_records),
        "total_benchmark_tasks": len(all_bench),
        "dev_benchmark_count": len(dev_bench),
        "sealed_eval_count": len(sealed_eval),
        "verifier_available": verifier.is_available(),
        "verifier_comparisons_run": len(comparisons),
        "output_dir": out_dir.as_posix(),
    }
    (out_dir / "benchmark_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
