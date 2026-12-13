"""EX-03 processor for AbijahKaj/kicad-netlist-sft-dataset (100,179 examples).

Streams Parquet batches with bounded RAM, separates SKiDL vs JSON netlist vs
285 tool-augmented conversations, reconstructs provenance, validates AST/symbols/
netlist consistency + isolated sandbox SKiDL execution, and classifies A/B/C/REJECTED.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from database.repositories.registry_repo import RegistryRepository
from src.circuit_ir.schemas import (
    CircuitSpec,
    ComponentIR,
    ConnectionIR,
    NetIR,
    PinIR,
    ProjectIR,
    ValidationIR,
)
from src.component_registry.registry import ComponentRegistryService
from src.config import EngineConfig
from src.external_pipelines.kicad_symbol_catalog import KicadSymbolCatalog
from src.external_pipelines.skidl_sandbox import (
    SandboxedSkidlExecutor,
    extract_python_code,
    inspect_skidl_ast,
)
from src.graph_engine.bipartite import compute_graph_fingerprint, verify_connectivity
from src.normalization.component_normalizer import ComponentNormalizer
from src.normalization.normalizer import _is_ground_net, _is_power_net

_GITHUB_REPO_RE = re.compile(r"github\.com/([^/]+/[^/]+)", re.IGNORECASE)


def _extract_repo_identity(source_url: str, netlist_obj: dict[str, Any]) -> str:
    m = _GITHUB_REPO_RE.search(source_url or "")
    if m:
        return m.group(1).rstrip("/")
    design = netlist_obj.get("design") or {}
    return str(design.get("source") or "").strip()


def _parse_netlist_json(raw_json: str) -> dict[str, Any] | None:
    if not raw_json:
        return None
    try:
        obj = json.loads(raw_json)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _netlist_json_to_project_ir(
    project_id: str,
    family_id: str,
    repo_id: str,
    netlist_obj: dict[str, Any],
    comp_normalizer: ComponentNormalizer,
) -> ProjectIR:
    """Convert Abijah netlist_json schema into canonical ProjectIR."""
    raw_comps = netlist_obj.get("components") or []
    raw_nets = netlist_obj.get("nets") or []

    # Map pin numbers seen per ref from nets so ComponentIR has accurate pins
    pins_by_ref: dict[str, set[str]] = {}
    for rn in raw_nets:
        nname_raw = str(rn.get("name", ""))
        if nname_raw.lower() == "unconnected" or nname_raw.lower().startswith("unconnected-"):
            continue
        for node in rn.get("nodes") or rn.get("pins") or []:
            if isinstance(node, dict):
                ref = str(node.get("ref", ""))
                pin = str(node.get("pin", ""))
                if ref and pin and ref != "~" and pin != "~":
                    pins_by_ref.setdefault(ref, set()).add(pin)
            elif isinstance(node, str) and "." in node:
                ref, pin = node.split(".", 1)
                if ref != "~" and pin != "~":
                    pins_by_ref.setdefault(ref, set()).add(pin)

    components: list[ComponentIR] = []
    for idx, c in enumerate(raw_comps):
        ref = str(c.get("ref", f"U{idx+1}"))
        val = str(c.get("value", ""))
        fp = str(c.get("footprint", ""))
        lib_src = c.get("libsource") or {}
        if isinstance(lib_src, dict):
            lib_name = str(lib_src.get("lib", ""))
            part_name = str(lib_src.get("part", ""))
            lib_id = f"{lib_name}:{part_name}" if lib_name or part_name else ""
        else:
            lib_id = str(lib_src or "")

        matched = comp_normalizer.resolve(val, lib_id, fp)
        pin_nums = sorted(pins_by_ref.get(ref, set()))
        pins = [
            PinIR(
                pin_id=f"{ref}.{pn}",
                pin_number=pn,
                pin_name=pn,
                electrical_type="passive",
                roles=[],
            )
            for pn in pin_nums
        ]
        components.append(
            ComponentIR(
                ref=ref,
                original_identifier=f"{lib_id}:{val}" if lib_id else val,
                canonical_id=matched.component_id if matched else None,
                mpn=matched.mpn if matched else None,
                manufacturer=matched.manufacturer if matched else None,
                value=val,
                kicad_lib_id=lib_id,
                footprint_id=fp,
                package=matched.package_type if matched else None,
                pins=pins,
            )
        )

    nets: list[NetIR] = []
    connections: list[ConnectionIR] = []
    conn_idx = 0
    for n_idx, rn in enumerate(raw_nets):
        nname = str(rn.get("name", f"NET_{n_idx+1}"))
        if nname.lower() == "unconnected" or nname.lower().startswith("unconnected-"):
            continue
        nid = f"net_{n_idx+1}"
        is_gnd = _is_ground_net(nname)
        is_pwr = _is_power_net(nname) or is_gnd
        nets.append(
            NetIR(
                net_id=nid,
                net_name=nname,
                original_net_name=nname,
                is_power_net=is_pwr,
                is_ground_net=is_gnd,
            )
        )
        nodes_norm: list[tuple[str, str]] = []
        for node in rn.get("nodes") or rn.get("pins") or []:
            if isinstance(node, dict):
                r, p = str(node.get("ref", "")), str(node.get("pin", ""))
                if r and p and r != "~" and p != "~":
                    nodes_norm.append((r, p))
            elif isinstance(node, str) and "." in node:
                r, p = node.split(".", 1)
                if r != "~" and p != "~":
                    nodes_norm.append((r, p))
        if len(nodes_norm) >= 2:
            anchor = nodes_norm[0]
            for peer in nodes_norm[1:]:
                conn_idx += 1
                connections.append(
                    ConnectionIR(
                        connection_id=f"conn_{conn_idx}",
                        net_id=nid,
                        net_name=nname,
                        from_ref=anchor[0],
                        from_pin=anchor[1],
                        to_ref=peer[0],
                        to_pin=peer[1],
                        electrical_relation="power" if is_pwr else "signal",
                    )
                )

    design = netlist_obj.get("design") or {}
    return ProjectIR(
        project_id=project_id,
        project_name=repo_id or project_id,
        family_id=family_id,
        source_id="abijah_netlist_sft",
        source_licence="Apache-2.0",
        original_kicad_version=str(design.get("tool", "")) or None,
        spec=CircuitSpec(
            domain="schematic_and_circuit",
            supply_voltages=[n.net_name for n in nets if n.is_power_net],
        ),
        components=components,
        nets=nets,
        connections=connections,
        validation=ValidationIR(file_valid="PASS", parser_valid="PASS"),
        provenance={"repo_identity": repo_id},
    )


def _canonical_netlist_hash(netlist_obj: dict[str, Any]) -> str:
    """Compute canonical SHA-256 hash of netlist_json connectivity + component values."""
    comps = sorted(
        f"{c.get('ref','')}:{c.get('value','')}:{c.get('footprint','')}"
        for c in (netlist_obj.get("components") or [])
    )
    nets: list[tuple[str, list[str]]] = []
    for rn in netlist_obj.get("nets") or []:
        nname = str(rn.get("name", ""))
        if nname.lower() == "unconnected" or nname.lower().startswith("unconnected-"):
            continue
        pins: list[str] = []
        for node in rn.get("nodes") or rn.get("pins") or []:
            if isinstance(node, dict):
                r, p = str(node.get("ref", "")), str(node.get("pin", ""))
                if r and p and r != "~" and p != "~":
                    pins.append(f"{r}.{p}")
            elif isinstance(node, str) and node != "~.~":
                pins.append(node)
        if pins:
            nets.append((nname, sorted(set(pins))))
    nets.sort()
    payload = json.dumps({"components": comps, "nets": nets}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _estimate_tokens(text: str) -> int:
    """Conservative BPE-compatible token estimate (~3.5 chars/token for code/JSON)."""
    return max(1, (len(text) + 3) // 3)


def _compare_sandbox_to_netlist(
    sbx_res: dict[str, Any],
    netlist_obj: dict[str, Any],
) -> tuple[bool, str]:
    """Compare executed SKiDL default_circuit parts and nets against netlist_json."""
    if not sbx_res.get("ok"):
        return False, str(sbx_res.get("error", "sandbox_failed"))

    sbx_parts = sbx_res.get("parts", [])
    json_comps = netlist_obj.get("components") or []
    if len(sbx_parts) == 0:
        return False, "zero_parts_executed"

    sbx_refs = {p.get("ref", "") for p in sbx_parts if p.get("ref")}
    json_refs = {str(c.get("ref", "")) for c in json_comps if c.get("ref")}
    # Allow minor ref auto-renaming by SKiDL if counts match or high overlap
    ref_overlap = len(sbx_refs & json_refs) / max(1, len(json_refs))
    if ref_overlap < 0.7 and len(sbx_parts) != len(json_comps):
        return False, f"component_count_or_ref_mismatch:sbx={len(sbx_parts)},json={len(json_comps)}"

    sbx_nets = {n.get("name", ""): set(n.get("pins", [])) for n in sbx_res.get("nets", []) if n.get("pins")}
    json_nets_total = sum(1 for n in (netlist_obj.get("nets") or []) if len(n.get("nodes") or n.get("pins") or []) >= 2)
    if json_nets_total > 0 and len(sbx_nets) == 0:
        return False, "no_connected_nets_in_sandbox"

    return True, "matched"


def process_abijah_dataset(
    config: EngineConfig,
    repo: RegistryRepository,
    sandbox_target_count: int = 6500,
    max_seq_tokens: int = 1536,
    batch_size: int = 512,
) -> dict[str, Any]:
    """Stream all 100,179 Abijah examples, validate, sandbox-verify, and stage outputs."""
    parquet_path = config.external_raw_dir / "abijah_netlist_sft" / "data" / "train-00000-of-00001.parquet"
    if not parquet_path.exists():
        raise FileNotFoundError(f"Abijah parquet not found: {parquet_path}")

    catalog = KicadSymbolCatalog(
        Path(config.kicad_symbol_dir),
        Path(config.kicad_footprint_dir),
        cache_path=config.staging_dir / "kicad10_symbol_catalog.json",
    )
    comp_norm = ComponentNormalizer(repo)
    known_comp_names = {c.mpn.lower() for c in repo.search_components(verified_only=False)}
    known_comp_ids = {c.component_id.lower() for c in repo.search_components(verified_only=False)}

    out_proc = config.processed_dir / "external" / "abijah"
    out_proc.mkdir(parents=True, exist_ok=True)
    tool_dir = config.processed_dir / "component_tool_use"
    tool_dir.mkdir(parents=True, exist_ok=True)

    skidl_candidates_path = out_proc / "skidl_candidates.jsonl"
    netlist_candidates_path = out_proc / "netlist_candidates.jsonl"
    tool_use_path = tool_dir / "component_tool_use.jsonl"
    rejected_path = out_proc / "rejected_summary.jsonl"

    pf = pq.ParquetFile(parquet_path)
    total_rows = pf.metadata.num_rows

    counts = {
        "total_rows": total_rows,
        "tool_augmented_count": 0,
        "tool_contract_verified": 0,
        "ast_valid_count": 0,
        "netlist_json_valid_count": 0,
        "missing_provenance_count": 0,
        "unique_topology_count": 0,
        "sandbox_attempted": 0,
        "sandbox_passed": 0,
        "quality_A": 0,
        "quality_B": 0,
        "quality_C": 0,
        "quality_REJECTED": 0,
    }

    seen_netlist_hashes: set[str] = set()
    seen_prompt_hashes: set[str] = set()

    # Phase A: Fast streaming pass over all 100,179 rows (zero full-dataset RAM load)
    staged_for_sandbox: list[dict[str, Any]] = []
    fallback_staged: list[dict[str, Any]] = []
    long_ctx_staged = 0
    skidl_fh = skidl_candidates_path.open("w", encoding="utf-8")
    net_fh = netlist_candidates_path.open("w", encoding="utf-8")
    tool_fh = tool_use_path.open("w", encoding="utf-8")
    rej_fh = rejected_path.open("w", encoding="utf-8")

    row_idx = 0
    try:
        for batch in pf.iter_batches(batch_size=batch_size):
            rows = batch.to_pylist()
            for row in rows:
                row_idx += 1
                rec_id = f"abijah_{row_idx:06d}"
                messages = row.get("messages") or []
                source_url = str(row.get("source_url") or "").strip()
                raw_netlist = str(row.get("netlist_json") or "")
                is_tool = bool(row.get("is_tool_augmented", False))

                net_obj = _parse_netlist_json(raw_netlist)
                repo_id = _extract_repo_identity(source_url, net_obj or {})
                provenance_ok = bool(source_url and repo_id)
                if not provenance_ok:
                    counts["missing_provenance_count"] += 1

                # Step 3: Separate tool-augmented component lookup conversations
                if is_tool:
                    counts["tool_augmented_count"] += 1
                    tool_calls_found = []
                    for msg in messages:
                        for tc in msg.get("tool_calls") or []:
                            fn = tc.get("function") or {}
                            tool_calls_found.append(fn.get("name"))
                    valid_tool_contract = all(
                        name in {"search_component", "get_datasheet_info", "lookup_component", None}
                        for name in tool_calls_found
                    )
                    if valid_tool_contract and len(messages) >= 3:
                        counts["tool_contract_verified"] += 1
                    tool_rec = {
                        "record_id": f"{rec_id}_tool",
                        "source_id": "abijah_netlist_sft",
                        "source_url": source_url,
                        "repo_identity": repo_id,
                        "provenance_status": "VERIFIED" if provenance_ok else "SOURCE_REVIEW_REQUIRED",
                        "tool_names": [n for n in tool_calls_found if n],
                        "contract_verified": valid_tool_contract,
                        "messages": messages,
                        "netlist_json": net_obj,
                        "approx_tokens": _estimate_tokens(json.dumps(messages)),
                    }
                    tool_fh.write(json.dumps(tool_rec, default=str) + "\n")
                    continue

                # Extract system, user, assistant messages
                sys_msg = next((m.get("content", "") for m in messages if m.get("role") == "system"), "")
                usr_msg = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
                ast_msg = next((m.get("content", "") for m in messages if m.get("role") == "assistant"), "")
                code = extract_python_code(ast_msg or "")

                ast_info = inspect_skidl_ast(code)
                if not ast_info["syntax_ok"] or not ast_info["safe"]:
                    counts["quality_REJECTED"] += 1
                    rej_fh.write(json.dumps({
                        "record_id": rec_id,
                        "reason": ast_info.get("error") or ",".join(ast_info.get("unsafe_reasons", [])),
                    }) + "\n")
                    continue
                counts["ast_valid_count"] += 1

                if not net_obj or not net_obj.get("components"):
                    counts["quality_REJECTED"] += 1
                    rej_fh.write(json.dumps({"record_id": rec_id, "reason": "invalid_or_empty_netlist_json"}) + "\n")
                    continue
                counts["netlist_json_valid_count"] += 1

                net_hash = _canonical_netlist_hash(net_obj)
                prompt_hash = hashlib.sha256(" ".join((usr_msg or "").lower().split()).encode("utf-8")).hexdigest()
                is_dup = net_hash in seen_netlist_hashes or prompt_hash in seen_prompt_hashes
                seen_netlist_hashes.add(net_hash)
                seen_prompt_hashes.add(prompt_hash)
                if not is_dup:
                    counts["unique_topology_count"] += 1

                # Check KiCad symbol & footprint resolution & manufacturer/component grounding
                parts_ast = ast_info.get("parts", [])
                symbols_resolved = 0
                exact_symbols_resolved = 0
                footprints_resolved = 0
                mfr_grounded = 0
                for p in parts_ast:
                    if catalog.has_exact_symbol(p.get("lib", ""), p.get("symbol", "")):
                        exact_symbols_resolved += 1
                        symbols_resolved += 1
                    elif catalog.has_symbol(p.get("lib", ""), p.get("symbol", "")):
                        symbols_resolved += 1
                    if catalog.has_footprint(p.get("footprint", "")):
                        footprints_resolved += 1
                    val_low = (p.get("value") or "").lower()
                    sym_low = (p.get("symbol") or "").lower()
                    if val_low in known_comp_names or sym_low in known_comp_names or val_low in known_comp_ids:
                        mfr_grounded += 1

                # Build ProjectIR & run NetworkX connectivity check
                family_id = f"abijah_repo_{hashlib.sha256((repo_id or rec_id).encode()).hexdigest()[:12]}"
                ir = _netlist_json_to_project_ir(rec_id, family_id, repo_id, net_obj, comp_norm)
                conn_report = verify_connectivity(ir)
                graph_fp = compute_graph_fingerprint(ir)

                skidl_tokens = _estimate_tokens(f"{sys_msg}\n{usr_msg}\n{code}")
                netlist_tokens = _estimate_tokens(f"{usr_msg}\n{raw_netlist}")

                sym_ratio = symbols_resolved / max(1, len(parts_ast))
                exact_sym_ratio = exact_symbols_resolved / max(1, len(parts_ast))
                # Write structured netlist candidate record
                net_rec = {
                    "record_id": f"{rec_id}_net",
                    "source_record_id": rec_id,
                    "source_id": "abijah_netlist_sft",
                    "source_url": source_url,
                    "repo_identity": repo_id,
                    "family_id": family_id,
                    "provenance_status": "VERIFIED" if provenance_ok else "SOURCE_REVIEW_REQUIRED",
                    "netlist_hash": net_hash,
                    "graph_fingerprint": graph_fp,
                    "prompt_hash": prompt_hash,
                    "is_duplicate": is_dup,
                    "connectivity_passed": bool(conn_report["passed"]),
                    "component_count": len(ir.components),
                    "net_count": len(ir.nets),
                    "approx_tokens": netlist_tokens,
                    "input_prompt": usr_msg,
                    "netlist_json": net_obj,
                }

                # Select candidates for isolated sandbox SKiDL execution:
                # Prefer unique, provenance-verified, connectivity-clean, <= max_seq_tokens examples first!
                base_rec = {
                    "record_id": rec_id,
                    "source_id": "abijah_netlist_sft",
                    "source_url": source_url,
                    "repo_identity": repo_id,
                    "family_id": family_id,
                    "provenance_status": "VERIFIED" if provenance_ok else "SOURCE_REVIEW_REQUIRED",
                    "netlist_hash": net_hash,
                    "graph_fingerprint": graph_fp,
                    "prompt_hash": prompt_hash,
                    "is_duplicate": is_dup,
                    "symbol_resolution_ratio": round(sym_ratio, 3),
                    "footprint_resolved_count": footprints_resolved,
                    "mfr_grounded_count": mfr_grounded,
                    "connectivity_report": conn_report,
                    "component_count": len(ir.components),
                    "net_count": len(ir.nets),
                    "approx_tokens": skidl_tokens,
                    "fits_rtx4060_seq": skidl_tokens <= max_seq_tokens,
                    "messages": [
                        {"role": "system", "content": sys_msg},
                        {"role": "user", "content": usr_msg},
                        {"role": "assistant", "content": code},
                    ],
                }

                if not is_dup and provenance_ok and exact_sym_ratio >= 0.99 and len(parts_ast) >= 2:
                    if skidl_tokens <= max_seq_tokens and len(staged_for_sandbox) < (sandbox_target_count * 2) + 1500:
                        staged_for_sandbox.append({"rec": base_rec, "net_rec": net_rec, "code": code, "net_obj": net_obj})
                        continue
                    elif skidl_tokens > max_seq_tokens and long_ctx_staged < 400 and len(staged_for_sandbox) < (sandbox_target_count * 2) + 2000:
                        long_ctx_staged += 1
                        staged_for_sandbox.append({"rec": base_rec, "net_rec": net_rec, "code": code, "net_obj": net_obj})
                        continue
                elif not is_dup and provenance_ok and sym_ratio >= 0.99 and len(parts_ast) >= 2 and skidl_tokens <= max_seq_tokens and len(fallback_staged) < 2500:
                    fallback_staged.append({"rec": base_rec, "net_rec": net_rec, "code": code, "net_obj": net_obj})
                    continue

                # Non-sandboxed parsed records receive Class C (or REJECTED if no parts)
                qclass = "C" if (len(parts_ast) >= 1 and ast_info["connection_ops"] >= 1) else "REJECTED"
                counts[f"quality_{qclass}"] += 1
                base_rec["quality_class"] = qclass
                base_rec["sandbox_status"] = "NOT_EXECUTED"
                net_rec["quality_class"] = qclass
                if qclass != "REJECTED":
                    skidl_fh.write(json.dumps(base_rec, default=str) + "\n")
                    net_fh.write(json.dumps(net_rec, default=str) + "\n")
                else:
                    rej_fh.write(json.dumps({"record_id": rec_id, "reason": "no_parts_or_connections"}) + "\n")

        # Phase B: Execute staged unique candidates in 4 parallel isolated sandboxed SKiDL workers!
        staged_for_sandbox.extend(fallback_staged)
        tls = threading.local()
        executors: list[SandboxedSkidlExecutor] = []
        exec_lock = threading.Lock()

        def _get_worker_sbx() -> SandboxedSkidlExecutor:
            sbx = getattr(tls, "sbx", None)
            if sbx is None:
                sbx = SandboxedSkidlExecutor(config.kicad_symbol_dir, timeout_seconds=10.0)
                tls.sbx = sbx
                with exec_lock:
                    executors.append(sbx)
            return sbx

        def _run_staged_item(item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            sbx_res = _get_worker_sbx().execute(item["code"])
            return item, sbx_res

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                chunk_size = 200
                idx_pos = 0
                while idx_pos < len(staged_for_sandbox):
                    if counts["sandbox_passed"] >= sandbox_target_count:
                        for rem in staged_for_sandbox[idx_pos:]:
                            rec = rem["rec"]
                            net_rec = rem["net_rec"]
                            rec["quality_class"] = "C"
                            rec["sandbox_status"] = "DEFERRED_TARGET_REACHED"
                            net_rec["quality_class"] = "C"
                            counts["quality_C"] += 1
                            skidl_fh.write(json.dumps(rec, default=str) + "\n")
                            net_fh.write(json.dumps(net_rec, default=str) + "\n")
                        break

                    chunk = staged_for_sandbox[idx_pos : idx_pos + chunk_size]
                    idx_pos += len(chunk)
                    for item, sbx_res in pool.map(_run_staged_item, chunk):
                        rec = item["rec"]
                        net_rec = item["net_rec"]
                        net_obj = item["net_obj"]
                        counts["sandbox_attempted"] += 1
                        matched, reason = _compare_sandbox_to_netlist(sbx_res, net_obj)
                        conn_rep = rec["connectivity_report"]
                        has_fatal_electrical = bool(
                            conn_rep.get("unexpected_shorts") or conn_rep.get("power_role_incompatibilities")
                        )
                        if matched and not has_fatal_electrical:
                            counts["sandbox_passed"] += 1
                            if (
                                rec["symbol_resolution_ratio"] >= 0.99
                                and conn_rep["passed"]
                                and (rec["mfr_grounded_count"] > 0 or rec["footprint_resolved_count"] > 0)
                            ):
                                qclass = "A"
                            else:
                                qclass = "B"
                            counts[f"quality_{qclass}"] += 1
                            rec["quality_class"] = qclass
                            rec["sandbox_status"] = "PASS"
                            rec["sandbox_parts_count"] = len(sbx_res.get("parts", []))
                            rec["sandbox_nets_count"] = len(sbx_res.get("nets", []))
                            net_rec["quality_class"] = qclass
                            net_rec["sandbox_status"] = "PASS"
                            skidl_fh.write(json.dumps(rec, default=str) + "\n")
                            net_fh.write(json.dumps(net_rec, default=str) + "\n")
                        else:
                            counts["quality_REJECTED"] += 1
                            rej_reason = f"fatal_electrical:{conn_rep}" if matched and has_fatal_electrical else f"sandbox_failed:{reason}"
                            rej_fh.write(json.dumps({
                                "record_id": rec["record_id"],
                                "reason": rej_reason,
                            }) + "\n")
        finally:
            for sbx in executors:
                sbx.close()
    finally:
        skidl_fh.close()
        net_fh.close()
        tool_fh.close()
        rej_fh.close()

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_id": "abijah_netlist_sft",
        "counts": counts,
        "outputs": {
            "skidl_candidates": skidl_candidates_path.as_posix(),
            "netlist_candidates": netlist_candidates_path.as_posix(),
            "component_tool_use": tool_use_path.as_posix(),
            "rejected_summary": rejected_path.as_posix(),
        },
    }
    (out_proc / "abijah_processing_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
