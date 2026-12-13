"""Reproducible grouped dataset partitioning (80/10/10 by family + sealed evaluation)."""

from __future__ import annotations

import hashlib
from typing import Any

from database.repositories.registry_repo import RegistryRepository


def assign_split_for_family(family_id: str, train_ratio: float = 0.80, val_ratio: float = 0.10) -> str:
    """Deterministically assign a family_id to train, validation, or test."""
    digest = hashlib.sha256(family_id.encode("utf-8")).hexdigest()
    bucket = int(digest[:8], 16) / 0xFFFFFFFF
    if bucket < train_ratio:
        return "train"
    if bucket < train_ratio + val_ratio:
        return "validation"
    return "test"


class PartitionManager:
    """Assigns persistent splits grouped by family_id and checks for source/duplicate leakage."""

    def __init__(self, repo: RegistryRepository) -> None:
        self.repo = repo

    def partition_all(self, evaluation_family_ids: set[str] | None = None) -> dict[str, Any]:
        eval_fams = evaluation_family_ids or {"evaluation_benchmark"}
        projects = self.repo.list_projects()
        ordered = sorted(
            projects,
            key=lambda p: (
                0 if (p.family_id in eval_fams or p.source_id == "pcb_bench") else 1,
                0 if p.is_canonical else 1,
                p.project_id,
            ),
        )
        counts = {"train": 0, "validation": 0, "test": 0, "evaluation": 0}
        family_splits: dict[str, str] = {}
        fp_target_split: dict[str, str] = {}
        updates: list[dict[str, Any]] = []

        for proj in ordered:
            is_eval = proj.family_id in eval_fams or proj.source_id == "pcb_bench"
            if is_eval:
                split = "evaluation"
            elif proj.graph_fingerprint and proj.graph_fingerprint in fp_target_split:
                split = fp_target_split[proj.graph_fingerprint]
            elif proj.family_id in family_splits:
                split = family_splits[proj.family_id]
            else:
                split = assign_split_for_family(proj.family_id)

            family_splits.setdefault(proj.family_id, split)
            if proj.graph_fingerprint:
                fp_target_split.setdefault(proj.graph_fingerprint, split)
            counts[split] += 1
            updates.append({
                "project_id": proj.project_id,
                "partition_split": split,
            })

        for idx in range(0, len(updates), 500):
            self.repo.bulk_upsert_projects(updates[idx : idx + 500])

        # Verify no canonical graph fingerprint crosses train/val/test
        fp_splits: dict[str, set[str]] = {}
        for proj in self.repo.list_projects():
            if proj.graph_fingerprint and proj.partition_split:
                fp_splits.setdefault(proj.graph_fingerprint, set()).add(proj.partition_split)
        leakage = {fp: sorted(sp) for fp, sp in fp_splits.items() if len(sp) > 1}

        return {
            "partition_counts": counts,
            "family_count": len(family_splits),
            "cross_partition_leakage_count": len(leakage),
            "leakage_details": leakage,
        }
