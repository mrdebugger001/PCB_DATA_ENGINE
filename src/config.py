"""Configuration loading and path management for PCB_DATA_ENGINE."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


def get_project_root() -> Path:
    """Return the root directory of PCB_DATA_ENGINE."""
    return Path(__file__).resolve().parent.parent


class EngineConfig(BaseModel):
    """Central runtime configuration for PCB_DATA_ENGINE."""

    root_dir: Path = Field(default_factory=get_project_root)
    database_url: str = Field(default="")
    kicad_cli_path: str = Field(default="D:/pcb ds/tools/KiCad/10.0/bin/kicad-cli.exe")
    kicad_symbol_dir: str = Field(default="D:/pcb ds/tools/KiCad/10.0/share/kicad/symbols")
    kicad_footprint_dir: str = Field(default="D:/pcb ds/tools/KiCad/10.0/share/kicad/footprints")
    ngspice_path: str = Field(default="ngspice")
    ngspice_dll_path: str = Field(default="D:/pcb ds/tools/KiCad/10.0/bin/ngspice.dll")
    software_version: str = Field(default="0.2.0")
    schema_version: str = Field(default="2.0.0")

    def model_post_init(self, __context: Any) -> None:
        if not self.database_url:
            db_path = (self.root_dir / "database" / "pcb_data_engine.db").as_posix()
            self.database_url = f"sqlite:///{db_path}"

    @property
    def configs_dir(self) -> Path:
        return self.root_dir / "configs"

    @property
    def data_dir(self) -> Path:
        return self.root_dir / "data"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def external_raw_dir(self) -> Path:
        return self.raw_dir / "external"

    @property
    def staging_dir(self) -> Path:
        return self.data_dir / "staging"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def datasets_dir(self) -> Path:
        return self.data_dir / "datasets"

    @property
    def external_datasets_dir(self) -> Path:
        return self.datasets_dir / "external"

    @property
    def synthetic_dir(self) -> Path:
        return self.data_dir / "synthetic"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def manifests_dir(self) -> Path:
        return self.root_dir / "manifests"

    @property
    def external_manifests_dir(self) -> Path:
        return self.manifests_dir / "external"

    @property
    def reports_dir(self) -> Path:
        return self.root_dir / "reports"

    @property
    def logs_dir(self) -> Path:
        return self.root_dir / "logs"

    def load_yaml(self, relative_path: str) -> dict[str, Any]:
        target = self.configs_dir / relative_path
        with target.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}

    def load_source_registry(self) -> dict[str, Any]:
        target = self.configs_dir / "sources" / "source_registry.json"
        with target.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def load_competitor_sources(self) -> dict[str, Any]:
        return self.load_yaml("sources/competitor_sources.yaml")

    def load_licensing_policy(self) -> dict[str, Any]:
        return self.load_yaml("licenses/licensing_policy.yaml")

    def load_dataset_scope(self) -> dict[str, Any]:
        return self.load_yaml("generation/dataset_scope.yaml")

    def ensure_directories(self) -> None:
        """Ensure all required data and operational directories exist."""
        required = [
            self.raw_dir,
            self.external_raw_dir / "abijah_netlist_sft",
            self.external_raw_dir / "schgen",
            self.external_raw_dir / "open_schematics",
            self.external_raw_dir / "pcb_schemagen",
            self.external_raw_dir / "si7li",
            self.external_raw_dir / "pcbench",
            self.external_raw_dir / "pcbworld",
            self.external_raw_dir / "pcb_bench",
            self.external_raw_dir / "tscircuit",
            self.external_raw_dir / "masala_chai",
            self.external_raw_dir / "circuitlm",
            self.staging_dir / "extracted",
            self.staging_dir / "parsed",
            self.staging_dir / "normalized",
            self.staging_dir / "checkpoints",
            self.processed_dir / "circuit_ir",
            self.processed_dir / "component_records",
            self.processed_dir / "component_tool_use",
            self.processed_dir / "schematic_records",
            self.processed_dir / "pcb_records",
            self.processed_dir / "analog_records",
            self.datasets_dir / "components",
            self.datasets_dir / "schematics",
            self.datasets_dir / "circuit_generation",
            self.datasets_dir / "pcb_layout",
            self.datasets_dir / "analog",
            self.datasets_dir / "repair",
            self.datasets_dir / "annotations",
            self.datasets_dir / "evaluation",
            self.external_datasets_dir / "skidl_generation",
            self.external_datasets_dir / "netlist_json",
            self.external_datasets_dir / "component_tool_use",
            self.external_datasets_dir / "schematic_api_generation",
            self.external_datasets_dir / "open_schematics",
            self.external_datasets_dir / "benchmarks" / "pcb_schemagen",
            self.external_datasets_dir / "analog_spice",
            self.external_datasets_dir / "pcb_routing",
            self.external_datasets_dir / "pcb_routing_vision",
            self.external_datasets_dir / "pcb_reasoning_benchmark",
            self.artifacts_dir / "original_projects",
            self.artifacts_dir / "reconstructed_projects",
            self.artifacts_dir / "gerbers",
            self.artifacts_dir / "drill_files",
            self.artifacts_dir / "bom",
            self.artifacts_dir / "simulations",
            self.artifacts_dir / "reports",
            self.artifacts_dir / "images",
            self.manifests_dir,
            self.external_manifests_dir,
            self.reports_dir,
            self.logs_dir,
        ]
        for d in required:
            d.mkdir(parents=True, exist_ok=True)
