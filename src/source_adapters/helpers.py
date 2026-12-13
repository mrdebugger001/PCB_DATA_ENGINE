"""Shared acquisition helpers for source adapters (local, HuggingFace, HTTP)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def collect_local_files(directory: Path, extensions: tuple[str, ...], limit: int | None = None) -> list[Path]:
    """Collect files matching extensions from a local directory."""
    if not directory.exists():
        return []
    if directory.is_file():
        return [directory]
    matched = [
        p for p in sorted(directory.rglob("*"))
        if p.is_file() and (not extensions or p.suffix.lower() in extensions)
    ]
    return matched[:limit] if limit is not None else matched


def fetch_huggingface_sample(
    repo_id: str,
    output_jsonl: Path,
    split: str = "train",
    limit: int = 25,
    token: str | None = None,
) -> Path:
    """Stream a bounded sample from Hugging Face Hub into a local JSONL file."""
    from datasets import load_dataset

    ds = load_dataset(repo_id, split=split, streaming=True, token=token)
    output_jsonl.parent.mkdir(parents=True, exist_ok=True)
    with output_jsonl.open("w", encoding="utf-8") as fh:
        for idx, row in enumerate(ds):
            if idx >= limit:
                break
            fh.write(json.dumps(row, default=str) + "\n")
    return output_jsonl
