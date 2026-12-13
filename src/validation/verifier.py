"""Automated deterministic project verification engine."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from database.repositories.registry_repo import RegistryRepository
from src.circuit_ir.schemas import ProjectIR, ValidationIR
from src.config import EngineConfig
from src.graph_engine.bipartite import verify_connectivity
from src.validation.kicad_cli import KicadCliRunner
from src.validation.spice_runner import SpiceRunner


class ProjectVerifier:
    """Runs multi-stage deterministic verification without concealing missing checks."""

    def __init__(self, config: EngineConfig, repo: RegistryRepository) -> None:
        self.config = config
        self.repo = repo
        self.kicad_cli = KicadCliRunner(config.kicad_cli_path)
        self.spice_runner = SpiceRunner(config.ngspice_path, config.ngspice_dll_path)

    def verify_project(
        self,
        ir: ProjectIR,
        sch_path: Path | None = None,
        pcb_path: Path | None = None,
        cir_path: Path | None = None,
    ) -> ValidationIR:
        reports: dict[str, Any] = {}

        # 1. File & parser validity
        file_valid = ir.validation.file_valid if ir.validation.file_valid != "UNCHECKED" else ("PASS" if ir.components else "FAIL")
        parser_valid = ir.validation.parser_valid if ir.validation.parser_valid != "UNCHECKED" else ("PASS" if ir.components else "FAIL")

        # 2. Component & footprint verification
        comp_issues: list[str] = []
        fp_by_ref = {fp.ref: fp for fp in (ir.board.footprints if ir.board else [])}
        for comp in ir.components:
            if not comp.canonical_id and not comp.mpn:
                comp_issues.append(f"{comp.ref}: unverified component identity ({comp.value})")
            if comp.ref in fp_by_ref:
                fp = fp_by_ref[comp.ref]
                if comp.pins and fp.pad_count and len(comp.pins) > fp.pad_count:
                    comp_issues.append(f"{comp.ref}: pin count ({len(comp.pins)}) exceeds pad count ({fp.pad_count})")
        components_verified = "PASS" if (ir.components and not comp_issues) else ("NEEDS_REVIEW" if ir.components else "FAIL")
        reports["components"] = {"issues": comp_issues}

        # 3. Graph connectivity verification
        conn_report = verify_connectivity(ir)
        connectivity_verified = "PASS" if conn_report["passed"] else "FAIL"
        reports["connectivity"] = conn_report

        # 4. KiCad CLI ERC
        erc_pass = "UNCHECKED"
        if sch_path is not None:
            erc_rep = self.kicad_cli.run_erc(
                sch_path,
                self.config.artifacts_dir / "reports" / f"{ir.project_id}_erc.json",
            )
            erc_pass = erc_rep["status"]
            reports["erc"] = erc_rep

        # 5. KiCad CLI DRC
        drc_pass = "UNCHECKED"
        if pcb_path is not None:
            drc_rep = self.kicad_cli.run_drc(
                pcb_path,
                self.config.artifacts_dir / "reports" / f"{ir.project_id}_drc.json",
            )
            drc_pass = drc_rep["status"]
            reports["drc"] = drc_rep

        # 6. Analog SPICE simulation
        simulation_pass = "UNCHECKED"
        if cir_path is not None:
            sim_rep = self.spice_runner.run_netlist(
                cir_path,
                self.config.artifacts_dir / "simulations" / f"{ir.project_id}_ngspice.log",
            )
            simulation_pass = sim_rep["status"]
            reports["simulation"] = sim_rep

        # 7. Routing status
        routing_complete = "UNCHECKED"
        if ir.board is not None:
            routing_complete = "PASS" if (len(ir.board.tracks) > 0 and drc_pass != "FAIL") else "NEEDS_REVIEW"

        # Overall review flag (never mask failures or missing checks)
        hard_failures = any(
            st == "FAIL"
            for st in (file_valid, parser_valid, connectivity_verified, erc_pass, drc_pass, simulation_pass)
        )
        if hard_failures:
            overall = "REJECTED"
        elif connectivity_verified == "PASS" and components_verified == "PASS" and erc_pass in {"PASS", "UNCHECKED"}:
            overall = "VERIFIED" if erc_pass == "PASS" else "NEEDS_REVIEW"
        else:
            overall = "NEEDS_REVIEW"

        val_ir = ValidationIR(
            file_valid=file_valid,
            parser_valid=parser_valid,
            components_verified=components_verified,
            connectivity_verified=connectivity_verified,
            erc_pass=erc_pass,
            drc_pass=drc_pass,
            simulation_pass=simulation_pass,
            routing_complete=routing_complete,
            manufacturing_export_valid="UNCHECKED",
            overall_review_flag=overall,
            reports=reports,
        )
        ir.validation = val_ir
        return val_ir
