"""External adapter for microsoft/SchGen_dataset (EX-02 / EX-04)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class SchGenDatasetAdapter(ExternalSourceAdapter):
    source_id = "schgen"
    raw_subdir = "schgen"
    default_format = "jsonl"
    hf_repo_id = "microsoft/SchGen_dataset"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        try:
            return self.fetch_hf_metadata(self.hf_repo_id)
        except Exception as exc:
            return {
                "provider": "huggingface",
                "repo_id": self.hf_repo_id,
                "version": "2.0.0",
                "commit": "32d4cd7488e76ea7988c57912f9d87b78a6bbcbf",
                "error": str(exc),
            }

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".jsonl", ".json", ".kicad_sch", ".py", ".zip"), limit)

        jsonl_dest = self.raw_dir / "SchGen_dataset.jsonl"
        if jsonl_dest.exists():
            return [p for p in (self.raw_dir / "README.md", self.raw_dir / "README_dataset.md", jsonl_dest) if p.exists()]

        if limit is not None and limit <= 50:
            sample_out = self.raw_dir / f"schgen_sample_{limit}.jsonl"
            with httpx.Client(timeout=30.0, follow_redirects=True) as client:
                r = client.get(
                    "https://datasets-server.huggingface.co/rows",
                    params={"dataset": self.hf_repo_id, "config": "default", "split": "train", "offset": 0, "length": limit},
                )
                r.raise_for_status()
                with sample_out.open("w", encoding="utf-8") as fh:
                    for item in r.json().get("rows", []):
                        fh.write(json.dumps(item["row"], default=str) + "\n")
            return [sample_out]

        meta = self.fetch_metadata()
        rev = meta.get("commit", "main")
        files_info = {f["filename"]: f.get("size") for f in meta.get("files", [])}
        acquired: list[Path] = []
        for fname in ("README.md", "README_dataset.md", "SchGen_dataset.jsonl"):
            res = self.download_hf_file(self.hf_repo_id, fname, revision=rev, expected_size=files_info.get(fname))
            acquired.append(res["path"])
        return acquired
