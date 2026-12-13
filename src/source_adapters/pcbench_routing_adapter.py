"""External adapter for PCBench/PCBench real PCB designs and PCB-RDL (EX-02 / EX-08)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class PcbenchRoutingAdapter(ExternalSourceAdapter):
    source_id = "pcbench_routing"
    raw_subdir = "pcbench"
    default_format = "kicad_pcb"
    github_repo = "PCBench/PCBench"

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
                "commit": "dec3be75cbdef74787625f9043c7391cd473bb64",
                "error": str(exc),
            }

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".kicad_pcb", ".json", ".md"), limit)

        repo_dir = self.raw_dir / "repo"
        if (repo_dir / "PCBs" / "master_metadata.json").exists():
            files = collect_local_files(repo_dir / "PCBs", (".kicad_pcb", ".json"), limit)
            return files

        meta = self.fetch_metadata()
        rev = meta.get("commit", "main")
        prefixes = ("LICENSE", "README.md", "PCBs/")
        extracted = self.download_github_zipball(self.github_repo, ref=rev, extract_dir=repo_dir, allow_prefixes=prefixes)
        # Filter out heavy png thumbnails from PCBs artifact list if focusing on layout/RDL/metadata
        board_files = [p for p in extracted if p.suffix.lower() in {".kicad_pcb", ".json", ".md"} or p.name == "LICENSE"]
        return board_files[:limit] if limit is not None else board_files
