"""Deduplication engine using SHA-256, netlist/graph fingerprints, topology, and prompts."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from database.repositories.registry_repo import RegistryRepository
from src.circuit_ir.schemas import ProjectIR
from src.graph_engine.bipartite import compute_graph_fingerprint


def compute_netlist_fingerprint(ir: ProjectIR) -> str:
    """Compute canonical SHA-256 fingerprint of sorted net-to-pin sets."""
    net_map: dict[str, list[str]] = {}
    for c in ir.connections:
        net_map.setdefault(c.net_name, [])
        for ep in (f"{c.from_ref}.{c.from_pin}", f"{c.to_ref}.{c.to_pin}"):
            if ep not in net_map[c.net_name]:
                net_map[c.net_name].append(ep)
    canonical = sorted((k, sorted(v)) for k, v in net_map.items())
    return hashlib.sha256(json.dumps(canonical).encode("utf-8")).hexdigest()


def component_topology_similarity(ir_a: ProjectIR, ir_b: ProjectIR) -> float:
    """Compute Jaccard similarity of canonical component sets."""
    set_a = {c.canonical_id or c.value for c in ir_a.components}
    set_b = {c.canonical_id or c.value for c in ir_b.components}
    if not set_a and not set_b:
        return 1.0
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


class DeduplicationEngine:
    """Groups equivalent projects under one canonical record while preserving all source records."""

    def __init__(self, repo: RegistryRepository) -> None:
        self.repo = repo

    def deduplicate_projects(self, ir_list: list[ProjectIR]) -> dict[str, Any]:
        seen_by_graph: dict[str, str] = {}
        duplicates: list[dict[str, str]] = []
        canonical_count = 0

        for ir in ir_list:
            net_fp = compute_netlist_fingerprint(ir)
            graph_fp = compute_graph_fingerprint(ir)
            if graph_fp in seen_by_graph:
                canon_id = seen_by_graph[graph_fp]
                is_canon = False
                duplicates.append({"project_id": ir.project_id, "canonical_project_id": canon_id, "graph_fp": graph_fp})
            else:
                canon_id = ir.project_id
                seen_by_graph[graph_fp] = canon_id
                is_canon = True
                canonical_count += 1

            self.repo.upsert_project({
                "project_id": ir.project_id,
                "project_name": ir.project_name,
                "family_id": ir.family_id,
                "source_id": ir.source_id,
                "netlist_fingerprint": net_fp,
                "graph_fingerprint": graph_fp,
                "is_canonical": is_canon,
                "canonical_project_id": canon_id,
            })

        return {
            "total_projects": len(ir_list),
            "canonical_count": canonical_count,
            "duplicate_count": len(duplicates),
            "duplicates": duplicates,
        }

    def detect_duplicate_prompts(self, prompts: list[tuple[str, str]]) -> list[dict[str, str]]:
        seen: dict[str, str] = {}
        dups: list[dict[str, str]] = []
        for pid, text in prompts:
            norm = " ".join(text.lower().split())
            h = hashlib.sha256(norm.encode("utf-8")).hexdigest()
            if h in seen:
                dups.append({"project_id": pid, "duplicate_of": seen[h], "prompt_sha256": h})
            else:
                seen[h] = pid
        return dups
