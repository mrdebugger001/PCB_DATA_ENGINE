"""External adapter for Si7li/ltspice-spice-circuits preserving train/test splits (EX-02 / EX-07)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class Si7liAnalogAdapter(ExternalSourceAdapter):
    source_id = "si7li_analog"
    raw_subdir = "si7li"
    default_format = "parquet"
    hf_repo_id = "Si7li/ltspice-spice-circuits"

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
                "commit": "2edbaf3972a0507f2331875d29a613d475a0d487",
                "error": str(exc),
            }

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".parquet", ".asc", ".cir", ".net", ".jsonl"), limit)

        train_p = self.raw_dir / "data" / "train-00000-of-00001.parquet"
        test_p = self.raw_dir / "data" / "test-00000-of-00001.parquet"
        if train_p.exists() and test_p.exists():
            return [p for p in (self.raw_dir / "README.md", train_p, test_p) if p.exists()]

        meta = self.fetch_metadata()
        rev = meta.get("commit", "main")
        files_info = {f["filename"]: f.get("size") for f in meta.get("files", [])}
        acquired: list[Path] = []
        for fname in ("README.md", "data/train-00000-of-00001.parquet", "data/test-00000-of-00001.parquet"):
            res = self.download_hf_file(self.hf_repo_id, fname, revision=rev, expected_size=files_info.get(fname))
            acquired.append(res["path"])
        return acquired
