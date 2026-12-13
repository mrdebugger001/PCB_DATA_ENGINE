"""License-gated adapter for digailab/PCB-Bench (EX-02 / EX-08).

Per EX-01 and EX-08: digailab/PCB-Bench has no LICENSE file in its repository and
redistributes OSHWHub artifacts in Task 3. Ingestion into unrestricted collections is
blocked by LicenseGate (REVIEW_REQUIRED) while metadata/license audit is recorded.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class PcbBenchQaAdapter(ExternalSourceAdapter):
    source_id = "pcb_bench_qa"
    raw_subdir = "pcb_bench"
    default_format = "json"
    github_repo = "digailab/PCB-Bench"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        try:
            meta = self.fetch_github_metadata(self.github_repo)
        except Exception as exc:
            meta = {
                "provider": "github",
                "repo": self.github_repo,
                "version": "2.0.0",
                "commit": "7a4e48505c3f80b107dd798ee9ff71898886f4a9",
                "error": str(exc),
            }
        meta["license_audit_status"] = "REVIEW_REQUIRED"
        meta["reason"] = "No LICENSE file or SPDX identifier in digailab/PCB-Bench repository; Task3 contains OSHWHub boards."
        return meta

    def inspect_license_and_metadata(self) -> Path:
        """Perform non-training license & repository availability audit without importing dataset records."""
        meta = self.fetch_metadata()
        readme_excerpt = ""
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True, headers=self._http_headers("GITHUB_TOKEN")) as client:
                r = client.get("https://raw.githubusercontent.com/digailab/PCB-Bench/main/README.md")
                if r.status_code == 200:
                    readme_excerpt = r.text[:2000]
        except Exception:
            pass
        audit = {
            "source_id": self.source_id,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "ingestion_status": "REVIEW_REQUIRED",
            "training_allowed": False,
            "redistribution_allowed": False,
            "metadata": meta,
            "readme_excerpt": readme_excerpt,
        }
        out = self.raw_dir / "license_audit.json"
        out.write_text(json.dumps(audit, indent=2), encoding="utf-8")
        return out

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".jsonl", ".json", ".parquet", ".zip"), limit)
        # Will only execute if source is explicitly promoted out of REVIEW_REQUIRED
        repo_dir = self.raw_dir / "repo"
        return self.download_github_zipball(self.github_repo, ref="main", extract_dir=repo_dir)
