"""Tests for JSONL export, Parquet export, and manifest generation."""

from __future__ import annotations

import json

import pyarrow.parquet as pq

from src.annotation.annotator import CircuitAnnotator
from src.export.exporter import DatasetExporter
from src.partitioning.splitter import PartitionManager
from src.synthetic_generation.base import SyntheticPipeline
from src.synthetic_generation.generators import generate_sensor_breakout


def test_export_jsonl_parquet_and_manifests(temp_engine):
    cfg, repo = temp_engine
    syn = SyntheticPipeline(cfg, repo)
    ir, _ = generate_sensor_breakout(syn, seed=12)
    CircuitAnnotator(repo).annotate(ir)
    PartitionManager(repo).partition_all()

    manifests = DatasetExporter(cfg, repo).export_all()
    assert len(manifests) == 7
    assert (cfg.datasets_dir / "components" / "components.jsonl").exists()
    assert (cfg.datasets_dir / "components" / "components.parquet").exists()
    assert (cfg.manifests_dir / "component_intelligence_manifest.json").exists()

    table = pq.read_table(cfg.datasets_dir / "components" / "components.parquet")
    assert table.num_rows == 60
    man = json.loads((cfg.manifests_dir / "component_intelligence_manifest.json").read_text(encoding="utf-8"))
    assert "components.jsonl" in man["sha256_hashes"]
    assert "components.parquet" in man["sha256_hashes"]
