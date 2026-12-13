"""Licensing policy enforcement for source ingestion and dataset export."""

from __future__ import annotations

from typing import Any

from database.models.entities import SourceRecord


class LicenseGateError(PermissionError):
    """Raised when a source violates the licensing policy."""


class LicenseGate:
    """Evaluates source licensing status against licensing_policy.yaml."""

    def __init__(self, policy: dict[str, Any]) -> None:
        self.statuses: dict[str, dict[str, Any]] = policy.get("statuses", {})
        self.rules: dict[str, Any] = policy.get("enforcement_rules", {})

    def can_ingest(self, source: SourceRecord) -> bool:
        status_cfg = self.statuses.get(source.licensing_status, {})
        return bool(status_cfg.get("allow_ingestion", False))

    def can_redistribute(self, source: SourceRecord) -> bool:
        status_cfg = self.statuses.get(source.licensing_status, {})
        return bool(status_cfg.get("allow_redistribution", False)) and source.redistribution_permission

    def can_use_for_unrestricted_training(self, source: SourceRecord) -> bool:
        """Allow unrestricted downstream training only when status is APPROVED or APPROVED_WITH_CONDITIONS."""
        return source.licensing_status in {"APPROVED", "APPROVED_WITH_CONDITIONS"} and self.can_ingest(source)

    def can_use_for_evaluation_only(self, source: SourceRecord) -> bool:
        """Allow isolated evaluation/research when ingestion is permitted by licensing_policy.yaml."""
        return self.can_ingest(source)

    def require_ingestion_allowed(self, source: SourceRecord) -> None:
        if not self.can_ingest(source):
            raise LicenseGateError(
                f"Source '{source.source_id}' has licensing_status='{source.licensing_status}', "
                "which is blocked from ingestion until reviewed/approved."
            )

    def require_unrestricted_training_allowed(self, source: SourceRecord) -> None:
        if not self.can_use_for_unrestricted_training(source):
            raise LicenseGateError(
                f"Source '{source.source_id}' (licensing_status='{source.licensing_status}') "
                "cannot enter unrestricted downstream training collections."
            )

    def summarize_attribution(self, source: SourceRecord) -> dict[str, Any]:
        return {
            "source_id": source.source_id,
            "dataset_name": source.dataset_name,
            "licence_type": source.licence_type,
            "licensing_status": source.licensing_status,
            "attribution_requirements": source.attribution_requirements,
            "original_url": source.original_url,
            "source_version": source.source_version,
            "source_commit": source.source_commit,
        }
