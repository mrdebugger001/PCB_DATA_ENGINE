"""Analog SPICE simulation runner (ngspice CLI + KiCad ngspice.dll isolated runner)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


_NGSPICE_WORKER_CODE = """
import ctypes, json, os, sys
dll_path = sys.argv[1]
cir_path = sys.argv[2]
bin_dir = os.path.dirname(dll_path)
if hasattr(os, 'add_dll_directory'):
    os.add_dll_directory(bin_dir)
lib = ctypes.CDLL(dll_path)
SendChar = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
SendStat = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
ControlledExit = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
logs = []
exit_codes = []
def on_char(msg, ident, ud):
    logs.append(msg.decode('utf-8', errors='replace'))
    return 0
def on_stat(msg, ident, ud):
    return 0
def on_exit(status, immediate, quit_flag, ident, ud):
    exit_codes.append(int(status))
    return 0
cb_c, cb_s, cb_e = SendChar(on_char), SendStat(on_stat), ControlledExit(on_exit)
lib.ngSpice_Init(cb_c, cb_s, cb_e, None, None, None, None)
raw_lines = open(cir_path, 'r', encoding='utf-8', errors='replace').read().splitlines()
c_lines = [l.encode('utf-8', errors='replace') for l in raw_lines] + [None]
arr = (ctypes.c_char_p * len(c_lines))(*c_lines)
rc_circ = lib.ngSpice_Circ(arr)
rc_run = lib.ngSpice_Command(b'run')
print(json.dumps({'rc_circ': rc_circ, 'rc_run': rc_run, 'exit_codes': exit_codes, 'logs': '\\n'.join(logs)}))
"""


class SpiceRunner:
    """Runs ngspice batch simulations via CLI executable or KiCad ngspice.dll in an isolated process."""

    def __init__(
        self,
        ngspice_path: str = "ngspice",
        ngspice_dll_path: str = "D:/pcb ds/tools/KiCad/10.0/bin/ngspice.dll",
    ) -> None:
        self.ngspice_path = ngspice_path
        self.ngspice_dll_path = ngspice_dll_path

    def has_cli(self) -> bool:
        return shutil.which(self.ngspice_path) is not None or (
            self.ngspice_path != "ngspice" and Path(self.ngspice_path).exists()
        )

    def has_dll(self) -> bool:
        # Respect explicit custom nonexistent ngspice_path override in tests
        if self.ngspice_path != "ngspice" and not self.has_cli():
            return False
        return bool(self.ngspice_dll_path and Path(self.ngspice_dll_path).exists())

    def is_available(self) -> bool:
        return self.has_cli() or self.has_dll()

    def run_netlist(
        self,
        cir_path: Path,
        log_path: Path,
        timeout_seconds: float = 8.0,
    ) -> dict[str, Any]:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if not cir_path.exists():
            return {"status": "UNCHECKED", "classification": "SIMULATION_UNAVAILABLE", "reason": f"SPICE file not found: {cir_path}"}
        if not self.is_available():
            return {
                "status": "UNCHECKED",
                "classification": "SIMULATION_UNAVAILABLE",
                "reason": "ngspice executable/library not found; cannot fabricate simulation pass.",
                "cir_path": str(cir_path),
            }

        if self.has_cli():
            cmd = [self.ngspice_path, "-b", "-o", str(log_path), str(cir_path)]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                return {"status": "FAIL", "classification": "SIMULATION_FAIL", "reason": "ngspice_timeout", "cir_path": str(cir_path)}
            log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
            has_error = proc.returncode != 0 or "error:" in log_text.lower() or "simulation aborted" in log_text.lower()
            return {
                "status": "FAIL" if has_error else "PASS",
                "classification": "SIMULATION_FAIL" if has_error else "SIMULATION_PASS",
                "returncode": proc.returncode,
                "backend": "ngspice_cli",
                "log_path": str(log_path),
                "cir_path": str(cir_path),
            }

        # Isolated ngspice.dll subprocess execution (crash/timeout safe)
        try:
            proc = subprocess.run(
                [sys.executable, "-c", _NGSPICE_WORKER_CODE, self.ngspice_dll_path, str(cir_path)],
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            return {
                "status": "FAIL",
                "classification": "SIMULATION_FAIL",
                "reason": "ngspice_dll_timeout",
                "backend": "kicad_ngspice_dll",
                "cir_path": str(cir_path),
            }

        stdout = proc.stdout.strip()
        if proc.returncode != 0 or not stdout:
            log_path.write_text(proc.stderr or proc.stdout or f"worker_exit={proc.returncode}", encoding="utf-8")
            return {
                "status": "FAIL",
                "classification": "SIMULATION_FAIL",
                "returncode": proc.returncode,
                "backend": "kicad_ngspice_dll",
                "log_path": str(log_path),
                "cir_path": str(cir_path),
            }

        try:
            data = json.loads(stdout.splitlines()[-1])
        except Exception:
            log_path.write_text(stdout + "\n" + proc.stderr, encoding="utf-8")
            return {
                "status": "FAIL",
                "classification": "SIMULATION_FAIL",
                "backend": "kicad_ngspice_dll",
                "log_path": str(log_path),
                "cir_path": str(cir_path),
            }

        logs = str(data.get("logs", ""))
        log_path.write_text(logs, encoding="utf-8")
        low = logs.lower()
        missing_model = any(
            tok in low
            for tok in ("could not find library", "unable to find definition of model", "unknown subckt", ".lib", "could not open")
        )
        has_error = (
            data.get("rc_circ", 1) != 0
            or data.get("rc_run", 1) != 0
            or "error:" in low
            or "simulation aborted" in low
            or "no such device" in low
        )
        if missing_model and has_error:
            cls = "REQUIRES_REVIEW"
            status = "FAIL"
        elif has_error:
            cls = "SIMULATION_FAIL"
            status = "FAIL"
        else:
            cls = "SIMULATION_PASS"
            status = "PASS"

        return {
            "status": status,
            "classification": cls,
            "returncode": 0 if not has_error else 1,
            "backend": "kicad_ngspice_dll",
            "log_path": str(log_path),
            "cir_path": str(cir_path),
        }
