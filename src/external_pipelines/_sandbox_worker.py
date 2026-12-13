"""Isolated SKiDL sandbox worker process (runs with stripped env, cwd=tempdir, restricted builtins)."""

from __future__ import annotations

import builtins
import io
import json
import math
import sys
from contextlib import redirect_stderr, redirect_stdout
from typing import Any

# Pre-import skidl before restricting user execution namespace
import os  # noqa: E402
import skidl  # noqa: E402
from skidl import KICAD9, Bus, Net, Part, Pin, reset  # noqa: E402

try:
    from skidl import KICAD8, KICAD10
except ImportError:  # pragma: no cover
    KICAD8 = KICAD9
    KICAD10 = KICAD9

_sym_dir = os.environ.get("KICAD10_SYMBOL_DIR") or os.environ.get("KICAD9_SYMBOL_DIR")
if _sym_dir and os.path.isdir(_sym_dir):
    for _tool in (KICAD8, KICAD9, KICAD10):
        try:
            paths = skidl.lib_search_paths.get(_tool, [])
            if _sym_dir not in paths:
                paths.append(_sym_dir)
        except Exception:
            pass

try:
    from skidl import NC, TEMPLATE
except ImportError:  # pragma: no cover
    NC = None
    TEMPLATE = None


_ALLOWED_MODULES = {
    "skidl": skidl,
    "math": math,
}


def _safe_import(name: str, globals_dict: Any = None, locals_dict: Any = None, fromlist: Any = (), level: int = 0) -> Any:
    root = name.split(".")[0]
    if root in _ALLOWED_MODULES:
        return _ALLOWED_MODULES[root]
    raise ImportError(f"Sandbox blocked import of '{name}'")


_SAFE_BUILTINS = {
    "__import__": _safe_import,
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "float": float,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "pow": pow,
    "print": lambda *a, **kw: None,
    "range": range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "Exception": Exception,
    "ValueError": ValueError,
    "KeyError": KeyError,
    "IndexError": IndexError,
    "TypeError": TypeError,
    "True": True,
    "False": False,
    "None": None,
}


def _noop_generate_netlist(*args: Any, **kwargs: Any) -> str:
    """Suppress disk file output during sandbox netlist validation."""
    return ""


def _execute_one(code: str) -> dict[str, Any]:
    reset()
    circuit = getattr(builtins, "default_circuit", None)
    ns: dict[str, Any] = {
        "__builtins__": _SAFE_BUILTINS,
        "__name__": "__main__",
        "Part": Part,
        "Net": Net,
        "Bus": Bus,
        "Pin": Pin,
        "KICAD": KICAD9,
        "KICAD8": KICAD8,
        "KICAD9": KICAD9,
        "KICAD10": KICAD10,
        "NC": NC,
        "TEMPLATE": TEMPLATE,
        "generate_netlist": _noop_generate_netlist,
        "ERC": lambda *a, **kw: None,
        "default_circuit": circuit,
        "math": math,
    }
    buf = io.StringIO()
    try:
        with redirect_stdout(buf), redirect_stderr(buf):
            exec(compile(code, "<skidl_sandbox>", "exec"), ns, ns)
        circuit = getattr(builtins, "default_circuit", circuit)
        parts_out = []
        for p in getattr(circuit, "parts", []) or []:
            parts_out.append({
                "ref": str(getattr(p, "ref", "")),
                "name": str(getattr(p, "name", "")),
                "value": str(getattr(p, "value", "")),
                "footprint": str(getattr(p, "footprint", "")),
                "lib": str(getattr(getattr(p, "lib", None), "name", "") or ""),
                "pin_count": len(getattr(p, "pins", []) or []),
            })
        nets_out = []
        for n in getattr(circuit, "nets", []) or []:
            pins = []
            for pin in getattr(n, "pins", []) or []:
                part_ref = str(getattr(getattr(pin, "part", None), "ref", ""))
                pin_num = str(getattr(pin, "num", ""))
                if part_ref:
                    pins.append(f"{part_ref}.{pin_num}")
            if pins:
                nets_out.append({
                    "name": str(getattr(n, "name", "")),
                    "pins": sorted(set(pins)),
                })
        return {
            "ok": True,
            "parts": parts_out,
            "nets": nets_out,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        reset()


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        if req.get("cmd") == "exit":
            break
        res = _execute_one(req["code"])
        res["id"] = req.get("id")
        sys.stdout.write(json.dumps(res) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
