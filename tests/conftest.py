"""Shared pytest fixtures for isolated temporary DB and workspace tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from database.models.base import get_session_factory, init_db
from database.repositories.registry_repo import RegistryRepository
from src.component_registry.registry import ComponentRegistryService
from src.config import EngineConfig


@pytest.fixture()
def temp_engine(tmp_path: Path) -> tuple[EngineConfig, RegistryRepository]:
    """Create an isolated temporary EngineConfig and SQLite database."""
    db_path = (tmp_path / "test_engine.db").as_posix()
    cfg = EngineConfig(root_dir=tmp_path, database_url=f"sqlite:///{db_path}")
    # Copy configs from real repo root so policy/registry files are available
    real_configs = Path(__file__).resolve().parent.parent / "configs"
    for item in real_configs.rglob("*"):
        if item.is_file():
            rel = item.relative_to(real_configs)
            dest = cfg.configs_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(item.read_bytes())

    cfg.ensure_directories()
    engine = init_db(cfg.database_url)
    session = get_session_factory(engine)()
    repo = RegistryRepository(session)
    repo.sync_sources_from_registry(cfg.load_source_registry())
    ComponentRegistryService(repo).seed_golden_library()
    return cfg, repo
