"""Datasheet PDF and metadata extractor with page-level provenance."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from pypdf import PdfReader

from src.storage import ArtifactStore


class ExtractedDatasheetData(BaseModel):
    mpn: str
    datasheet_url: str | None = None
    datasheet_artifact_id: str | None = None
    page_count: int = 0
    pin_configuration_tables: list[dict[str, Any]] = Field(default_factory=list)
    electrical_specifications: dict[str, Any] = Field(default_factory=dict)
    recommended_operating_conditions: dict[str, Any] = Field(default_factory=dict)
    application_circuits: list[dict[str, Any]] = Field(default_factory=list)
    external_component_requirements: list[str] = Field(default_factory=list)
    decoupling_guidance: list[dict[str, Any]] = Field(default_factory=list)
    package_information: dict[str, Any] = Field(default_factory=dict)
    unverified_fields: list[str] = Field(default_factory=list)


class DatasheetExtractor:
    """Extracts structured specifications from PDF datasheets without fabricating missing values."""

    def __init__(self, artifact_store: ArtifactStore, output_dir: Path) -> None:
        self.artifact_store = artifact_store
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def extract_from_pdf(
        self,
        pdf_path: Path,
        mpn: str,
        source_id: str = "local_golden_kicad",
        datasheet_url: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ExtractedDatasheetData:
        """Store original PDF as immutable artifact and extract structured fields with page references."""
        artifact = self.artifact_store.store_immutable_file(
            source_file=pdf_path,
            source_id=source_id,
            category_subdir="original_projects",
            detected_format="pdf",
        )

        reader = PdfReader(str(pdf_path))
        result = ExtractedDatasheetData(
            mpn=mpn,
            datasheet_url=datasheet_url,
            datasheet_artifact_id=artifact.artifact_id,
            page_count=len(reader.pages),
        )

        for page_idx, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            self._scan_page_text(text, page_idx, result)

        if metadata:
            if "package" in metadata:
                result.package_information["declared_package"] = metadata["package"]

        # Explicitly mark unverified fields rather than guessing
        if not result.pin_configuration_tables:
            result.unverified_fields.append("pin_configuration_tables")
        if not result.electrical_specifications:
            result.unverified_fields.append("electrical_specifications")
        if not result.recommended_operating_conditions:
            result.unverified_fields.append("recommended_operating_conditions")
        if not result.package_information:
            result.unverified_fields.append("package_information")

        out_json = self.output_dir / f"{mpn.replace('/', '_')}_datasheet.json"
        out_json.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        return result

    def _scan_page_text(self, text: str, page_num: int, out: ExtractedDatasheetData) -> None:
        # Voltage range pattern
        for m in re.finditer(r"(\d+(?:\.\d+)?)\s*V\s*to\s*(\d+(?:\.\d+)?)\s*V", text, re.IGNORECASE):
            out.recommended_operating_conditions.setdefault("voltage_ranges", []).append(
                {"value": f"{m.group(1)}V to {m.group(2)}V", "page": page_num}
            )
        # Decoupling / capacitor guidance
        for line in text.splitlines():
            low = line.lower()
            if "decoupl" in low or "bypass" in low or ("capacitor" in low and ("uf" in low or "nf" in low)):
                out.decoupling_guidance.append({"text": line.strip(), "page": page_num})
            if "pin" in low and any(tok in low for tok in ("vcc", "vin", "vout", "gnd", "sda", "scl", "en")):
                out.pin_configuration_tables.append({"raw_line": line.strip(), "page": page_num})
            if any(tok in low for tok in ("dropout", "quiescent", "thermal", "output current", "operating temperature")):
                key = f"page_{page_num}_spec_{len(out.electrical_specifications) + 1}"
                out.electrical_specifications[key] = {"text": line.strip(), "page": page_num}
            if any(tok in low for tok in ("sot-223", "sot-23", "soic-8", "qfn", "lqfp")):
                out.package_information.setdefault("mentions", []).append({"text": line.strip(), "page": page_num})
            if "application circuit" in low or "typical application" in low:
                out.application_circuits.append({"title": line.strip(), "page": page_num})
