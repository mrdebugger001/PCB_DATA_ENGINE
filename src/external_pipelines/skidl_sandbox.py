"""AST safety checker and isolated subprocess sandbox runner for SKiDL scripts (EX-03)."""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import warnings
from pathlib import Path
from typing import Any

_CODE_FENCE_RE = re.compile(r"```(?:python)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)

_FORBIDDEN_IMPORTS = frozenset({
    "os", "sys", "subprocess", "socket", "http", "urllib", "requests", "httpx",
    "pathlib", "shutil", "ctypes", "importlib", "pickle", "marshal", "builtins",
    "multiprocessing", "threading", "pty", "signal", "glob", "tempfile", "io",
})

_FORBIDDEN_CALLS = frozenset({
    "eval", "exec", "compile", "open", "__import__", "getattr", "setattr",
    "delattr", "globals", "locals", "vars", "dir", "breakpoint", "input",
    "system", "popen",
})

_ALLOWED_IMPORTS = frozenset({"skidl", "math"})


def extract_python_code(text: str) -> str:
    """Extract Python source code from markdown code fences or return raw code."""
    if not text:
        return ""
    m = _CODE_FENCE_RE.search(text)
    if m:
        return m.group(1).strip()
    return text.strip()


def inspect_skidl_ast(code: str) -> dict[str, Any]:
    """Statically parse and safety-audit SKiDL Python code without executing it."""
    if not code:
        return {"syntax_ok": False, "safe": False, "error": "empty_code"}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(code)
    except SyntaxError as exc:
        return {"syntax_ok": False, "safe": False, "error": f"SyntaxError: {exc.msg} (line {exc.lineno})"}

    imports: list[str] = []
    unsafe_reasons: list[str] = []
    parts_ast: list[dict[str, str]] = []
    nets_ast: list[str] = []
    has_generate_netlist = False
    connection_ops = 0

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                imports.append(alias.name)
                if root in _FORBIDDEN_IMPORTS or root not in _ALLOWED_IMPORTS:
                    unsafe_reasons.append(f"disallowed_import:{alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            root = mod.split(".")[0]
            imports.append(mod)
            if root in _FORBIDDEN_IMPORTS or root not in _ALLOWED_IMPORTS:
                unsafe_reasons.append(f"disallowed_import_from:{mod}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                unsafe_reasons.append(f"dunder_attr:{node.attr}")
        elif isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Add):
            connection_ops += 1
        elif isinstance(node, ast.Call):
            fn_name = ""
            if isinstance(node.func, ast.Name):
                fn_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                fn_name = node.func.attr
            if fn_name in _FORBIDDEN_CALLS:
                unsafe_reasons.append(f"disallowed_call:{fn_name}")
            elif fn_name == "Part":
                args = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                kw = {
                    k.arg: k.value.value
                    for k in node.keywords
                    if k.arg and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str)
                }
                lib = args[0] if len(args) >= 1 else kw.get("lib", "")
                sym = args[1] if len(args) >= 2 else kw.get("name", "")
                parts_ast.append({
                    "lib": lib,
                    "symbol": sym,
                    "ref": kw.get("ref", ""),
                    "value": kw.get("value", ""),
                    "footprint": kw.get("footprint", ""),
                })
            elif fn_name == "Net":
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    nets_ast.append(node.args[0].value)
            elif fn_name == "generate_netlist":
                has_generate_netlist = True

    return {
        "syntax_ok": True,
        "safe": len(unsafe_reasons) == 0,
        "unsafe_reasons": unsafe_reasons,
        "imports": sorted(set(imports)),
        "parts_count": len(parts_ast),
        "parts": parts_ast,
        "nets": nets_ast,
        "connection_ops": connection_ops,
        "has_generate_netlist": has_generate_netlist,
    }


class SandboxedSkidlExecutor:
    """Manages an isolated, secret-free worker subprocess for bounded SKiDL execution."""

    def __init__(self, kicad_symbol_dir: str, timeout_seconds: float = 5.0) -> None:
        self.kicad_symbol_dir = kicad_symbol_dir
        self.timeout_seconds = timeout_seconds
        self._proc: subprocess.Popen[str] | None = None
        self._tmpdir: tempfile.TemporaryDirectory[str] | None = None
        self._counter = 0

    def _start(self) -> None:
        self.close()
        sbx_base = Path(__file__).resolve().parents[2] / "data" / "staging" / "sandbox_tmp"
        sbx_base.mkdir(parents=True, exist_ok=True)
        self._tmpdir = tempfile.TemporaryDirectory(prefix="skidl_sbx_", dir=str(sbx_base))
        worker_script = Path(__file__).with_name("_sandbox_worker.py")
        # Minimal stripped environment: NO API keys, NO user tokens, NO network proxies
        clean_env = {
            "KICAD10_SYMBOL_DIR": self.kicad_symbol_dir,
            "KICAD9_SYMBOL_DIR": self.kicad_symbol_dir,
            "KICAD8_SYMBOL_DIR": self.kicad_symbol_dir,
            "KICAD7_SYMBOL_DIR": self.kicad_symbol_dir,
            "KICAD6_SYMBOL_DIR": self.kicad_symbol_dir,
            "KICAD_SYMBOL_DIR": self.kicad_symbol_dir,
            "MPLCONFIGDIR": self._tmpdir.name,
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "TEMP": self._tmpdir.name,
            "TMP": self._tmpdir.name,
        }
        if "SYSTEMROOT" in os.environ:
            clean_env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        self._proc = subprocess.Popen(
            [sys.executable, str(worker_script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            cwd=self._tmpdir.name,
            env=clean_env,
        )

    def execute(self, code: str) -> dict[str, Any]:
        ast_info = inspect_skidl_ast(code)
        if not ast_info["syntax_ok"] or not ast_info["safe"]:
            return {"ok": False, "error": ast_info.get("error") or ",".join(ast_info.get("unsafe_reasons", []))}

        self._counter += 1
        # Recycle worker every 150 runs to bound memory tightly on 16 GB RAM
        if self._proc is None or self._proc.poll() is not None or self._counter % 150 == 1:
            self._start()

        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        req_id = self._counter
        payload = json.dumps({"id": req_id, "code": code}) + "\n"
        result_box: list[str] = []

        def _reader() -> None:
            try:
                assert self._proc is not None and self._proc.stdout is not None
                line = self._proc.stdout.readline()
                result_box.append(line)
            except Exception:
                pass

        try:
            self._proc.stdin.write(payload)
            self._proc.stdin.flush()
            t = threading.Thread(target=_reader, daemon=True)
            t.start()
            t.join(timeout=self.timeout_seconds)
            if t.is_alive() or not result_box or not result_box[0].strip():
                self.close()
                return {"ok": False, "error": f"sandbox_timeout_or_crash:{self.timeout_seconds}s"}
            return json.loads(result_box[0])
        except Exception as exc:
            self.close()
            return {"ok": False, "error": f"sandbox_ipc_error:{exc}"}

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.poll() is None and self._proc.stdin:
                    self._proc.stdin.write(json.dumps({"cmd": "exit"}) + "\n")
                    self._proc.stdin.flush()
                self._proc.terminate()
                self._proc.wait(timeout=2.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._tmpdir is not None:
            try:
                self._tmpdir.cleanup()
            except Exception:
                pass
            self._tmpdir = None

    def __enter__(self) -> SandboxedSkidlExecutor:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
