"""Availability, licensing, and methodology status adapter for Masala-CHAI (EX-02 / EX-07)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class MasalaChaiStatusAdapter(ExternalSourceAdapter):
    source_id = "masala_chai_status"
    raw_subdir = "masala_chai"
    default_format = "json"
    github_repo = "jitendra-bhandari/Masala-CHAI"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        try:
            return self.fetch_github_metadata(self.github_repo)
        except Exception as exc:
            return {
                "provider": "github",
                "repo": self.github_repo,
                "version": "2.0.0",
                "commit": "7478979675be02c61f22a137ecde64b0eadc0232",
                "error": str(exc),
            }

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".json", ".jsonl", ".md", ".py"), limit)

        report_path = self.raw_dir / "availability_and_methodology_report.json"
        if report_path.exists():
            return [p for p in (self.raw_dir / "README.md", self.raw_dir / "LICENSE", report_path) if p.exists()]

        meta = self.fetch_metadata()
        headers = self._http_headers("GITHUB_TOKEN")
        acquired: list[Path] = []
        dataset_dirs: list[dict[str, Any]] = []
        readme_text = ""

        with httpx.Client(timeout=25.0, follow_redirects=True, headers=headers) as client:
            for fname in ("LICENSE", "README.md"):
                r = client.get(f"https://raw.githubusercontent.com/{self.github_repo}/main/{fname}")
                if r.status_code == 200:
                    dest = self.raw_dir / fname
                    dest.write_text(r.text, encoding="utf-8")
                    acquired.append(dest)
                    if fname == "README.md":
                        readme_text = r.text

            ds_resp = client.get(f"https://api.github.com/repos/{self.github_repo}/contents/Dataset")
            if ds_resp.status_code == 200 and isinstance(ds_resp.json(), list):
                for d in ds_resp.json():
                    sub_resp = client.get(d["url"])
                    sub_items = sub_resp.json() if sub_resp.status_code == 200 and isinstance(sub_resp.json(), list) else []
                    dataset_dirs.append({
                        "folder": d["name"],
                        "item_count": len(sub_items),
                        "extensions": sorted({Path(x["name"]).suffix.lower() for x in sub_items}),
                    })

        # Never download textbook-derived images into redistributed training corpora
        methodology_report = {
            "source_id": self.source_id,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "repo_commit": meta.get("commit"),
            "repo_license": "MIT",
            "full_7500_corpus_downloadable": False,
            "readme_dataset_note": "Download (7,500 schematics, 10 textbooks): Updated dataset will be available soon.",
            "textbook_image_folders": dataset_dirs,
            "textbook_images_ingested": 0,
            "policy_decision": "EXCLUDED_TEXTBOOK_IMAGES_NO_REDISTRIBUTION_RIGHTS",
            "adopted_methodology": [
                "Component detection + connectivity tracing separation",
                "Batch ngspice simulation verification",
                "Structured simulation pass/fail/unavailable classification",
            ],
            "has_agents_v2_pipeline": "Pipeline V2" in readme_text,
        }
        report_path.write_text(json.dumps(methodology_report, indent=2), encoding="utf-8")
        acquired.append(report_path)
        return acquired
