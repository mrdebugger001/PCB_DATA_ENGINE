"""Tests for deduplication and grouped partitioning."""

from __future__ import annotations

from src.deduplication.dedup import DeduplicationEngine
from src.partitioning.splitter import PartitionManager
from src.synthetic_generation.base import SyntheticPipeline
from src.synthetic_generation.generators import generate_analog_filter, generate_opamp_circuit


def test_dedup_and_grouped_partitioning(temp_engine):
    cfg, repo = temp_engine
    syn = SyntheticPipeline(cfg, repo)
    ir1, _ = generate_analog_filter(syn, seed=1)
    ir2, _ = generate_analog_filter(syn, seed=1)
    ir2.project_id = "syn_filter_dup"
    ir3, _ = generate_opamp_circuit(syn, seed=2)

    dedup = DeduplicationEngine(repo).deduplicate_projects([ir1, ir2, ir3])
    assert dedup["duplicate_count"] == 1
    assert dedup["canonical_count"] == 2

    part = PartitionManager(repo).partition_all()
    assert part["cross_partition_leakage_count"] == 0
