"""Typer CLI entrypoint for PCB_DATA_ENGINE."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from database.models.base import get_session_factory, init_db
from database.repositories.registry_repo import RegistryRepository
from src.component_registry.registry import ComponentRegistryService
from src.config import EngineConfig
from src.deduplication.cross_source import CrossSourceDeduplicator
from src.export.exporter import DatasetExporter
from src.external_pipelines.abijah_processor import process_abijah_dataset
from src.external_pipelines.acquisition_runner import run_external_acquisition
from src.external_pipelines.core_sync import enrich_component_database, sync_verified_external_to_core_datasets
from src.external_pipelines.external_exporter import ExternalDatasetExporter
from src.external_pipelines.openschematics_processor import process_open_schematics_selective
from src.external_pipelines.pcb_schemagen_processor import process_pcb_schemagen_benchmarks
from src.external_pipelines.routing_processor import process_routing_datasets
from src.external_pipelines.schgen_processor import process_schgen_dataset
from src.external_pipelines.si7li_processor import process_si7li_analog
from src.cli.viewer import (
    DATASET_ALIASES,
    inspect_dataset_file,
    launch_sqlite_web,
    query_sqlite_table,
    render_database_overview,
    run_readonly_sql,
)
from src.ingestion.competitor_registry import sync_competitor_sources
from src.ingestion.pipeline import IngestionManager

app = typer.Typer(help="PCB_DATA_ENGINE — Autonomous PCB Design AI Dataset Pipeline")


def _ctx():
    cfg = EngineConfig()
    cfg.ensure_directories()
    eng = init_db(cfg.database_url)
    sess = get_session_factory(eng)()
    repo = RegistryRepository(sess)
    return cfg, repo


@app.command("init")
def cmd_init() -> None:
    """Initialize directories, database, source registry, and golden components."""
    cfg, repo = _ctx()
    synced = repo.sync_sources_from_registry(cfg.load_source_registry())
    comps = ComponentRegistryService(repo).seed_golden_library()
    typer.echo(f"Initialized PCB_DATA_ENGINE: {len(synced)} sources, {len(comps)} golden components.")


@app.command("ingest")
def cmd_ingest(
    source_id: str = typer.Argument(..., help="Registered source_id to ingest"),
    local_input: Path | None = typer.Option(None, help="Optional local directory or file"),
    limit: int | None = typer.Option(None, help="Maximum files/rows to ingest"),
) -> None:
    """Run an independent source adapter with license gating and SHA-256 preservation."""
    cfg, repo = _ctx()
    summary = IngestionManager(cfg, repo).ingest(source_id, local_input=local_input, limit=limit)
    typer.echo(summary.model_dump_json(indent=2))


@app.command("export")
def cmd_export() -> None:
    """Export all 7 independent datasets to JSONL, Parquet, and manifests."""
    cfg, repo = _ctx()
    manifests = DatasetExporter(cfg, repo).export_all()
    typer.echo(json.dumps({k: v["record_count"] for k, v in manifests.items()}, indent=2))


@app.command("sync-external")
def cmd_sync_external() -> None:
    """Sync EX-01 competitor_sources.yaml into the database."""
    cfg, repo = _ctx()
    entries = sync_competitor_sources(cfg.configs_dir / "sources" / "competitor_sources.yaml", repo)
    typer.echo(f"Synced {len(entries)} competitor sources.")


@app.command("acquire-external")
def cmd_acquire_external(
    source_id: str | None = typer.Option(None, help="Optional single external source_id"),
    resume: bool = typer.Option(True, help="Resume from checkpoints"),
) -> None:
    """Run EX-02 resumable external dataset acquisition."""
    cfg, repo = _ctx()
    sids = [source_id] if source_id else None
    rep = run_external_acquisition(cfg, repo, source_ids=sids, resume=resume)
    typer.echo(json.dumps(rep, indent=2))


@app.command("expand-external")
def cmd_expand_external(
    skidl_target: int = typer.Option(6500, help="Target verified unique SKiDL examples"),
    max_seq_len: int = typer.Option(1536, help="RTX 4060 max sequence length filter"),
) -> None:
    """Run the full EX-03..EX-10 processing, deduplication, and export pipeline."""
    cfg, repo = _ctx()
    res = {
        "components": enrich_component_database(cfg, repo),
        "abijah": process_abijah_dataset(cfg, repo, sandbox_target_count=skidl_target, max_seq_tokens=max_seq_len),
        "schgen": process_schgen_dataset(cfg, repo, max_seq_tokens=max_seq_len),
        "open_schematics": process_open_schematics_selective(cfg, repo),
        "pcb_schemagen": process_pcb_schemagen_benchmarks(cfg, repo),
        "si7li": process_si7li_analog(cfg, repo),
        "routing": process_routing_datasets(cfg, repo),
        "deduplication": CrossSourceDeduplicator(cfg, repo).run(),
        "external_exports": ExternalDatasetExporter(cfg, repo).export_all(max_seq_len=max_seq_len),
        "core_sync": sync_verified_external_to_core_datasets(cfg, repo),
    }
    typer.echo(json.dumps(res, indent=2))


@app.command("db-summary")
def cmd_db_summary(
    fmt: str = typer.Option("rich", "--format", "-f", help="Output format: rich, markdown, grid, csv, json"),
    save_html: Path | None = typer.Option(None, help="Save formatted HTML dashboard to file"),
    save_markdown: Path | None = typer.Option(None, help="Save formatted Markdown tables to file"),
) -> None:
    """Display the entire SQLite DB, sources, splits, manifests, and tokens in formatted tables."""
    cfg = EngineConfig()
    render_database_overview(cfg, fmt=fmt, save_html=save_html, save_markdown=save_markdown, print_output=True)


@app.command("db-table")
def cmd_db_table(
    table: str = typer.Argument(..., help="SQLite table name (e.g. sources, projects, components, external_lineage)"),
    limit: int = typer.Option(25, help="Rows to show"),
    offset: int = typer.Option(0, help="Row offset"),
    columns: str | None = typer.Option(None, help="Comma-separated column list"),
    where: str | None = typer.Option(None, help="Optional SQL WHERE clause"),
    fmt: str = typer.Option("rich", "--format", "-f", help="Output format: rich, markdown, grid, csv, json"),
    full: bool = typer.Option(False, help="Do not truncate long cell text"),
) -> None:
    """View rows from any SQLite table in a formatted table."""
    from rich.console import Console

    cfg = EngineConfig()
    cols = [c.strip() for c in columns.split(",") if c.strip()] if columns else None
    console = Console(width=150) if fmt == "rich" else None
    rendered = query_sqlite_table(
        cfg,
        table,
        limit=limit,
        offset=offset,
        columns=cols,
        where=where,
        fmt=fmt,
        max_col_width=None if full else 52,
        console=console,
    )
    if fmt != "rich":
        typer.echo(rendered)


@app.command("db-query")
def cmd_db_query(
    sql: str = typer.Argument(..., help="Read-only SQL SELECT/WITH/PRAGMA query"),
    fmt: str = typer.Option("rich", "--format", "-f", help="Output format: rich, markdown, grid, csv, json"),
    full: bool = typer.Option(False, help="Do not truncate long cell text"),
) -> None:
    """Execute a read-only SQL query and format results as a table."""
    from rich.console import Console

    cfg = EngineConfig()
    console = Console(width=150) if fmt == "rich" else None
    rendered = run_readonly_sql(cfg, sql, fmt=fmt, max_col_width=None if full else 52, console=console)
    if fmt != "rich":
        typer.echo(rendered)


@app.command("dataset-view")
def cmd_dataset_view(
    dataset: str = typer.Argument(
        "skidl_rtx4060",
        help=f"Dataset alias ({', '.join(sorted(DATASET_ALIASES.keys())[:8])}, ...) or .parquet/.jsonl path",
    ),
    limit: int = typer.Option(15, help="Rows to display"),
    offset: int = typer.Option(0, help="Row offset"),
    columns: str | None = typer.Option(None, help="Comma-separated column list"),
    fmt: str = typer.Option("rich", "--format", "-f", help="Output format: rich, markdown, grid, csv, json"),
    full: bool = typer.Option(False, help="Do not truncate long cell text"),
) -> None:
    """Stream-inspect any Parquet or JSONL dataset in a formatted table without loading into RAM."""
    from rich.console import Console

    cfg = EngineConfig()
    cols = [c.strip() for c in columns.split(",") if c.strip()] if columns else None
    console = Console(width=150) if fmt == "rich" else None
    rendered = inspect_dataset_file(
        cfg,
        dataset,
        limit=limit,
        offset=offset,
        columns=cols,
        fmt=fmt,
        max_col_width=None if full else 52,
        console=console,
    )
    if fmt != "rich":
        typer.echo(rendered)


@app.command("db-web")
def cmd_db_web(
    host: str = typer.Option("127.0.0.1", help="Bind host"),
    port: int = typer.Option(8080, help="HTTP port"),
    browser: bool = typer.Option(True, "--browser/--no-browser", help="Open web browser automatically"),
    readonly: bool = typer.Option(True, "--readonly/--writable", help="Open SQLite in read-only mode"),
) -> None:
    """Launch sqlite-web browser UI for interactive visual browsing of database/pcb_data_engine.db."""
    cfg = EngineConfig()
    mode = "READ-ONLY" if readonly else "READ-WRITE"
    typer.echo(f"Launching sqlite-web ({mode}) at http://{host}:{port} ...")
    code = launch_sqlite_web(cfg, host=host, port=port, open_browser=browser, readonly=readonly)
    if code != 0:
        raise typer.Exit(code)


if __name__ == "__main__":
    app()
