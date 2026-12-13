"""External adapter for AbijahKaj/kicad-netlist-sft-dataset (EX-02 / EX-03)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class AbijahNetlistSftAdapter(ExternalSourceAdapter):
    source_id = "abijah_netlist_sft"
    raw_subdir = "abijah_netlist_sft"
    default_format = "parquet"
    hf_repo_id = "AbijahKaj/kicad-netlist-sft-dataset"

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
                "commit": "c9afde03747f16c840e31193a6ef31e69c94c22a",
                "error": str(exc),
            }

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".parquet", ".jsonl", ".json", ".zip"), limit)

        # Preserve full parquet if already downloaded
        parquet_dest = self.raw_dir / "data" / "train-00000-of-00001.parquet"
        readme_dest = self.raw_dir / "README.md"
        if parquet_dest.exists():
            return [p for p in (readme_dest, parquet_dest) if p.exists()]

        # If a small bounded sample limit is requested (e.g. smoke/test), stream via HF datasets-server
        if limit is not None and limit <= 50:
            from src.source_adapters.helpers import fetch_huggingface_sample

            sample_out = self.raw_dir / f"sample_{limit}.jsonl"
            return [fetch_huggingface_sample(self.hf_repo_id, sample_out, limit=limit, token=self.authenticate("HF_TOKEN"))]

        meta = self.fetch_metadata()
        rev = meta.get("commit", "main")
        files_info = {f["filename"]: f.get("size") for f in meta.get("files", [])}
        acquired: list[Path] = []
        for fname in ("README.md", "data/train-00000-of-00001.parquet"):
            res = self.download_hf_file(self.hf_repo_id, fname, revision=rev, expected_size=files_info.get(fname))
            acquired.append(res["path"])
        return acquired
