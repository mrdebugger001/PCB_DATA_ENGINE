"""Formatted CLI database, manifest, and dataset table viewer for PCB_DATA_ENGINE."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from tabulate import tabulate

from src.config import EngineConfig

DATASET_ALIASES: dict[str, str] = {
    "components": "data/datasets/components/components.parquet",
    "schematics": "data/datasets/schematics/schematics.parquet",
    "pcb_layout": "data/datasets/pcb_layout/pcb_layout.parquet",
    "analog": "data/datasets/analog/analog.parquet",
    "repair": "data/datasets/repair/repair.parquet",
    "annotations": "data/datasets/annotations/annotations.parquet",
    "evaluation": "data/datasets/evaluation/evaluation.parquet",
    "skidl": "data/datasets/external/skidl_generation/skidl_generation.parquet",
    "skidl_rtx4060": "data/datasets/external/skidl_generation/skidl_generation_rtx4060_1536.parquet",
    "skidl_long": "data/datasets/external/skidl_generation/skidl_generation_long_context.parquet",
    "netlist_json": "data/datasets/external/netlist_json/netlist_json.parquet",
    "schgen": "data/datasets/external/schematic_api_generation/schematic_api_generation.parquet",
    "schgen_rtx4060": "data/datasets/external/schematic_api_generation/schematic_api_generation_rtx4060_1536.parquet",
    "tool_use": "data/datasets/external/component_tool_use/component_tool_use.parquet",
    "analog_spice": "data/datasets/external/analog_spice/analog_spice.parquet",
    "routing": "data/datasets/external/pcb_routing/pcb_routing.parquet",
    "routing_vision": "data/datasets/external/pcb_routing_vision/pcb_routing_vision.parquet",
    "open_schematics": "data/datasets/external/open_schematics/open_schematics_projects.parquet",
    "pcbbench": "data/datasets/external/benchmarks/pcb_schemagen/pcbbench_62.jsonl",
    "ose165": "data/datasets/external/benchmarks/pcb_schemagen/open_schematics_eval_165.jsonl",
    "dev_benchmark": "data/datasets/external/benchmarks/pcb_schemagen/dev_benchmark.jsonl",
    "sealed_eval": "data/datasets/external/benchmarks/pcb_schemagen/sealed_eval_benchmark.jsonl",
}


def resolve_sqlite_path(config: EngineConfig) -> Path:
    """Resolve local SQLite file path from EngineConfig.database_url."""
    url = config.database_url
    if url.startswith("sqlite:///"):
        return Path(url[len("sqlite:///") :]).resolve()
    raise ValueError(f"Unsupported non-SQLite database URL for viewer: {url}")


def _readonly_connect(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _truncate_cell(value: Any, max_len: int | None = 52) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        text_val = json.dumps(value, ensure_ascii=False)
    else:
        text_val = str(value).replace("\r\n", " ").replace("\n", " ")
    if max_len is not None and len(text_val) > max_len:
        return text_val[: max_len - 3] + "..."
    return text_val


def format_table_output(
    columns: list[str],
    rows: list[list[Any]],
    title: str,
    fmt: str = "rich",
    max_col_width: int | None = 52,
    console: Console | None = None,
) -> str:
    """Render tabular rows in rich, markdown, grid, csv, or json format."""
    norm_fmt = fmt.lower().strip()
    if norm_fmt == "json":
        objs = [dict(zip(columns, row)) for row in rows]
        out = json.dumps(objs, indent=2, default=str, ensure_ascii=False)
        if console is not None:
            console.print(out)
        return out

    if norm_fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_truncate_cell(v, max_len=None) for v in row])
        out = buf.getvalue().rstrip("\r\n")
        if console is not None:
            console.print(out)
        return out

    display_rows = [[_truncate_cell(v, max_len=max_col_width) for v in r] for r in rows]
    if norm_fmt in {"markdown", "github", "grid", "psql", "simple"}:
        table_fmt = "github" if norm_fmt == "markdown" else norm_fmt
        rendered = tabulate(display_rows, headers=columns, tablefmt=table_fmt)
        out = f"### {title}\n\n{rendered}" if norm_fmt == "markdown" else f"{title}\n{rendered}"
        if console is not None:
            console.print(out)
        return out

    target_console = console or Console(width=140)
    tbl = Table(title=title, show_lines=False, header_style="bold cyan")
    for col in columns:
        tbl.add_column(str(col), overflow="fold")
    for row in display_rows:
        tbl.add_row(*row)
    with target_console.capture() as cap:
        target_console.print(tbl)
    rendered = cap.get()
    if console is not None:
        console.print(tbl)
    return rendered


def render_database_overview(
    config: EngineConfig,
    fmt: str = "rich",
    save_html: Path | None = None,
    save_markdown: Path | None = None,
    print_output: bool = False,
) -> str:
    """Render comprehensive multi-table overview of the SQLite DB, manifests, dedup, and tokens."""
    db_path = resolve_sqlite_path(config)
    rec_console = Console(record=True, width=140, quiet=not (print_output and fmt == "rich"))
    md_sections: list[str] = []

    def _emit(cols: list[str], rows: list[list[Any]], title: str, width: int | None = 56) -> None:
        if fmt == "rich":
            format_table_output(cols, rows, title, fmt="rich", max_col_width=width, console=rec_console)
            if save_markdown is not None:
                md_sections.append(format_table_output(cols, rows, title, fmt="markdown", max_col_width=width))
        else:
            md_sections.append(format_table_output(cols, rows, title, fmt=fmt, max_col_width=width, console=None))

    with _readonly_connect(db_path) as conn:
        if fmt == "rich":
            rec_console.print(
                Panel.fit(
                    f"[bold cyan]PCB_DATA_ENGINE Database & Dataset Dashboard[/bold cyan]\n"
                    f"Database: [green]{db_path}[/green] ({db_path.stat().st_size / (1024 * 1024):.2f} MiB)",
                    border_style="cyan",
                )
            )

        # 1. SQLite Table Inventory
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        inv_rows: list[list[Any]] = []
        for tname in tables:
            cnt = conn.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]
            cols_info = [c[1] for c in conn.execute(f'PRAGMA table_info("{tname}")').fetchall()]
            inv_rows.append([tname, cnt, len(cols_info), ", ".join(cols_info[:7]) + ("..." if len(cols_info) > 7 else "")])
        _emit(["Table", "Row Count", "Cols", "Columns Preview"], inv_rows, "1. SQLite Database Tables", width=64)

        # 2. Source Registry & Licensing Status
        src_rows = conn.execute(
            """
            SELECT source_id, dataset_name, licence_type, licensing_status,
                   commercial_use_permission, redistribution_permission,
                   imported_records, accepted_records, rejected_records, import_status
            FROM sources ORDER BY source_id
            """
        ).fetchall()
        _emit(
            ["source_id", "dataset_name", "licence_type", "status", "comm", "redist", "imported", "accepted", "rejected", "import_state"],
            [list(r) for r in src_rows],
            "2. Registered Sources & License Governance",
            width=36,
        )

        # 3. Projects Partition Split & Dedup Distribution
        proj_rows = conn.execute(
            """
            SELECT source_id, COALESCE(partition_split, 'UNASSIGNED') AS split,
                   is_canonical, COUNT(*) AS project_count,
                   SUM(component_count) AS total_components, SUM(net_count) AS total_nets
            FROM projects
            GROUP BY source_id, partition_split, is_canonical
            ORDER BY source_id, partition_split, is_canonical DESC
            """
        ).fetchall()
        _emit(
            ["source_id", "partition_split", "is_canonical", "projects", "total_components", "total_nets"],
            [list(r) for r in proj_rows],
            "3. Core Projects by Source & Partition Split",
            width=40,
        )

        # 4. External Lineage Dataset Breakdown
        if "external_lineage" in tables:
            lin_rows = conn.execute(
                """
                SELECT target_dataset, source_id,
                       COUNT(*) AS total,
                       SUM(CASE WHEN is_duplicate = 0 THEN 1 ELSE 0 END) AS canonical,
                       SUM(CASE WHEN is_duplicate = 1 THEN 1 ELSE 0 END) AS mapped_dups,
                       SUM(CASE WHEN quality_class = 'A' THEN 1 ELSE 0 END) AS class_a,
                       SUM(CASE WHEN quality_class = 'B' THEN 1 ELSE 0 END) AS class_b
                FROM external_lineage
                GROUP BY target_dataset, source_id
                ORDER BY total DESC
                """
            ).fetchall()
            _emit(
                ["target_dataset", "source_id", "total", "canonical", "mapped_dups", "class_A", "class_B"],
                [list(r) for r in lin_rows],
                "4. External Lineage & Deduplication Registry",
                width=40,
            )

        # 5. Component Intelligence Summary
        comp_rows = conn.execute(
            """
            SELECT extraction_source, verification_status, COUNT(*) AS count
            FROM components
            GROUP BY extraction_source, verification_status
            ORDER BY count DESC
            """
        ).fetchall()
        _emit(
            ["extraction_source", "verification_status", "components"],
            [list(r) for r in comp_rows],
            "5. Component Intelligence Database",
            width=48,
        )

    # 6. Exported Manifests Table (Core + External)
    manifest_paths = sorted(config.manifests_dir.glob("*_manifest.json")) + sorted(
        config.external_manifests_dir.glob("*_manifest.json")
    )
    if manifest_paths:
        man_rows: list[list[Any]] = []
        for mp in manifest_paths:
            mdata = json.loads(mp.read_text(encoding="utf-8"))
            scope = "external" if mp.parent == config.external_manifests_dir else "core"
            man_rows.append([
                scope,
                mdata.get("dataset_id", mp.stem),
                mdata.get("record_count", 0),
                mdata.get("accepted_count", 0),
                mdata.get("rejected_count", 0),
                mdata.get("partition_counts", {}),
                mdata.get("dataset_version", ""),
            ])
        _emit(
            ["scope", "dataset_id", "total_rows", "accepted", "rejected", "partitions", "version"],
            man_rows,
            "6. Exported Dataset Manifests (Core & External)",
            width=44,
        )

    # 7. Exact Qwen3 Token Length Table (if available)
    tok_path = config.reports_dir / "token_length_distribution_report.json"
    if tok_path.exists():
        tok_data = json.loads(tok_path.read_text(encoding="utf-8"))
        q_dist = (tok_data.get("qwen3_exact_tokenizer") or {}).get("distributions") or {}
        if q_dist:
            trows = [
                [
                    name,
                    stats.get("count", 0),
                    stats.get("min_qwen3_tokens", 0),
                    stats.get("p50_qwen3_tokens", 0),
                    stats.get("p95_qwen3_tokens", 0),
                    stats.get("max_qwen3_tokens", 0),
                    stats.get("within_max_seq_len", 0),
                    stats.get("over_max_seq_len", 0),
                ]
                for name, stats in q_dist.items()
            ]
            _emit(
                ["collection", "count", "min", "p50", "p95", "max", "<=1536", ">1536"],
                trows,
                "7. Exact Qwen3 BPE Token Lengths (RTX 4060 1536 Policy)",
                width=40,
            )

    if save_html is not None:
        save_html.parent.mkdir(parents=True, exist_ok=True)
        rec_console.save_html(str(save_html))

    rendered_text = rec_console.export_text() if fmt == "rich" else "\n\n".join(md_sections)
    if print_output and fmt != "rich":
        print(rendered_text)
    if save_markdown is not None:
        save_markdown.parent.mkdir(parents=True, exist_ok=True)
        md_body = "\n\n".join(md_sections) if md_sections else rendered_text
        save_markdown.write_text(f"# PCB_DATA_ENGINE Database & Dataset Overview\n\n{md_body}\n", encoding="utf-8")
    return rendered_text


def query_sqlite_table(
    config: EngineConfig,
    table_name: str,
    limit: int = 25,
    offset: int = 0,
    columns: list[str] | None = None,
    where: str | None = None,
    fmt: str = "rich",
    max_col_width: int | None = 52,
    console: Console | None = None,
) -> str:
    """Safely query any verified SQLite table by name and format output."""
    db_path = resolve_sqlite_path(config)
    with _readonly_connect(db_path) as conn:
        valid_tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        if table_name not in valid_tables:
            raise ValueError(f"Unknown table '{table_name}'. Available tables: {sorted(valid_tables)}")
        table_cols = [c[1] for c in conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()]
        selected_cols = columns or table_cols
        for col in selected_cols:
            if col not in table_cols:
                raise ValueError(f"Unknown column '{col}' on '{table_name}'. Columns: {table_cols}")
        col_sql = ", ".join(f'"{c}"' for c in selected_cols)
        sql = f'SELECT {col_sql} FROM "{table_name}"'
        if where:
            sql += f" WHERE {where}"
        sql += " LIMIT ? OFFSET ?"
        rows = [list(r) for r in conn.execute(sql, (limit, offset)).fetchall()]
        total = conn.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()[0]
    title = f"Table: {table_name} (showing {len(rows)} of {total}, offset={offset})"
    return format_table_output(selected_cols, rows, title, fmt=fmt, max_col_width=max_col_width, console=console)


def run_readonly_sql(
    config: EngineConfig,
    sql: str,
    fmt: str = "rich",
    max_col_width: int | None = 52,
    console: Console | None = None,
) -> str:
    """Execute a read-only SELECT/WITH/PRAGMA/EXPLAIN query and render formatted rows."""
    stripped = sql.strip().lstrip("(").upper()
    if not stripped.startswith(("SELECT", "WITH", "PRAGMA", "EXPLAIN")):
        raise ValueError("Only read-only SELECT, WITH, PRAGMA, or EXPLAIN queries are permitted.")
    db_path = resolve_sqlite_path(config)
    with _readonly_connect(db_path) as conn:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [list(r) for r in cur.fetchall()]
    return format_table_output(cols, rows, f"SQL Query Result ({len(rows)} rows)", fmt=fmt, max_col_width=max_col_width, console=console)


def inspect_dataset_file(
    config: EngineConfig,
    dataset_or_path: str,
    limit: int = 20,
    offset: int = 0,
    columns: list[str] | None = None,
    fmt: str = "rich",
    max_col_width: int | None = 52,
    console: Console | None = None,
) -> str:
    """Stream-inspect a dataset alias or .parquet/.jsonl file without full memory load."""
    if dataset_or_path in DATASET_ALIASES:
        target = (config.root_dir / DATASET_ALIASES[dataset_or_path]).resolve()
    else:
        cand = Path(dataset_or_path)
        target = cand.resolve() if cand.is_absolute() else (config.root_dir / cand).resolve()

    if not target.exists():
        raise FileNotFoundError(
            f"Dataset file not found: {target}. Available aliases: {sorted(DATASET_ALIASES.keys())}"
        )

    rows: list[dict[str, Any]] = []
    total_count: int | str = "?"
    if target.suffix == ".parquet":
        pf = pq.ParquetFile(target)
        total_count = pf.metadata.num_rows
        seen = 0
        for batch in pf.iter_batches(batch_size=max(64, limit + 16), columns=columns):
            batch_rows = batch.to_pylist()
            for row in batch_rows:
                if seen < offset:
                    seen += 1
                    continue
                rows.append(row)
                seen += 1
                if len(rows) >= limit:
                    break
            if len(rows) >= limit:
                break
        all_cols = columns or pf.schema_arrow.names
    elif target.suffix == ".jsonl":
        total = 0
        with target.open("r", encoding="utf-8") as fh:
            for idx, line in enumerate(fh):
                if not line.strip():
                    continue
                total += 1
                if idx >= offset and len(rows) < limit:
                    obj = json.loads(line)
                    rows.append({k: obj.get(k) for k in columns} if columns else obj)
        total_count = total
        all_cols = columns or (list(rows[0].keys()) if rows else [])
    else:
        raise ValueError(f"Unsupported dataset format '{target.suffix}'. Expected .parquet or .jsonl.")

    table_rows = [[r.get(c) for c in all_cols] for r in rows]
    title = f"Dataset: {target.name} (showing {len(rows)} of {total_count}, offset={offset})"
    return format_table_output(all_cols, table_rows, title, fmt=fmt, max_col_width=max_col_width, console=console)


def launch_sqlite_web(
    config: EngineConfig,
    host: str = "127.0.0.1",
    port: int = 8080,
    open_browser: bool = False,
    readonly: bool = True,
) -> int:
    """Launch sqlite-web browser UI for interactive SQLite inspection."""
    db_path = resolve_sqlite_path(config)
    exe_dir = Path(sys.executable).resolve().parent
    sqlite_web_bin = exe_dir / ("sqlite_web.exe" if sys.platform.startswith("win") else "sqlite_web")
    cmd = [
        str(sqlite_web_bin if sqlite_web_bin.exists() else sys.executable),
    ]
    if not sqlite_web_bin.exists():
        cmd.extend(["-m", "sqlite_web"])
    cmd.extend(["-H", host, "-p", str(port)])
    if readonly:
        cmd.append("-r")
    if not open_browser:
        cmd.append("-x")
    cmd.append(str(db_path))
    proc = subprocess.run(cmd, check=False)
    return int(proc.returncode)
