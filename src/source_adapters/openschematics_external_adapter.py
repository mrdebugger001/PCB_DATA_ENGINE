"""Selective column-projected streaming adapter for bshada/open-schematics (EX-02 / EX-05).

CRITICAL: Never downloads the full 317 GB dataset or heavy image columns.
Uses parallel Parquet column projection via HfFileSystem to inspect 5,000-10,000
stratified candidates across shards, filter to prioritized embedded domains,
and store original .kicad_sch / metadata with incremental flushing & resume.
"""

from __future__ import annotations

import concurrent.futures
import json
import time
from pathlib import Path
from typing import Any

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files

PRIORITY_KEYWORDS: tuple[str, ...] = (
    "esp32",
    "stm32",
    "rp2040",
    "mcu",
    "atmega",
    "nrf52",
    "sensor",
    "bme280",
    "mpu6050",
    "ina219",
    "ldo",
    "ams1117",
    "buck",
    "regulator",
    "power",
    "usb",
    "uart",
    "i2c",
    "spi",
    "can",
    "rs485",
    "opamp",
    "amplifier",
    "filter",
    "breakout",
    "dev",
)


def _matches_priority_domain(name: str, desc: str, comps: list[str] | None) -> bool:
    blob = f"{name} {desc} {' '.join(comps or [])}".lower()
    return any(kw in blob for kw in PRIORITY_KEYWORDS)


def _scan_open_schematics_shard(args: tuple[str, str, str, str | None]) -> tuple[str, int, list[dict[str, Any]]]:
    """Worker-safe shard scanner using column projection (no image columns)."""
    repo_id, rel_pq, rev, token = args
    import pyarrow.parquet as pq
    from huggingface_hub import HfFileSystem

    fs = HfFileSystem(token=token)
    hf_path = f"datasets/{repo_id}/{rel_pq}"
    pf = pq.ParquetFile(hf_path, filesystem=fs)
    meta_rows = pf.read(columns=["name", "description", "components_used", "extensions_used"]).to_pylist()
    want = [
        idx
        for idx, mr in enumerate(meta_rows)
        if _matches_priority_domain(mr.get("name") or "", mr.get("description") or "", mr.get("components_used"))
    ]
    if not want:
        return rel_pq, len(meta_rows), []
    cols = [c for c in ("name", "description", "components_used", "extensions_used", "schematic") if c in pf.schema_arrow.names]
    kept = pf.read(columns=cols).take(want).to_pylist()
    for r in kept:
        r["_shard"] = rel_pq
        r["_source_revision"] = rev
    return rel_pq, len(meta_rows), kept


class OpenSchematicsExternalAdapter(ExternalSourceAdapter):
    source_id = "open_schematics_external"
    raw_subdir = "open_schematics"
    default_format = "jsonl"
    hf_repo_id = "bshada/open-schematics"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        try:
            meta = self.fetch_hf_metadata(self.hf_repo_id)
            meta["selective_policy"] = "column_projected_streaming_no_317gb_full_download"
            return meta
        except Exception as exc:
            return {
                "provider": "huggingface",
                "repo_id": self.hf_repo_id,
                "version": "2.0.0",
                "commit": "5c74c3648d22e73426bbeb4691397d9cc8053e34",
                "selective_policy": "column_projected_streaming_no_317gb_full_download",
                "error": str(exc),
            }

    def acquire_files(
        self,
        local_input: Path | None = None,
        limit: int | None = None,
        max_candidates: int = 5500,
    ) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".parquet", ".kicad_sch", ".kicad_pcb", ".jsonl", ".zip"), limit)

        existing = collect_local_files(self.raw_dir, (".jsonl", ".parquet", ".kicad_sch", ".kicad_pcb"), None)
        existing_data = [p for p in existing if p.name.startswith("open_schematics_candidates_") and p.stat().st_size > 0]
        if existing_data and (self.raw_dir / "selective_scan_summary.json").exists():
            readme = self.raw_dir / "README.md"
            return ([readme] if readme.exists() else []) + existing_data

        return self.scan_stratified_batch(
            target_candidates=min(limit or max_candidates, 10000),
            out_filename="open_schematics_candidates_001.jsonl",
        )

    def scan_stratified_batch(
        self,
        target_candidates: int = 5000,
        out_filename: str = "open_schematics_candidates_001.jsonl",
    ) -> list[Path]:
        t0 = time.time()
        meta = self.fetch_metadata()
        rev = meta.get("commit", "main")
        parquet_files = sorted(
            [f["filename"] for f in meta.get("files", []) if f["filename"].endswith(".parquet")],
        )
        acquired: list[Path] = []
        try:
            acquired.append(self.download_hf_file(self.hf_repo_id, "README.md", revision=rev)["path"])
        except Exception:
            pass

        # Avoid re-scanning shards already present in existing candidates JSONL files
        already_shards: set[str] = set()
        for existing_p in sorted(self.raw_dir.glob("open_schematics_candidates_*.jsonl")):
            if existing_p.name == out_filename:
                continue
            with existing_p.open("r", encoding="utf-8") as efh:
                for line in efh:
                    if line.strip():
                        try:
                            already_shards.add(json.loads(line).get("_shard", ""))
                        except Exception:
                            pass

        num_shards = max(1, min(len(parquet_files), (target_candidates + 49) // 50))
        step = max(1, len(parquet_files) // num_shards)
        selected_shards = [s for s in parquet_files[::step][:num_shards] if s not in already_shards]

        token = self.authenticate("HF_TOKEN")
        tasks = [(self.hf_repo_id, s, rev, token) for s in selected_shards]

        out_jsonl = self.raw_dir / out_filename
        scanned_rows = 0
        kept_rows = 0
        shards_done = 0

        with out_jsonl.open("w", encoding="utf-8") as fh:
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                futures = [pool.submit(_scan_open_schematics_shard, t) for t in tasks]
                for fut in concurrent.futures.as_completed(futures):
                    shards_done += 1
                    try:
                        _, n_scanned, rows = fut.result()
                        scanned_rows += n_scanned
                        for row in rows:
                            fh.write(json.dumps(row, default=str) + "\n")
                            kept_rows += 1
                        fh.flush()
                    except Exception as exc:
                        self.logger.warning("Shard scan failed: %s", exc)

        summary_meta = {
            "scanned_candidates_batch": scanned_rows,
            "scanned_candidates_total_est": scanned_rows + len(already_shards) * 50,
            "prioritized_kept_batch": kept_rows,
            "shards_visited_batch": shards_done,
            "total_shards": len(parquet_files),
            "source_revision": rev,
            "elapsed_s": round(time.time() - t0, 2),
        }
        (self.raw_dir / "selective_scan_summary.json").write_text(json.dumps(summary_meta, indent=2), encoding="utf-8")
        acquired.append(out_jsonl)
        return sorted(self.raw_dir.glob("open_schematics_candidates_*.jsonl")) + ([self.raw_dir / "README.md"] if (self.raw_dir / "README.md").exists() else [])
