"""Searchable component database service."""

from __future__ import annotations

from database.models.entities import ComponentRecord
from database.repositories.registry_repo import RegistryRepository
from src.component_registry.golden_library import build_golden_components
from src.component_registry.schemas import ComponentSpec


class ComponentRegistryService:
    """Manages golden and extracted electronic components in the database."""

    def __init__(self, repo: RegistryRepository) -> None:
        self.repo = repo

    def seed_golden_library(self) -> list[ComponentRecord]:
        """Seed all 60 verified golden components into the database."""
        records: list[ComponentRecord] = []
        for spec in build_golden_components():
            records.append(self.register_component(spec))
        return records

    def register_component(self, spec: ComponentSpec) -> ComponentRecord:
        payload = {
            "component_id": spec.component_id,
            "mpn": spec.mpn,
            "manufacturer": spec.manufacturer,
            "category": spec.category,
            "description": spec.description,
            "distributor_sku": spec.distributor_sku,
            "package_type": spec.package_type,
            "electrical_info": spec.electrical_info.model_dump(),
            "physical_info": spec.physical_info.model_dump(),
            "kicad_refs": spec.kicad_refs.model_dump(),
            "pin_mappings": [pm.model_dump(mode="json") for pm in spec.pin_mappings],
            "datasheet_url": spec.datasheet_url,
            "datasheet_artifact_id": spec.datasheet_artifact_id,
            "datasheet_revision": spec.datasheet_revision,
            "extraction_source": spec.extraction_source,
            "verification_status": spec.verification_status,
            "source_id": spec.source_id,
        }
        return self.repo.upsert_component(payload)

    def search(
        self,
        category: str | None = None,
        mpn_query: str | None = None,
        verified_only: bool = False,
    ) -> list[ComponentRecord]:
        return self.repo.search_components(category=category, mpn_query=mpn_query, verified_only=verified_only)
