"""Tests for source acquisition, license gating, and pipeline recovery/resume."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.ingestion.license_gate import LicenseGateError
from src.ingestion.pipeline import IngestionManager


def test_license_gate_blocks_review_required(temp_engine):
    cfg, repo = temp_engine
    mgr = IngestionManager(cfg, repo)
    with pytest.raises(LicenseGateError):
        mgr.ingest("lcsc_components")


def test_ingestion_resume_and_duplicate_avoidance(temp_engine, tmp_path: Path):
    cfg, repo = temp_engine
    sample_dir = tmp_path / "input_kicad"
    sample_dir.mkdir()
    (sample_dir / "board.kicad_sch").write_text("(kicad_sch (version 20231120))", encoding="utf-8")

    mgr = IngestionManager(cfg, repo)
    first = mgr.ingest("open_schematics", local_input=sample_dir, resume=True)
    assert first.accepted_count == 1
    assert first.skipped_duplicates == 0

    second = mgr.ingest("open_schematics", local_input=sample_dir, resume=True)
    assert second.resumed_from_checkpoint is True
    assert second.accepted_count == 0
    assert second.skipped_duplicates == 1
