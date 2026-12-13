"""BCX-11: Hierarchical 7-task decomposition and context-length separation (Tasks A–G)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from src.board_ir.schemas import BoardSystemIR
from src.board_schematic.hierarchical import HIERARCHY_SECTIONS, board_to_skidl


SHORT_CONTEXT_LIMIT = 1536
TASK_IDS: tuple[str, ...] = (
    "task_a_board_spec",
    "task_b_power_tree",
    "task_c_signal_map",
    "task_d_circuit_ir_skidl",
    "task_e_hierarchical_schematic",
    "task_f_layout_constraints",
    "task_g_design_review_repair",
)

_CACHED_TOKENIZER: Any = None
_TOKENIZER_KIND: str = "uninitialized"


def _find_local_qwen3_tokenizer() -> tuple[Any, str]:
    global _CACHED_TOKENIZER, _TOKENIZER_KIND
    if _CACHED_TOKENIZER is not None:
        return _CACHED_TOKENIZER, _TOKENIZER_KIND

    # Check local HuggingFace cache & sibling PCB_LLM_TRAINING_ENGINE cache without network access
    candidates = [
        Path(r"D:\pcb ds\PCB_LLM_TRAINING_ENGINE\models"),
        Path.home() / ".cache" / "huggingface" / "hub",
    ]
    tok_json_paths: list[Path] = []
    for base in candidates:
        if base.exists():
            tok_json_paths.extend(base.glob("**/tokenizer.json"))

    if tok_json_paths:
        try:
            from tokenizers import Tokenizer  # type: ignore

            tok = Tokenizer.from_file(str(tok_json_paths[0]))
            _CACHED_TOKENIZER = tok
            _TOKENIZER_KIND = f"qwen3_bpe_local:{tok_json_paths[0].parent.name}"
            return _CACHED_TOKENIZER, _TOKENIZER_KIND
        except Exception:
            pass

    _CACHED_TOKENIZER = False
    _TOKENIZER_KIND = "deterministic_code_bpe_est"
    return False, _TOKENIZER_KIND


def count_qwen3_tokens(text: str) -> tuple[int, str]:
    """Count tokens using cached Qwen3 BPE tokenizer when present, else calibrated conservative estimator."""
    tok, kind = _find_local_qwen3_tokenizer()
    if tok:
        return len(tok.encode(text).ids), kind
    # Conservative code/JSON token estimate (~3.3 chars/token for structured SKiDL & JSON)
    est = max(1, int(round(len(text) / 3.3)))
    return est, kind


def _record_fingerprint(task_id: str, board_id: str, prompt: str, response: str) -> str:
    h = hashlib.sha256(f"{task_id}:{board_id}:{prompt}:{response}".encode("utf-8")).hexdigest()
    return h


def build_board_training_tasks(
    boards: list[BoardSystemIR],
    fault_repair_pairs: list[dict[str, Any]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Generate independent Task A–G SFT records with short (<=1536 tokens) vs long-context tagging."""
    buckets: dict[str, list[dict[str, Any]]] = {tid: [] for tid in TASK_IDS}

    for board in boards:
        family_id = board.parent_board_id or board.board_family
        partition = str(board.provenance.get("partition", "train"))
        rails_str = ", ".join(f"{r.net_name} ({r.nominal_v}V)" for r in board.power_tree.rails)
        ifaces_str = ", ".join(board.spec.interfaces)

        # --- Task A: System / Board Specification ---
        prompt_a = (
            f"Design an integrated PCB board specification for: {board.description}\n"
            f"Target family: {board.board_family}. Supply inputs: {', '.join(board.spec.supply_inputs)}. "
            f"Required rails: {rails_str}. Interfaces: {ifaces_str}."
        )
        resp_a = json.dumps(board.spec.model_dump(mode="json"), indent=2)
        tok_a, tok_src = count_qwen3_tokens(prompt_a + "\n" + resp_a)
        buckets["task_a_board_spec"].append({
            "task_id": "task_a_board_spec",
            "board_id": board.board_id,
            "family_id": family_id,
            "parent_board_id": board.parent_board_id,
            "partition": partition,
            "source_id": board.source_id,
            "source_licence": board.source_licence,
            "context_bucket": "short_context" if tok_a <= SHORT_CONTEXT_LIMIT else "long_context",
            "token_count": tok_a,
            "tokenizer": tok_src,
            "fingerprint": _record_fingerprint("task_a", board.board_id, prompt_a, resp_a),
            "messages": [
                {"role": "system", "content": "You are an embedded hardware systems architect. Output a verified BoardSpec JSON."},
                {"role": "user", "content": prompt_a},
                {"role": "assistant", "content": resp_a},
            ],
        })

        # --- Task B: Power Architecture & Power Tree ---
        prompt_b = (
            f"Construct the complete <=24V BoardPowerTreeIR and ThermalBudgetIR for '{board.board_name}' "
            f"({board.board_family}). Inputs: {board.spec.supply_inputs}; Required rails: {board.spec.required_rails}."
        )
        resp_b = json.dumps(
            {"power_tree": board.power_tree.model_dump(mode="json"), "thermal_budget": board.thermal_budget.model_dump(mode="json")},
            indent=2,
        )
        tok_b, _ = count_qwen3_tokens(prompt_b + "\n" + resp_b)
        buckets["task_b_power_tree"].append({
            "task_id": "task_b_power_tree",
            "board_id": board.board_id,
            "family_id": family_id,
            "parent_board_id": board.parent_board_id,
            "partition": partition,
            "source_id": board.source_id,
            "source_licence": board.source_licence,
            "context_bucket": "short_context" if tok_b <= SHORT_CONTEXT_LIMIT else "long_context",
            "token_count": tok_b,
            "tokenizer": tok_src,
            "fingerprint": _record_fingerprint("task_b", board.board_id, prompt_b, resp_b),
            "messages": [
                {"role": "system", "content": "You are a power electronics architect. Synthesize complete BoardPowerTreeIR JSON."},
                {"role": "user", "content": prompt_b},
                {"role": "assistant", "content": resp_b},
            ],
        })

        # --- Task C: Interface & Signal Mapping ---
        prompt_c = (
            f"Define verified SignalMapIR (signals, differential pairs, interface contracts) for '{board.board_name}' "
            f"supporting interfaces [{ifaces_str}] with voltage rails [{rails_str}]."
        )
        resp_c = json.dumps(board.signal_map.model_dump(mode="json"), indent=2)
        tok_c, _ = count_qwen3_tokens(prompt_c + "\n" + resp_c)
        buckets["task_c_signal_map"].append({
            "task_id": "task_c_signal_map",
            "board_id": board.board_id,
            "family_id": family_id,
            "parent_board_id": board.parent_board_id,
            "partition": partition,
            "source_id": board.source_id,
            "source_licence": board.source_licence,
            "context_bucket": "short_context" if tok_c <= SHORT_CONTEXT_LIMIT else "long_context",
            "token_count": tok_c,
            "tokenizer": tok_src,
            "fingerprint": _record_fingerprint("task_c", board.board_id, prompt_c, resp_c),
            "messages": [
                {"role": "system", "content": "You are a high-speed digital SI engineer. Produce verified SignalMapIR JSON."},
                {"role": "user", "content": prompt_c},
                {"role": "assistant", "content": resp_c},
            ],
        })

        # --- Task D: CircuitIR & SKiDL Generation ---
        comp_brief = "; ".join(f"{c.ref} ({c.mpn}, {c.footprint_id})" for c in board.components)
        prompt_d = (
            f"Generate canonical SKiDL Python implementation for '{board.board_name}' ({board.board_id}). "
            f"Verified components: {comp_brief}. Preserve exact pins and power rails [{rails_str}]."
        )
        resp_d = board_to_skidl(board)
        tok_d, _ = count_qwen3_tokens(prompt_d + "\n" + resp_d)
        buckets["task_d_circuit_ir_skidl"].append({
            "task_id": "task_d_circuit_ir_skidl",
            "board_id": board.board_id,
            "family_id": family_id,
            "parent_board_id": board.parent_board_id,
            "partition": partition,
            "source_id": board.source_id,
            "source_licence": board.source_licence,
            "context_bucket": "short_context" if tok_d <= SHORT_CONTEXT_LIMIT else "long_context",
            "token_count": tok_d,
            "tokenizer": tok_src,
            "fingerprint": _record_fingerprint("task_d", board.board_id, prompt_d, resp_d),
            "messages": [
                {"role": "system", "content": "You are a PCB synthesis AI. Generate clean, compilable SKiDL netlist Python code."},
                {"role": "user", "content": prompt_d},
                {"role": "assistant", "content": resp_d},
            ],
        })

        # --- Task E: Hierarchical Schematic Architecture ---
        section_map: dict[str, list[str]] = {sec_key: [] for sec_key, _, _ in HIERARCHY_SECTIONS}
        for c in board.components:
            z = str(c.properties.get("zone", "controller")).lower()
            section_map[z if z in section_map else "controller"].append(f"{c.ref} ({c.mpn})")
        prompt_e = (
            f"Partition components and power domains of '{board.board_name}' across the 9 canonical KiCad schematic hierarchy sheets."
        )
        resp_e = json.dumps(
            {
                "board_id": board.board_id,
                "hierarchy_sheets": [{"section": title, "components": section_map[k]} for k, _, title in HIERARCHY_SECTIONS],
                "clock_domains": [cd.model_dump(mode="json") for cd in board.architecture.clock_domains],
                "reset_domains": [rd.model_dump(mode="json") for rd in board.architecture.reset_domains],
            },
            indent=2,
        )
        tok_e, _ = count_qwen3_tokens(prompt_e + "\n" + resp_e)
        buckets["task_e_hierarchical_schematic"].append({
            "task_id": "task_e_hierarchical_schematic",
            "board_id": board.board_id,
            "family_id": family_id,
            "parent_board_id": board.parent_board_id,
            "partition": partition,
            "source_id": board.source_id,
            "source_licence": board.source_licence,
            "context_bucket": "short_context" if tok_e <= SHORT_CONTEXT_LIMIT else "long_context",
            "token_count": tok_e,
            "tokenizer": tok_src,
            "fingerprint": _record_fingerprint("task_e", board.board_id, prompt_e, resp_e),
            "messages": [
                {"role": "system", "content": "You are a schematic capture architect. Organize integrated boards into hierarchical KiCad sheets."},
                {"role": "user", "content": prompt_e},
                {"role": "assistant", "content": resp_e},
            ],
        })

        # --- Task F: PCB Layout & Placement Constraints ---
        prompt_f = (
            f"Produce PCB physical architecture, zone placement constraints, stackup ({board.architecture.copper_layers} layers), "
            f"and design rules for '{board.board_name}'."
        )
        resp_f = json.dumps(
            {
                "architecture": board.architecture.model_dump(mode="json"),
                "design_rules": board.board_layout.design_rules.model_dump(mode="json") if board.board_layout else {},
            },
            indent=2,
        )
        tok_f, _ = count_qwen3_tokens(prompt_f + "\n" + resp_f)
        buckets["task_f_layout_constraints"].append({
            "task_id": "task_f_layout_constraints",
            "board_id": board.board_id,
            "family_id": family_id,
            "parent_board_id": board.parent_board_id,
            "partition": partition,
            "source_id": board.source_id,
            "source_licence": board.source_licence,
            "context_bucket": "short_context" if tok_f <= SHORT_CONTEXT_LIMIT else "long_context",
            "token_count": tok_f,
            "tokenizer": tok_src,
            "fingerprint": _record_fingerprint("task_f", board.board_id, prompt_f, resp_f),
            "messages": [
                {"role": "system", "content": "You are a PCB layout engineer. Define placement zones, stackup, and IPC design rules."},
                {"role": "user", "content": prompt_f},
                {"role": "assistant", "content": resp_f},
            ],
        })

    # --- Task G: Design Verification & Fault Repair ---
    for pair in (fault_repair_pairs or []):
        rep_b = pair["repaired_board"]
        prompt_g = (
            f"Diagnose and repair the board-level engineering defect '{pair['fault_category']}' on board '{pair['pair_id']}'. "
            f"Observed errors: {json.dumps(pair['fault_report'])}"
        )
        resp_g = json.dumps(
            {
                "fault_category": pair["fault_category"],
                "repair_action": pair["repair_summary"],
                "repaired_power_tree": rep_b["power_tree"],
                "repaired_signal_map": rep_b["signal_map"],
            },
            indent=2,
        )
        tok_g, tok_src_g = count_qwen3_tokens(prompt_g + "\n" + resp_g)
        buckets["task_g_design_review_repair"].append({
            "task_id": "task_g_design_review_repair",
            "board_id": rep_b["board_id"],
            "family_id": pair["fault_category"],
            "parent_board_id": pair["pair_id"],
            "source_id": "abae_v3_fault_repair",
            "source_licence": "MIT",
            "context_bucket": "short_context" if tok_g <= SHORT_CONTEXT_LIMIT else "long_context",
            "token_count": tok_g,
            "tokenizer": tok_src_g,
            "fingerprint": _record_fingerprint("task_g", pair["pair_id"], prompt_g, resp_g),
            "messages": [
                {"role": "system", "content": "You are a principal PCB verification engineer. Identify electrical/layout faults and specify exact repairs."},
                {"role": "user", "content": prompt_g},
                {"role": "assistant", "content": resp_g},
            ],
        })

    return buckets
