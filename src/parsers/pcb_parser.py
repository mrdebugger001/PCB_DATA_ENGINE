"""KiCad .kicad_pcb board parser using kiutils, normalizing spatial units to mm."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kiutils.board import Board


def parse_kicad_pcb(pcb_path: Path) -> dict[str, Any]:
    """Extract board outline, layers, footprints, pads, tracks, vias, nets, and zones."""
    board = Board.from_file(str(pcb_path))

    layers = [
        {
            "layer_id": int(getattr(lyr, "ordinal", 0)),
            "name": str(getattr(lyr, "name", "")),
            "type": str(getattr(lyr, "type", "signal")),
        }
        for lyr in (getattr(board, "layers", []) or [])
    ]

    nets = [
        {"number": int(getattr(n, "number", 0)), "name": str(getattr(n, "name", ""))}
        for n in (getattr(board, "nets", []) or [])
    ]
    net_by_num = {n["number"]: n["name"] for n in nets}

    footprints: list[dict[str, Any]] = []
    for fp in getattr(board, "footprints", []) or []:
        pos = getattr(fp, "position", None)
        x = float(getattr(pos, "X", 0.0)) if pos else 0.0
        y = float(getattr(pos, "Y", 0.0)) if pos else 0.0
        angle = float(getattr(pos, "angle", 0.0) or 0.0) if pos else 0.0
        props = getattr(fp, "properties", {}) or {}
        ref = props.get("Reference", "") if isinstance(props, dict) else ""
        if not ref:
            for item in getattr(fp, "graphicItems", []) or []:
                if getattr(item, "type", "") == "reference":
                    ref = str(getattr(item, "text", ""))
                    break
        pads = [
            {
                "number": str(getattr(pad, "number", "")),
                "type": str(getattr(pad, "type", "")),
                "shape": str(getattr(pad, "shape", "")),
                "net": str(getattr(getattr(pad, "net", None), "name", "") or ""),
            }
            for pad in (getattr(fp, "pads", []) or [])
        ]
        footprints.append({
            "ref": ref,
            "footprint_id": str(getattr(fp, "entryName", "") or ""),
            "layer": str(getattr(fp, "layer", "F.Cu") or "F.Cu"),
            "position_mm": [x, y],
            "rotation_deg": angle,
            "pads": pads,
        })

    tracks: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    for idx, item in enumerate(getattr(board, "traceItems", []) or []):
        tname = type(item).__name__
        net_num = int(getattr(item, "net", 0) or 0)
        net_name = net_by_num.get(net_num, f"NET_{net_num}")
        if tname == "Segment":
            st = getattr(item, "start", None)
            en = getattr(item, "end", None)
            tracks.append({
                "track_id": f"trk_{idx}",
                "net_name": net_name,
                "layer": str(getattr(item, "layer", "F.Cu")),
                "start_mm": [float(st.X), float(st.Y)] if st else [0.0, 0.0],
                "end_mm": [float(en.X), float(en.Y)] if en else [0.0, 0.0],
                "width_mm": float(getattr(item, "width", 0.25) or 0.25),
            })
        elif tname == "Via":
            pos = getattr(item, "position", None)
            vias.append({
                "via_id": f"via_{idx}",
                "net_name": net_name,
                "position_mm": [float(pos.X), float(pos.Y)] if pos else [0.0, 0.0],
                "size_mm": float(getattr(item, "size", 0.6) or 0.6),
                "drill_mm": float(getattr(item, "drill", 0.3) or 0.3),
                "layers": list(getattr(item, "layers", ["F.Cu", "B.Cu"]) or ["F.Cu", "B.Cu"]),
            })

    # Compute board outline bounding box from Edge.Cuts graphic items
    edge_xs: list[float] = []
    edge_ys: list[float] = []
    outline_pts: list[list[float]] = []
    for g in getattr(board, "graphicItems", []) or []:
        if getattr(g, "layer", "") == "Edge.Cuts":
            for attr in ("start", "end"):
                pt = getattr(g, attr, None)
                if pt is not None:
                    edge_xs.append(float(pt.X))
                    edge_ys.append(float(pt.Y))
                    outline_pts.append([float(pt.X), float(pt.Y)])

    min_x = min(edge_xs) if edge_xs else 0.0
    min_y = min(edge_ys) if edge_ys else 0.0
    width_mm = (max(edge_xs) - min_x) if edge_xs else 0.0
    height_mm = (max(edge_ys) - min_y) if edge_ys else 0.0

    zones_count = len(getattr(board, "zones", []) or [])
    setup = getattr(board, "setup", None)

    return {
        "file": str(pcb_path),
        "kicad_version": str(getattr(board, "version", "") or ""),
        "origin_mm": [min_x, min_y],
        "width_mm": round(width_mm, 4),
        "height_mm": round(height_mm, 4),
        "outline_mm": outline_pts,
        "layers": layers,
        "copper_layer_count": sum(1 for lyr in layers if ".Cu" in lyr["name"]),
        "nets": nets,
        "footprints": footprints,
        "tracks": tracks,
        "vias": vias,
        "zones_count": zones_count,
        "clearance_mm": float(getattr(setup, "padToMaskClearance", 0.0) or 0.0) if setup else 0.0,
    }
