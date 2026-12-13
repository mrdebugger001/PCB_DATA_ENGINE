"""Component normalizer mapping diverse identifiers to canonical component records."""

from __future__ import annotations

from database.models.entities import ComponentRecord
from database.repositories.registry_repo import RegistryRepository


class ComponentNormalizer:
    """Resolves component references/values to verified ComponentRecords without losing original identity."""

    def __init__(self, repo: RegistryRepository) -> None:
        self.repo = repo
        self._cache: list[ComponentRecord] | None = None
        self._by_key: dict[str, ComponentRecord] = {}
        self._by_res: dict[str, ComponentRecord] = {}
        self._by_cap: dict[str, ComponentRecord] = {}
        self._by_ind: dict[str, ComponentRecord] = {}

    def _load(self) -> list[ComponentRecord]:
        if self._cache is None:
            self._cache = self.repo.search_components(verified_only=False)
            for comp in self._cache:
                self._by_key.setdefault(comp.mpn.lower(), comp)
                self._by_key.setdefault(comp.component_id.lower(), comp)
                chars = (comp.electrical_info or {}).get("characteristics", {})
                if chars.get("resistance"):
                    self._by_res.setdefault(str(chars["resistance"]).lower(), comp)
                if chars.get("capacitance"):
                    self._by_cap.setdefault(str(chars["capacitance"]).lower(), comp)
                if chars.get("inductance"):
                    self._by_ind.setdefault(str(chars["inductance"]).lower(), comp)
        return self._cache

    def resolve(self, value: str, lib_id: str = "", footprint: str = "") -> ComponentRecord | None:
        comps = self._load()
        val_low = value.strip().lower()
        if not val_low:
            return None
        if val_low in self._by_key:
            return self._by_key[val_low]

        lib_low = lib_id.strip().lower()
        fp_low = footprint.strip().lower()
        if val_low in self._by_res and ("r_" in lib_low or "resistor" in fp_low or "device:r" in lib_low):
            return self._by_res[val_low]
        if val_low in self._by_cap and ("c_" in lib_low or "capacitor" in fp_low or "device:c" in lib_low):
            return self._by_cap[val_low]
        if val_low in self._by_ind and ("l_" in lib_low or "inductor" in fp_low or "device:l" in lib_low):
            return self._by_ind[val_low]

        for comp in comps:
            if val_low in comp.mpn.lower():
                return comp
        return None
