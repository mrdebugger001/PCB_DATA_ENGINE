"""Tests for SKiDL conversion."""

from __future__ import annotations

from pathlib import Path

from src.skidl_conversion.converter import project_ir_to_skidl
from src.synthetic_generation.base import SyntheticPipeline
from src.synthetic_generation.generators import generate_analog_filter


def test_skidl_conversion_generates_valid_python(temp_engine, tmp_path: Path):
    cfg, repo = temp_engine
    syn = SyntheticPipeline(cfg, repo)
    ir, _ = generate_analog_filter(syn, seed=7)
    out = tmp_path / "filter_skidl.py"
    project_ir_to_skidl(ir, out)
    text = out.read_text(encoding="utf-8")
    assert "def build_circuit():" in text
    assert 'Net("VOUT_FILT")' in text
    compile(text, str(out), "exec")
