"""Ingestion pipeline orchestrating independent source adapters."""

from __future__ import annotations

from pathlib import Path

from database.repositories.registry_repo import RegistryRepository
from src.config import EngineConfig
from src.source_adapters.abijah_netlist_sft_adapter import AbijahNetlistSftAdapter
from src.source_adapters.base import BaseSourceAdapter, ImportSummary
from src.source_adapters.circuitlm_reference_adapter import CircuitLmReferenceAdapter
from src.source_adapters.kicad_library_adapter import KicadLibraryAdapter
from src.source_adapters.kicad_netlist_adapter import KicadNetlistAdapter
from src.source_adapters.lcsc_adapter import LcscAdapter
from src.source_adapters.masala_chai_adapter import MasalaChaiAdapter
from src.source_adapters.masala_chai_status_adapter import MasalaChaiStatusAdapter
from src.source_adapters.openschematics_adapter import OpenSchematicsAdapter
from src.source_adapters.openschematics_external_adapter import OpenSchematicsExternalAdapter
from src.source_adapters.pcb_bench_adapter import PcbBenchAdapter
from src.source_adapters.pcb_schemagen_benchmark_adapter import PcbSchemaGenBenchmarkAdapter
from src.source_adapters.pcbbench_qa_adapter import PcbBenchQaAdapter
from src.source_adapters.pcbench_routing_adapter import PcbenchRoutingAdapter
from src.source_adapters.pcbworld_adapter import PcbWorldAdapter, PcbWorldExternalAdapter
from src.source_adapters.schgen_adapter import SchGenAdapter
from src.source_adapters.schgen_dataset_adapter import SchGenDatasetAdapter
from src.source_adapters.si7li_adapter import Si7liAdapter
from src.source_adapters.si7li_analog_adapter import Si7liAnalogAdapter
from src.source_adapters.tscircuit_adapter import TscircuitAdapter
from src.source_adapters.tscircuit_routing_adapter import TscircuitRoutingAdapter

ADAPTER_REGISTRY: dict[str, type[BaseSourceAdapter]] = {
    # Legacy Phase 0-11 adapters (kept intact for backward compatibility)
    "open_schematics": OpenSchematicsAdapter,
    "kicad_netlist": KicadNetlistAdapter,
    "schgen": SchGenDatasetAdapter,
    "pcbworld": PcbWorldAdapter,
    "pcb_bench": PcbBenchAdapter,
    "masala_chai": MasalaChaiAdapter,
    "si7li_ltspice": Si7liAdapter,
    "tscircuit_routing": TscircuitAdapter,
    "kicad_libraries": KicadLibraryAdapter,
    "lcsc_components": LcscAdapter,
    # V2 External Dataset Integration adapters (EX-02)
    "abijah_netlist_sft": AbijahNetlistSftAdapter,
    "schgen_dataset": SchGenDatasetAdapter,
    "open_schematics_external": OpenSchematicsExternalAdapter,
    "pcb_schemagen_v2": PcbSchemaGenBenchmarkAdapter,
    "si7li_analog": Si7liAnalogAdapter,
    "masala_chai_status": MasalaChaiStatusAdapter,
    "pcbench_routing": PcbenchRoutingAdapter,
    "pcbworld_external": PcbWorldExternalAdapter,
    "pcb_bench_qa": PcbBenchQaAdapter,
    "tscircuit_z01": TscircuitRoutingAdapter,
    "circuitlm_reference": CircuitLmReferenceAdapter,
}


class IngestionManager:
    """Runs source adapters and enforces licensing and provenance."""

    def __init__(self, config: EngineConfig, repo: RegistryRepository) -> None:
        self.config = config
        self.repo = repo

    def get_adapter(self, source_id: str) -> BaseSourceAdapter:
        cls = ADAPTER_REGISTRY.get(source_id)
        if cls is None:
            raise KeyError(f"No adapter registered for source_id='{source_id}'")
        return cls(self.config, self.repo)

    def ingest(
        self,
        source_id: str,
        local_input: Path | None = None,
        limit: int | None = None,
        resume: bool = True,
    ) -> ImportSummary:
        adapter = self.get_adapter(source_id)
        return adapter.run_import(local_input=local_input, limit=limit, resume=resume)
