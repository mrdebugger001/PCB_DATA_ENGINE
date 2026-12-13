"""EX-07 processor for Si7li/ltspice-spice-circuits preserving published train/test splits."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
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
from src.config import EngineConfig
from src.deduplication.dedup import compute_netlist_fingerprint
from src.graph_engine.bipartite import compute_graph_fingerprint
from src.normalization.normalizer import _is_ground_net, _is_power_net
from src.validation.spice_runner import SpiceRunner

_SPICE_DIRECTIVE_RE = re.compile(r"^\s*\.(tran|ac|dc|op|noise|tf|step|meas|param|lib|include|model|subckt)\b", re.IGNORECASE)


def _parse_spice_to_ir(
    record_id: str,
    split: str,
    netlist_text: str,
    asc_text: str,
) -> tuple[ProjectIR, list[str], str]:
    """Parse SPICE netlist text into Analog CircuitIR and ngspice-runnable netlist."""
    components: list[ComponentIR] = []
    nets_map: dict[str, list[tuple[str, str]]] = {}
    directives: list[str] = []
    has_analysis = False
    clean_lines: list[str] = ["* Si7li analog circuit"]

    for raw_line in (netlist_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("*") or line.startswith(";"):
            continue
        # Normalize LTspice non-ASCII micro sign
        line_ascii = line.replace("\u00b5", "u").replace("\u03bc", "u")
        if line_ascii.lower().startswith(".backanno"):
            continue
        if line_ascii.lower().startswith(".end"):
            continue
        clean_lines.append(line_ascii)
        m_dir = _SPICE_DIRECTIVE_RE.match(line_ascii)
        if m_dir:
            dname = m_dir.group(1).lower()
            directives.append(dname)
            if dname in {"tran", "ac", "dc", "op", "noise", "tf"}:
                has_analysis = True
            continue

        tokens = line_ascii.split()
        if len(tokens) < 3:
            continue
        ref = tokens[0]
        kind = ref[0].upper()
        # Standard SPICE 2-terminal (R, C, L, D, V, I) vs 3/4-terminal (Q, M, J) vs X subcircuit
        if kind in {"R", "C", "L", "D", "V", "I"} and len(tokens) >= 4:
            nodes = tokens[1:3]
            val = " ".join(tokens[3:])
        elif kind in {"Q", "M", "J"} and len(tokens) >= 5:
            nodes = tokens[1:4] if kind in {"Q", "J"} else tokens[1:5]
            val = tokens[len(nodes) + 1] if len(tokens) > len(nodes) + 1 else kind
        elif kind == "X" and len(tokens) >= 4:
            nodes = tokens[1:-1]
            val = tokens[-1]
        else:
            nodes = tokens[1:-1]
            val = tokens[-1]

        pins = []
        for p_idx, node_name in enumerate(nodes, start=1):
            pnum = str(p_idx)
            pins.append(PinIR(pin_id=f"{ref}.{pnum}", pin_number=pnum, pin_name=f"P{pnum}", electrical_type="passive"))
            nets_map.setdefault(node_name, []).append((ref, pnum))

        components.append(
            ComponentIR(
                ref=ref,
                original_identifier=val,
                value=val,
                pins=pins,
                properties={"spice_prefix": kind},
            )
        )

    if not has_analysis:
        clean_lines.append(".op")
    clean_lines.append(".end")
    runnable_spice = "\n".join(clean_lines) + "\n"

    nets: list[NetIR] = []
    connections: list[ConnectionIR] = []
    conn_idx = 0
    for n_idx, (nname, endpoints) in enumerate(sorted(nets_map.items()), start=1):
        nid = f"net_{n_idx}"
        is_gnd = nname == "0" or _is_ground_net(nname)
        is_pwr = is_gnd or _is_power_net(nname)
        nets.append(NetIR(net_id=nid, net_name=nname, original_net_name=nname, is_power_net=is_pwr, is_ground_net=is_gnd))
        if len(endpoints) >= 2:
            anchor = endpoints[0]
            for peer in endpoints[1:]:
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
                        electrical_relation="power" if is_pwr else "analog",
                    )
                )

    fam_hash = hashlib.sha256(
        json.dumps(sorted(f"{c.ref}:{c.value}" for c in components)).encode("utf-8")
    ).hexdigest()[:12]
    ir = ProjectIR(
        project_id=record_id,
        project_name=f"Si7li Analog {record_id}",
        family_id=f"si7li_{split}_{fam_hash}",
        source_id="si7li_analog",
        source_licence="MIT",
        spec=CircuitSpec(
            domain="analog_spice",
            supply_voltages=[n.net_name for n in nets if n.is_power_net],
            functional_blocks=sorted(set(directives)) or ["op"],
            constraints={"has_asc_schematic": bool(asc_text)},
        ),
        components=components,
        nets=nets,
        connections=connections,
        validation=ValidationIR(
            file_valid="PASS" if components else "FAIL",
            parser_valid="PASS" if components else "FAIL",
        ),
        provenance={"published_split": split},
    )
    return ir, sorted(set(directives)), runnable_spice


def process_si7li_analog(
    config: EngineConfig,
    repo: RegistryRepository,
    sim_sample_cap: int = 800,
) -> dict[str, Any]:
    """Process Si7li/ltspice-spice-circuits train & test parquets with ngspice verification."""
    data_dir = config.external_raw_dir / "si7li" / "data"
    train_pq = data_dir / "train-00000-of-00001.parquet"
    test_pq = data_dir / "test-00000-of-00001.parquet"
    if not train_pq.exists() or not test_pq.exists():
        raise FileNotFoundError(f"Si7li train/test parquets not found under {data_dir}")

    # Load Abijah netlist hashes to check cross-source overlap
    abijah_hashes: set[str] = set()
    abijah_net_path = config.processed_dir / "external" / "abijah" / "netlist_candidates.jsonl"
    if abijah_net_path.exists():
        with abijah_net_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    abijah_hashes.add(str(json.loads(line).get("netlist_hash", "")))

    out_proc = config.processed_dir / "external" / "si7li"
    out_proc.mkdir(parents=True, exist_ok=True)
    out_jsonl = out_proc / "si7li_analog.jsonl"
    sim_log_dir = config.artifacts_dir / "simulations" / "si7li"
    sim_log_dir.mkdir(parents=True, exist_ok=True)

    spice_runner = SpiceRunner(config.ngspice_path, config.ngspice_dll_path)

    stats = {
        "train_total": 0,
        "test_total": 0,
        "parsed_ok": 0,
        "abijah_overlap_count": 0,
        "internal_duplicate_count": 0,
        "sim_attempted": 0,
        "SIMULATION_PASS": 0,
        "SIMULATION_FAIL": 0,
        "SIMULATION_UNAVAILABLE": 0,
        "REQUIRES_REVIEW": 0,
    }

    seen_graph_fps: set[str] = set()
    with out_jsonl.open("w", encoding="utf-8") as out_fh:
        for split_name, pq_path in (("train", train_pq), ("test", test_pq)):
            pf = pq.ParquetFile(pq_path)
            idx = 0
            for batch in pf.iter_batches(batch_size=256):
                for row in batch.to_pylist():
                    idx += 1
                    stats[f"{split_name}_total"] += 1
                    rec_id = f"si7li_{split_name}_{idx:05d}"
                    netlist_text = str(row.get("netlist") or "")
                    asc_text = str(row.get("asc") or "")

                    ir, directives, runnable_spice = _parse_spice_to_ir(rec_id, split_name, netlist_text, asc_text)
                    if not ir.components:
                        continue
                    stats["parsed_ok"] += 1

                    net_fp = compute_netlist_fingerprint(ir)
                    graph_fp = compute_graph_fingerprint(ir)
                    is_abijah_dup = net_fp in abijah_hashes
                    if is_abijah_dup:
                        stats["abijah_overlap_count"] += 1
                    is_int_dup = graph_fp in seen_graph_fps
                    if is_int_dup:
                        stats["internal_duplicate_count"] += 1
                    seen_graph_fps.add(graph_fp)

                    # Run real ngspice simulation (all self-contained test + bounded self-contained train)
                    low_sp = runnable_spice.lower()
                    has_external_lib = ".lib " in low_sp or ".inc " in low_sp
                    has_unresolved_subckt = any(
                        c.properties.get("spice_prefix") == "X" for c in ir.components
                    ) and ".subckt" not in low_sp
                    should_sim = (split_name == "test") or (stats["sim_attempted"] < sim_sample_cap)
                    sim_class = "SIMULATION_UNAVAILABLE"
                    sim_rep: dict[str, Any] = {"status": "UNCHECKED", "classification": "SIMULATION_UNAVAILABLE"}
                    if has_external_lib or has_unresolved_subckt:
                        sim_class = "REQUIRES_REVIEW"
                        sim_rep = {"status": "UNCHECKED", "classification": "REQUIRES_REVIEW", "reason": "external_ltspice_model_or_subckt_dependency"}
                    elif should_sim and spice_runner.is_available():
                        stats["sim_attempted"] += 1
                        with tempfile.NamedTemporaryFile("w", suffix=".cir", delete=False, encoding="utf-8") as tf:
                            tf.write(runnable_spice)
                            cir_tmp = Path(tf.name)
                        try:
                            sim_rep = spice_runner.run_netlist(cir_tmp, sim_log_dir / f"{rec_id}.log", timeout_seconds=5.0)
                            sim_class = sim_rep.get("classification", "SIMULATION_FAIL")
                        finally:
                            cir_tmp.unlink(missing_ok=True)
                    elif not spice_runner.is_available():
                        sim_class = "SIMULATION_UNAVAILABLE"

                    stats[sim_class] = stats.get(sim_class, 0) + 1
                    ir.validation.simulation_pass = "PASS" if sim_class == "SIMULATION_PASS" else ("FAIL" if sim_class == "SIMULATION_FAIL" else "UNCHECKED")

                    out_rec = {
                        "record_id": rec_id,
                        "source_id": "si7li_analog",
                        "source_license": "MIT",
                        "partition_split": split_name,  # Preserve published split strictly!
                        "family_id": ir.family_id,
                        "netlist_fingerprint": net_fp,
                        "graph_fingerprint": graph_fp,
                        "is_abijah_duplicate": is_abijah_dup,
                        "is_internal_duplicate": is_int_dup,
                        "directives": directives,
                        "simulation_classification": sim_class,
                        "simulation_report": sim_rep,
                        "spice_netlist": netlist_text,
                        "ltspice_asc": asc_text,
                        "circuit_ir": ir.model_dump(),
                    }
                    out_fh.write(json.dumps(out_rec, default=str) + "\n")

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_id": "si7li_analog",
        "ngspice_available": spice_runner.is_available(),
        "stats": stats,
        "outputs": {"analog_jsonl": out_jsonl.as_posix()},
    }
    (out_proc / "si7li_processing_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (config.reports_dir / "spicesim_verification_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
