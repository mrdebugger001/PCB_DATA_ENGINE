"""Exact Qwen3 BPE tokenizer distribution checker using cached training tokenizer (RTX 4060 Rule 3)."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any


_TOKENIZER_SCRIPT = r"""
import json, sys
from pathlib import Path
from transformers import AutoTokenizer

model_id = sys.argv[1]
max_seq = int(sys.argv[2])
paths = json.loads(sys.argv[3])
tok = AutoTokenizer.from_pretrained(model_id, local_files_only=True)
out = {}
for name, pstr in paths.items():
    p = Path(pstr)
    if not p.exists():
        continue
    lens = []
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            if "messages" in row and isinstance(row["messages"], list):
                try:
                    text = tok.apply_chat_template(row["messages"], tokenize=False, add_generation_prompt=False)
                except Exception:
                    text = "\n".join(str(m.get("content", "")) for m in row["messages"])
            elif "netlist_json" in row:
                text = f"{row.get('input_prompt', '')}\n{json.dumps(row['netlist_json'])}"
            else:
                text = json.dumps(row)
            ids = tok(text, add_special_tokens=False)["input_ids"]
            lens.append(len(ids))
    if lens:
        s = sorted(lens)
        n = len(s)
        out[name] = {
            "count": n,
            "min_qwen3_tokens": s[0],
            "max_qwen3_tokens": s[-1],
            "avg_qwen3_tokens": round(sum(s) / n, 1),
            "p50_qwen3_tokens": s[int(0.50 * (n - 1))],
            "p95_qwen3_tokens": s[int(0.95 * (n - 1))],
            "p99_qwen3_tokens": s[int(0.99 * (n - 1))],
            "within_max_seq_len": sum(1 for x in s if x <= max_seq),
            "over_max_seq_len": sum(1 for x in s if x > max_seq),
            "max_seq_len": max_seq,
        }
print(json.dumps(out))
"""


_ROW_LEN_SCRIPT = r"""
import json, sys
from pathlib import Path
from transformers import AutoTokenizer

model_id = sys.argv[1]
jsonl_path = Path(sys.argv[2])
tok = AutoTokenizer.from_pretrained(model_id, local_files_only=True)
lengths = {}
with jsonl_path.open("r", encoding="utf-8") as fh:
    for line in fh:
        if not line.strip():
            continue
        row = json.loads(line)
        try:
            text = tok.apply_chat_template(row["messages"], tokenize=False, add_generation_prompt=False)
        except Exception:
            text = "\n".join(str(m.get("content", "")) for m in row["messages"])
        lengths[row["sample_id"]] = len(tok(text, add_special_tokens=False)["input_ids"])
print(json.dumps(lengths))
"""


def compute_exact_qwen3_row_lengths(
    rows: list[dict[str, Any]],
    model_id: str = "unsloth/DeepSeek-R1-0528-Qwen3-8B-bnb-4bit",
    training_python: Path = Path(r"D:\pcb ds\PCB_LLM_TRAINING_ENGINE\.venv\Scripts\python.exe"),
) -> dict[str, int]:
    """Compute exact Qwen3 BPE token count per message row using cached tokenizer."""
    if not rows or not training_python.exists():
        return {}
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False, encoding="utf-8") as fh:
            tmp_path = Path(fh.name)
            for row in rows:
                fh.write(json.dumps({"sample_id": row["sample_id"], "messages": row["messages"]}, ensure_ascii=False) + "\n")
        proc = subprocess.run(
            [str(training_python), "-c", _ROW_LEN_SCRIPT, model_id, str(tmp_path)],
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        return json.loads(proc.stdout.splitlines()[-1])
    except Exception:
        return {}
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def compute_exact_qwen3_token_distributions(
    collections: dict[str, Path],
    model_id: str = "unsloth/DeepSeek-R1-0528-Qwen3-8B-bnb-4bit",
    max_seq_len: int = 1536,
    training_python: Path = Path(r"D:\pcb ds\PCB_LLM_TRAINING_ENGINE\.venv\Scripts\python.exe"),
) -> dict[str, Any]:
    """Run exact Qwen3 tokenizer stats in subprocess using PCB_LLM_TRAINING_ENGINE venv if available."""
    if not training_python.exists():
        return {"available": False, "reason": f"Training python not found: {training_python}"}
    payload = {k: str(v) for k, v in collections.items() if v.exists()}
    try:
        proc = subprocess.run(
            [str(training_python), "-c", _TOKENIZER_SCRIPT, model_id, str(max_seq_len), json.dumps(payload)],
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {"available": False, "reason": proc.stderr.strip()[:400]}
        return {"available": True, "model_id": model_id, "distributions": json.loads(proc.stdout.splitlines()[-1])}
    except Exception as exc:
        return {"available": False, "reason": str(exc)}
