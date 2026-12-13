"""Canonical CircuitIR normalizer for KiCad projects and structured netlist dicts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from database.repositories.registry_repo import RegistryRepository
from src.circuit_ir.schemas import (
    BoardIR,
    CircuitSpec,
    ComponentIR,
    ConnectionIR,
    DesignRulesIR,
    FootprintIR,
    LayerIR,
    NetIR,
    PinIR,
    ProjectIR,
    TrackIR,
    ValidationIR,
    ViaIR,
)
from src.normalization.component_normalizer import ComponentNormalizer
from src.parsers.kicad_extractor import ExtractedKicadProject


def _is_power_net(name: str) -> bool:
    up = name.upper()
    return any(tok in up for tok in ("VCC", "VDD", "VBUS", "3V3", "3.3V", "5V", "12V", "VIN", "VOUT", "PWR"))


def _is_ground_net(name: str) -> bool:
    up = name.upper()
    return up in {"GND", "AGND", "DGND", "VSS", "PGND"} or "GND" in up


class CircuitNormalizer:
    """Converts extracted KiCad projects or generic netlist dicts into canonical ProjectIR."""

    def __init__(self, repo: RegistryRepository, output_dir: Path | None = None) -> None:
        self.repo = repo
        self.comp_normalizer = ComponentNormalizer(repo)
        self.output_dir = output_dir
        if self.output_dir:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    def from_extracted_kicad(
        self,
        extracted: ExtractedKicadProject,
        project_id: str,
        family_id: str | None = None,
        source_licence: str = "",
    ) -> ProjectIR:
        components: list[ComponentIR] = []
        sch_symbols = (extracted.schematic or {}).get("symbols", [])
        net_components = (extracted.netlist or {}).get("components", [])

        source_comps = sch_symbols if sch_symbols else net_components
        for idx, sym in enumerate(source_comps):
            ref = sym.get("ref", f"U{idx+1}")
            val = sym.get("value", "")
            lib_id = sym.get("lib_id", "")
            fp = sym.get("footprint", "")
            matched = self.comp_normalizer.resolve(val, lib_id, fp)

            pins: list[PinIR] = []
            raw_pins = sym.get("pins", [])
            if not raw_pins and matched is not None:
                raw_pins = [
                    {
                        "pin_number": pm["pin_number"],
                        "pin_name": pm["manufacturer_pin_name"],
                        "electrical_type": pm.get("electrical_type", "passive"),
                        "roles": pm.get("roles", []),
                    }
                    for pm in (matched.pin_mappings or [])
                ]

            for p in raw_pins:
                pnum = str(p.get("pin_number", ""))
                pname = str(p.get("pin_name", pnum))
                roles = list(p.get("roles", []))
                etype = str(p.get("electrical_type", "passive"))
                pins.append(
                    PinIR(
                        pin_id=f"{ref}.{pnum}",
                        pin_number=pnum,
                        pin_name=pname,
                        electrical_type=etype,
                        roles=roles,
                        is_power=("power" in etype or "power_in" in roles or "power_out" in roles or "ground" in roles),
                        is_no_connect=(etype == "no_connect" or "no_connect" in roles),
                    )
                )

            pos = sym.get("position", {})
            components.append(
                ComponentIR(
                    ref=ref,
                    original_identifier=f"{lib_id}:{val}" if lib_id else val,
                    canonical_id=matched.component_id if matched else None,
                    mpn=matched.mpn if matched else None,
                    manufacturer=matched.manufacturer if matched else None,
                    value=val,
                    kicad_lib_id=lib_id,
                    footprint_id=fp or (matched.physical_info.get("footprint_id", "") if matched else ""),
                    package=matched.package_type if matched else None,
                    symbol_uuid=sym.get("uuid"),
                    position_mm=(float(pos.get("x", 0.0)), float(pos.get("y", 0.0))),
                    rotation_deg=float(pos.get("angle", 0.0)),
                    original_position=pos,
                    pins=pins,
                    properties=sym.get("properties", {}),
                )
            )

        nets: list[NetIR] = []
        connections: list[ConnectionIR] = []
        raw_nets = (extracted.netlist or {}).get("nets", [])
        if not raw_nets and extracted.pcb:
            # Build net list from PCB pads if .net was absent
            pad_nets: dict[str, list[dict[str, str]]] = {}
            for fp in extracted.pcb.get("footprints", []):
                ref = fp.get("ref", "")
                for pad in fp.get("pads", []):
                    nname = pad.get("net", "")
                    if nname:
                        pad_nets.setdefault(nname, []).append({"ref": ref, "pin": pad.get("number", "")})
            raw_nets = [{"code": i + 1, "name": k, "nodes": v} for i, (k, v) in enumerate(pad_nets.items())]

        conn_counter = 0
        for n_idx, rn in enumerate(raw_nets):
            nname = str(rn.get("name", f"NET_{n_idx+1}"))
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
            nodes = rn.get("nodes", [])
            if len(nodes) >= 2:
                anchor = nodes[0]
                for peer in nodes[1:]:
                    conn_counter += 1
                    connections.append(
                        ConnectionIR(
                            connection_id=f"conn_{conn_counter}",
                            net_id=nid,
                            net_name=nname,
                            from_ref=str(anchor["ref"]),
                            from_pin=str(anchor["pin"]),
                            to_ref=str(peer["ref"]),
                            to_pin=str(peer["pin"]),
                            electrical_relation="power" if is_pwr else "signal",
                        )
                    )

        board_ir: BoardIR | None = None
        if extracted.pcb:
            pcb = extracted.pcb
            board_ir = BoardIR(
                origin_mm=tuple(pcb.get("origin_mm", [0.0, 0.0])),
                width_mm=float(pcb.get("width_mm", 0.0)),
                height_mm=float(pcb.get("height_mm", 0.0)),
                outline_mm=[tuple(pt) for pt in pcb.get("outline_mm", [])],
                layers=[
                    LayerIR(layer_id=lyr["layer_id"], name=lyr["name"], layer_type=lyr["type"])
                    for lyr in pcb.get("layers", [])
                ],
                footprints=[
                    FootprintIR(
                        ref=fp["ref"],
                        footprint_id=fp["footprint_id"],
                        layer=fp["layer"],
                        position_mm=tuple(fp["position_mm"]),
                        rotation_deg=fp["rotation_deg"],
                        original_coords={"position_mm": fp["position_mm"], "rotation_deg": fp["rotation_deg"]},
                        pad_count=len(fp.get("pads", [])),
                        pad_numbers=[p["number"] for p in fp.get("pads", [])],
                    )
                    for fp in pcb.get("footprints", [])
                ],
                tracks=[
                    TrackIR(
                        track_id=t["track_id"],
                        net_name=t["net_name"],
                        layer=t["layer"],
                        start_mm=tuple(t["start_mm"]),
                        end_mm=tuple(t["end_mm"]),
                        width_mm=t["width_mm"],
                        original_coords=t,
                    )
                    for t in pcb.get("tracks", [])
                ],
                vias=[
                    ViaIR(
                        via_id=v["via_id"],
                        net_name=v["net_name"],
                        position_mm=tuple(v["position_mm"]),
                        size_mm=v["size_mm"],
                        drill_mm=v["drill_mm"],
                        layers=tuple(v["layers"][:2]),
                        original_coords=v,
                    )
                    for v in pcb.get("vias", [])
                ],
                design_rules=DesignRulesIR(
                    min_clearance_mm=float(pcb.get("clearance_mm", 0.2) or 0.2),
                    raw_rules=extracted.design_rules or {},
                ),
            )

        parser_valid = "PASS" if extracted.parser_status in {"PARSED", "PARTIAL"} and not extracted.errors else "FAIL"
        ir = ProjectIR(
            project_id=project_id,
            project_name=extracted.project_name,
            family_id=family_id or project_id,
            source_id=extracted.source_id,
            source_licence=source_licence,
            original_kicad_version=extracted.original_kicad_version,
            spec=CircuitSpec(
                supply_voltages=[n.net_name for n in nets if n.is_power_net],
            ),
            components=components,
            nets=nets,
            connections=connections,
            board=board_ir,
            validation=ValidationIR(
                file_valid="PASS" if extracted.parser_status != "EMPTY" else "FAIL",
                parser_valid=parser_valid,
            ),
            provenance={"project_dir": extracted.project_dir, "errors": extracted.errors},
        )
        if self.output_dir:
            out_path = self.output_dir / f"{project_id}.json"
            out_path.write_text(ir.model_dump_json(indent=2), encoding="utf-8")
        return ir

    def from_generic_dict(self, data: dict[str, Any]) -> ProjectIR:
        """Normalize a non-KiCad (e.g. JSON/SchGen/SKiDL) circuit dict into canonical ProjectIR."""
        project_id = data["project_id"]
        components = [
            ComponentIR(
                ref=c["ref"],
                original_identifier=c.get("original_identifier", c.get("value", c["ref"])),
                canonical_id=c.get("canonical_id"),
                mpn=c.get("mpn"),
                manufacturer=c.get("manufacturer"),
                value=c.get("value", ""),
                kicad_lib_id=c.get("kicad_lib_id", ""),
                footprint_id=c.get("footprint_id", ""),
                pins=[PinIR(**p) for p in c.get("pins", [])],
            )
            for c in data.get("components", [])
        ]
        nets = [
            NetIR(
                net_id=n.get("net_id", f"net_{i+1}"),
                net_name=n["net_name"],
                original_net_name=n.get("original_net_name", n["net_name"]),
                is_power_net=_is_power_net(n["net_name"]) or _is_ground_net(n["net_name"]),
                is_ground_net=_is_ground_net(n["net_name"]),
            )
            for i, n in enumerate(data.get("nets", []))
        ]
        connections = [ConnectionIR(**conn) for conn in data.get("connections", [])]
        return ProjectIR(
            project_id=project_id,
            project_name=data.get("project_name", project_id),
            family_id=data.get("family_id", project_id),
            source_id=data.get("source_id", "synthetic"),
            source_licence=data.get("source_licence", "MIT"),
            spec=CircuitSpec(**data.get("spec", {})),
            components=components,
            nets=nets,
            connections=connections,
            validation=ValidationIR(file_valid="PASS", parser_valid="PASS"),
        )
