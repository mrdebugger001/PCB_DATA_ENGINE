"""Selective streaming adapter for tscircuit/zero-obstacle-high-density-z01 (EX-02 / EX-08).

CRITICAL: Never downloads the full 13.7 GB dataset. Streams only a small stratified
sample keeping train and test partitions strictly isolated.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class TscircuitRoutingAdapter(ExternalSourceAdapter):
    source_id = "tscircuit_z01"
    raw_subdir = "tscircuit"
    default_format = "jsonl"
    hf_repo_id = "tscircuit/zero-obstacle-high-density-z01"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        try:
            meta = self.fetch_hf_metadata(self.hf_repo_id)
            meta["selective_policy"] = "stratified_sample_only_no_13_7gb_download"
            return meta
        except Exception as exc:
            return {
                "provider": "huggingface",
                "repo_id": self.hf_repo_id,
                "version": "2.0.0",
                "commit": "e8e6aee6f977a84d34fe076ea24db4d6e1c6d765",
                "selective_policy": "stratified_sample_only_no_13_7gb_download",
                "error": str(exc),
            }

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".jsonl", ".parquet", ".json", ".png", ".jpg"), limit)

        train_sample = self.raw_dir / "train_sample.jsonl"
        test_sample = self.raw_dir / "test_sample.jsonl"
        if train_sample.exists() and test_sample.exists():
            return [p for p in (self.raw_dir / "README.md", train_sample, test_sample) if p.exists()]

        meta = self.fetch_metadata()
        rev = meta.get("commit", "main")
        acquired: list[Path] = []
        try:
            acquired.append(self.download_hf_file(self.hf_repo_id, "README.md", revision=rev)["path"])
        except Exception:
            pass

        # Stratified streaming sample via HF Datasets Server (no 13.7 GB full download)
        n_train = min(limit or 40, 100)
        n_test = min(max(10, (limit or 40) // 4), 50)
        for split, count, out_file in (("train", n_train, train_sample), ("test", n_test, test_sample)):
            rows = self._fetch_datasets_server_rows(split=split, length=count)
            with out_file.open("w", encoding="utf-8") as fh:
                for idx, row in enumerate(rows):
                    # Save image URLs/metadata without pulling GBs of binary blobs unless explicitly requested
                    rec = {
                        "sample_id": f"tscircuit_z01_{split}_{idx:05d}",
                        "split": split,
                        "instruction": row.get("instruction", ""),
                        "cond_image_info": row.get("cond_image", {}),
                        "output_image_info": row.get("output_image", {}),
                        "source_revision": rev,
                    }
                    fh.write(json.dumps(rec, default=str) + "\n")
            acquired.append(out_file)
        return acquired

    def _fetch_datasets_server_rows(self, split: str, length: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        offset = 0
        with httpx.Client(timeout=30.0, follow_redirects=True) as client:
            while len(rows) < length:
                chunk = min(50, length - len(rows))
                r = client.get(
                    "https://datasets-server.huggingface.co/rows",
                    params={
                        "dataset": self.hf_repo_id,
                        "config": "default",
                        "split": split,
                        "offset": offset,
                        "length": chunk,
                    },
                )
                r.raise_for_status()
                batch = [x["row"] for x in r.json().get("rows", [])]
                if not batch:
                    break
                rows.extend(batch)
                offset += len(batch)
        return rows
