"""EX-05 processor for selective bshada/open-schematics KiCad projects.

Deduplicates against Abijah repo identities & canonical netlist/graph hashes
before adding projects, parses original .kicad_sch / .kicad_pcb into CircuitIR,
builds NetworkX graphs, generates canonical SKiDL + grounded NL annotations
explicitly labeled as generated annotations.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from database.repositories.registry_repo import RegistryRepository
from src.annotation.annotator import CircuitAnnotator
from src.config import EngineConfig
from src.deduplication.dedup import compute_netlist_fingerprint
from src.graph_engine.bipartite import compute_graph_fingerprint, verify_connectivity
from src.normalization.normalizer import CircuitNormalizer
from src.parsers.kicad_extractor import extract_kicad_project
from src.skidl_conversion.converter import project_ir_to_skidl
from src.validation.verifier import ProjectVerifier


def _build_abijah_known_repos(abijah_skidl_jsonl: Path) -> tuple[set[str], set[str]]:
    """Collect repo identities and netlist hashes from Abijah to prevent duplicate Open-Schematics imports."""
    repos: set[str] = set()
    net_hashes: set[str] = set()
    if not abijah_skidl_jsonl.exists():
        return repos, net_hashes
    with abijah_skidl_jsonl.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            rid = str(r.get("repo_identity") or "").lower().strip()
            if rid:
                repos.add(rid)
            nh = str(r.get("netlist_hash") or "").strip()
            if nh:
                net_hashes.add(nh)
    return repos, net_hashes


def process_open_schematics_selective(
    config: EngineConfig,
    repo: RegistryRepository,
    max_projects: int = 2000,
    erc_sample_cap: int = 30,
) -> dict[str, Any]:
    """Parse, deduplicate, normalize, and verify selective Open-Schematics projects."""
    cand_files = sorted((config.external_raw_dir / "open_schematics").glob("open_schematics_candidates_*.jsonl"))
    if not cand_files:
        raise FileNotFoundError(f"Open-Schematics selective candidates not found under {config.external_raw_dir / 'open_schematics'}")

    abijah_repos, abijah_net_hashes = _build_abijah_known_repos(
        config.processed_dir / "external" / "abijah" / "skidl_candidates.jsonl"
    )

    out_proc = config.processed_dir / "external" / "open_schematics"
    out_proc.mkdir(parents=True, exist_ok=True)
    ir_dir = config.processed_dir / "circuit_ir"
    ir_dir.mkdir(parents=True, exist_ok=True)
    skidl_dir = out_proc / "reconstructed_skidl"
    skidl_dir.mkdir(parents=True, exist_ok=True)

    normalizer = CircuitNormalizer(repo, output_dir=ir_dir)
    verifier = ProjectVerifier(config, repo)
    annotator = CircuitAnnotator(repo, annotation_version="2.0.0")

    accepted_jsonl = out_proc / "open_schematics_projects.jsonl"
    stats = {
        "candidates_read": 0,
        "skipped_abijah_repo_overlap": 0,
        "skipped_netlist_duplicate": 0,
        "parse_failed": 0,
        "parsed_ok": 0,
        "connectivity_verified": 0,
        "has_pcb_layout": 0,
        "erc_sampled": 0,
        "erc_passed": 0,
        "accepted_projects": 0,
    }

    seen_graph_fps: set[str] = set()
    with accepted_jsonl.open("w", encoding="utf-8") as out_fh:
        for cand_path in cand_files:
            if stats["accepted_projects"] >= max_projects:
                break
            with cand_path.open("r", encoding="utf-8") as in_fh:
                for idx, line in enumerate(in_fh, start=1):
                    if stats["accepted_projects"] >= max_projects:
                        break
                    line = line.strip()
                    if not line:
                        continue
                    stats["candidates_read"] += 1
                    row = json.loads(line)
                    repo_name = str(row.get("name") or f"open_sch_{stats['candidates_read']}").strip()

                    # Critical EX-05 rule: Deduplicate against Abijah's ~45k Open-Schematics overlap!
                    if repo_name.lower() in abijah_repos:
                        stats["skipped_abijah_repo_overlap"] += 1
                        continue

                    sch_text = row.get("schematic")
                    if not isinstance(sch_text, str) or "(kicad_sch" not in sch_text:
                        stats["parse_failed"] += 1
                        continue

                    pcb_texts = row.get("pcb_files") or []
                    pcb_text = next(
                        (p for p in pcb_texts if isinstance(p, str) and "(kicad_pcb" in p and len(p) <= 2_000_000),
                        None,
                    )

                    slug = hashlib.sha256(repo_name.encode("utf-8")).hexdigest()[:12]
                    proj_id = f"osch_{slug}"
                    fam_id = f"osch_fam_{slug}"

                    with tempfile.TemporaryDirectory(prefix="osch_parse_") as tmpd:
                        pdir = Path(tmpd)
                        sch_file = pdir / f"{slug}.kicad_sch"
                        sch_file.write_text(sch_text, encoding="utf-8")
                        pcb_file = None
                        if pcb_text:
                            pcb_file = pdir / f"{slug}.kicad_pcb"
                            pcb_file.write_text(pcb_text, encoding="utf-8")

                        extracted = extract_kicad_project(pdir, source_id="open_schematics_external")
                        if extracted.parser_status not in {"PARSED", "PARTIAL"} or extracted.component_count == 0:
                            stats["parse_failed"] += 1
                            continue

                        stats["parsed_ok"] += 1
                        extracted.project_name = repo_name
                        ir = normalizer.from_extracted_kicad(
                            extracted,
                            project_id=proj_id,
                            family_id=fam_id,
                            source_licence="CC-BY-4.0 / Per-Project Open Hardware",
                        )
                        net_fp = compute_netlist_fingerprint(ir)
                        graph_fp = compute_graph_fingerprint(ir)
                        if net_fp in abijah_net_hashes or graph_fp in seen_graph_fps:
                            stats["skipped_netlist_duplicate"] += 1
                            continue
                        seen_graph_fps.add(graph_fp)

                        # Run verification (run KiCad ERC on bounded sample)
                        run_sch = sch_file if stats["erc_sampled"] < erc_sample_cap else None
                        if run_sch is not None:
                            stats["erc_sampled"] += 1
                        val = verifier.verify_project(ir, sch_path=run_sch, pcb_path=None)
                        if val.erc_pass == "PASS":
                            stats["erc_passed"] += 1
                        if val.connectivity_verified == "PASS":
                            stats["connectivity_verified"] += 1
                        if ir.board is not None:
                            stats["has_pcb_layout"] += 1

                        # Canonical SKiDL conversion
                        skidl_path = skidl_dir / f"{proj_id}_skidl.py"
                        project_ir_to_skidl(ir, skidl_path)
                        skidl_code = skidl_path.read_text(encoding="utf-8")

                        # Persist project + grounded generated annotation
                        repo.upsert_project({
                            "project_id": ir.project_id,
                            "project_name": ir.project_name,
                            "family_id": ir.family_id,
                            "source_id": "open_schematics_external",
                            "original_kicad_version": ir.original_kicad_version,
                            "component_count": len(ir.components),
                            "net_count": len(ir.nets),
                            "layer_count": len(ir.board.layers) if ir.board else 0,
                            "footprint_count": len(ir.board.footprints) if ir.board else 0,
                            "track_count": len(ir.board.tracks) if ir.board else 0,
                            "via_count": len(ir.board.vias) if ir.board else 0,
                            "board_width_mm": ir.board.width_mm if ir.board else None,
                            "board_height_mm": ir.board.height_mm if ir.board else None,
                            "parser_status": extracted.parser_status,
                            "validation_statuses": val.model_dump(exclude={"reports"}),
                            "circuit_ir_path": (ir_dir / f"{ir.project_id}.json").as_posix(),
                            "netlist_fingerprint": net_fp,
                            "graph_fingerprint": graph_fp,
                        })
                        ann = annotator.annotate(ir)

                        orig_desc = str(row.get("description") or "").strip()
                        out_rec = {
                            "project_id": proj_id,
                            "family_id": fam_id,
                            "repo_name": repo_name,
                            "source_id": "open_schematics_external",
                            "source_license": "CC-BY-4.0 / Per-Project Open Hardware",
                            "source_revision": row.get("_source_revision", ""),
                            "components_used": row.get("components_used") or [],
                            "extensions_used": row.get("extensions_used") or [],
                            "component_count": len(ir.components),
                            "net_count": len(ir.nets),
                            "has_pcb_layout": ir.board is not None,
                            "netlist_fingerprint": net_fp,
                            "graph_fingerprint": graph_fp,
                            "validation_statuses": val.model_dump(exclude={"reports"}),
                            "original_description": orig_desc,
                            "generated_annotation": True,
                            "annotation_origin": "deterministic_grounded_annotator_v2_from_kicad_project",
                            "generated_prompt": ann.prompt_text,
                            "skidl_code": skidl_code,
                            "circuit_ir": ir.model_dump(),
                        }
                        out_fh.write(json.dumps(out_rec, default=str) + "\n")
                        stats["accepted_projects"] += 1

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_id": "open_schematics_external",
        "stats": stats,
        "outputs": {"projects_jsonl": accepted_jsonl.as_posix()},
    }
    (out_proc / "open_schematics_processing_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
