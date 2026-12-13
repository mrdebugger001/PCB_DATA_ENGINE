"""KiCad CLI integration for deterministic ERC and DRC JSON verification."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


class KicadCliRunner:
    """Runs kicad-cli sch erc and pcb drc with structured JSON output."""

    def __init__(self, kicad_cli_path: str = "D:/pcb ds/tools/KiCad/10.0/bin/kicad-cli.exe") -> None:
        self.kicad_cli_path = kicad_cli_path

    def is_available(self) -> bool:
        return Path(self.kicad_cli_path).exists()

    def run_erc(self, sch_path: Path, report_path: Path) -> dict[str, Any]:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.is_available():
            return {"status": "UNCHECKED", "reason": f"kicad-cli not found at {self.kicad_cli_path}"}
        if not sch_path.exists():
            return {"status": "UNCHECKED", "reason": f"Schematic not found: {sch_path}"}

        cmd = [
            self.kicad_cli_path,
            "sch",
            "erc",
            "--format",
            "json",
            "--severity-all",
            "--output",
            str(report_path),
            str(sch_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return self._parse_report(report_path, proc.returncode, proc.stderr, kind="ERC")

    def run_drc(self, pcb_path: Path, report_path: Path) -> dict[str, Any]:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.is_available():
            return {"status": "UNCHECKED", "reason": f"kicad-cli not found at {self.kicad_cli_path}"}
        if not pcb_path.exists():
            return {"status": "UNCHECKED", "reason": f"PCB not found: {pcb_path}"}

        cmd = [
            self.kicad_cli_path,
            "pcb",
            "drc",
            "--format",
            "json",
            "--severity-all",
            "--output",
            str(report_path),
            str(pcb_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return self._parse_report(report_path, proc.returncode, proc.stderr, kind="DRC")

    def _parse_report(self, report_path: Path, returncode: int, stderr: str, kind: str) -> dict[str, Any]:
        if not report_path.exists():
            return {
                "status": "FAIL",
                "kind": kind,
                "returncode": returncode,
                "error": stderr.strip(),
                "report_path": str(report_path),
            }

        data = json.loads(report_path.read_text(encoding="utf-8"))
        violations: list[dict[str, Any]] = []
        for sheet in data.get("sheets", []):
            violations.extend(sheet.get("violations", []))
        violations.extend(data.get("violations", []))
        violations.extend(data.get("unconnected_items", []))

        errors = [v for v in violations if v.get("severity", "error") == "error"]
        warnings = [v for v in violations if v.get("severity") == "warning"]
        categories = sorted({str(v.get("type", "unknown")) for v in violations})

        return {
            "status": "PASS" if len(errors) == 0 else "FAIL",
            "kind": kind,
            "total_violations": len(violations),
            "error_count": len(errors),
            "warning_count": len(warnings),
            "categories": categories,
            "report_path": str(report_path),
        }
