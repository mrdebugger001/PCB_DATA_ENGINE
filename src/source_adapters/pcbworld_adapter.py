"""PCBWorld layout and routing source adapter (Phase 2 + EX-02/EX-08)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.source_adapters.external_base import ExternalSourceAdapter
from src.source_adapters.helpers import collect_local_files


class PcbWorldAdapter(ExternalSourceAdapter):
    """Backward-compatible PCBWorld adapter plus remote BSD-3-Clause repo acquisition."""

    source_id = "pcbworld"
    raw_subdir = "pcbworld"
    default_format = "kicad_pcb"
    use_external_raw = False
    github_repo = "LGAI-Research/PCBWorld"

    def connect(self) -> bool:
        return True

    def fetch_metadata(self) -> dict[str, Any]:
        if not self.use_external_raw:
            return {"version": "1.0", "commit": "pcbworld-v1", "format": "kicad_pcb/json"}
        try:
            meta = self.fetch_github_metadata(self.github_repo)
            meta["env_license"] = "BSD-3-Clause"
            meta["engine_submodule_license"] = "GPLv3 (excluded from ingestion)"
            return meta
        except Exception as exc:
            return {
                "provider": "github",
                "repo": self.github_repo,
                "version": "2.0.0",
                "commit": "57738250415db0d409f44aca36dd43af25432971",
                "error": str(exc),
            }

    def acquire_files(self, local_input: Path | None = None, limit: int | None = None) -> list[Path]:
        if local_input is not None:
            return collect_local_files(local_input, (".kicad_pcb", ".kicad_pro", ".json", ".jsonl", ".yaml", ".zip"), limit)
        if not self.use_external_raw:
            return collect_local_files(self.raw_dir, (".kicad_pcb", ".kicad_pro", ".json", ".jsonl", ".zip"), limit)

        repo_dir = self.raw_dir / "repo"
        if (repo_dir / "LICENSE").exists():
            return collect_local_files(repo_dir, (".yaml", ".json", ".kicad_pcb", ".py", ".md"), limit)

        meta = self.fetch_metadata()
        rev = meta.get("commit", "main")
        # Exclude GPLv3 engine submodule & large media; preserve BSD-3-Clause configs, eval, datagen, tests/fixtures
        prefixes = ("LICENSE", "Notice.md", "README.md", "configs/", "eval/", "pcb_world/", "tools/datagen/", "tests/")
        extracted = self.download_github_zipball(self.github_repo, ref=rev, extract_dir=repo_dir, allow_prefixes=prefixes)
        return extracted[:limit] if limit is not None else extracted


class PcbWorldExternalAdapter(PcbWorldAdapter):
    """External V2 PCBWorld adapter storing immutable BSD-3-Clause artifacts under data/raw/external/pcbworld."""

    source_id = "pcbworld_external"
    raw_subdir = "pcbworld"
    use_external_raw = True
