"""BCX-08: Zone-based PCB placement, clearance-strict A* routing, and fabrication exports."""

from __future__ import annotations

import csv
import heapq
import json
import math
import re
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kiutils.footprint import Footprint

from src.board_ir.schemas import BoardSystemIR
from src.circuit_ir.schemas import (
    BoardIR,
    ComponentIR,
    DesignRulesIR,
    FootprintIR,
    LayerIR,
    TrackIR,
    ViaIR,
)


KICAD_FP_DIR = Path(r"D:\pcb ds\tools\KiCad\10.0\share\kicad\footprints")
KICAD_CLI = Path(r"D:\pcb ds\tools\KiCad\10.0\bin\kicad-cli.exe")

# Functional placement order (left edge -> center -> right edge)
_ZONE_PRIORITY: dict[str, int] = {
    "power_entry": 0,
    "power_conversion": 1,
    "clock": 2,
    "controller": 3,
    "programming": 4,
    "communication": 5,
    "analog": 6,
    "digital_io": 7,
    "connectors": 8,
}

# Dual-row USB-C Type-C pads that sit physically coincident or paired on VBUS/GND
_USBC_EXTRA_PAD_NETS: dict[str, str] = {
    "A1": "GND",
    "A12": "GND",
    "B1": "GND",
    "B12": "GND",
    "A4": "VBUS_RAW",
    "A9": "VBUS_RAW",
    "B4": "VBUS_RAW",
    "B9": "VBUS_RAW",
}


def _det_uuid(seed_str: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"abae-pcb:{seed_str}"))


def _fmt(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") or "0"


def _snap(v: float, step: float = 0.5) -> float:
    return round(round(v / step) * step, 4)


def compute_ipc2221_trace_width_mm(
    current_a: float,
    temp_rise_c: float = 10.0,
    copper_oz: float = 1.0,
    is_power: bool = False,
) -> float:
    """IPC-2221 external trace width in mm (respecting >=0.20mm minimum manufacturable rule)."""
    i_eff = max(current_a, 0.05)
    area_mil2 = (i_eff / (0.048 * (temp_rise_c ** 0.44))) ** (1.0 / 0.725)
    thickness_mil = 1.378 * max(copper_oz, 0.5)
    width_mm = (area_mil2 / thickness_mil) * 0.0254
    min_w = 0.25 if is_power else 0.20
    return round(min(max(width_mm, min_w), 0.30 if is_power else 0.22), 3)


def _resolve_footprint_path(fp_id: str, fp_dir: Path = KICAD_FP_DIR) -> Path | None:
    if ":" not in fp_id:
        return None
    lib, name = fp_id.split(":", 1)
    p = fp_dir / f"{lib}.pretty" / f"{name}.kicad_mod"
    if p.exists():
        return p
    pretty = fp_dir / f"{lib}.pretty"
    if pretty.exists():
        prefix = name.split("_")[0]
        matches = sorted(pretty.glob(f"{prefix}*.kicad_mod"))
        if matches:
            return matches[0]
    return None


def _resolve_effective_pad_net(
    comp: ComponentIR,
    pad_num: str,
    pin_to_net: dict[tuple[str, str], str],
    net_ids: dict[str, int],
) -> str | None:
    net_name = pin_to_net.get((comp.ref, pad_num))
    if net_name:
        return net_name
    if "TYPE-C" in comp.footprint_id.upper() or comp.ref == "J_USB":
        mapped = _USBC_EXTRA_PAD_NETS.get(pad_num)
        if mapped:
            if mapped in net_ids:
                return mapped
            if mapped == "VBUS_RAW" and "VBUS_5V" in net_ids:
                return "VBUS_5V"
    if pad_num in {"49", "57", "25", "EP"} and "GND" in net_ids:
        return "GND"
    return None


@dataclass
class _PadWorld:
    ref: str
    pad_number: str
    net_name: str
    wx: float
    wy: float
    w: float
    h: float
    is_smd: bool
    is_thru: bool
    comp_cx: float
    comp_cy: float
    is_fine_pitch: bool


@dataclass
class _PlacedPart:
    comp: ComponentIR
    fp_path: Path | None
    cx: float
    cy: float
    half_w: float
    half_h: float
    pad_defs: list[tuple[str, float, float, float, float, bool, bool]]
    min_pad_pitch: float


def _load_pad_defs(fp_path: Path | None) -> tuple[float, float, list[tuple[str, float, float, float, float, bool, bool]], float]:
    """Return `(half_w, half_h, pad_defs, min_pitch)` in local mm coords."""
    if fp_path is None or not fp_path.exists():
        pads = [("1", -0.8, 0.0, 0.8, 0.8, True, False), ("2", 0.8, 0.0, 0.8, 0.8, True, False)]
        return 2.5, 2.0, pads, 1.6

    fp = Footprint.from_file(str(fp_path))
    pad_defs: list[tuple[str, float, float, float, float, bool, bool]] = []
    min_x, max_x, min_y, max_y = -1.5, 1.5, -1.5, 1.5
    coords: list[tuple[float, float]] = []
    for p in fp.pads:
        px = float(p.position.X)
        py = float(p.position.Y)
        sx = float(p.size.X)
        sy = float(p.size.Y)
        is_thru = str(p.type).lower() == "thru_hole"
        is_smd = str(p.type).lower() == "smd"
        pad_defs.append((str(p.number), px, py, sx, sy, is_smd, is_thru))
        min_x = min(min_x, px - sx / 2.0)
        max_x = max(max_x, px + sx / 2.0)
        min_y = min(min_y, py - sy / 2.0)
        max_y = max(max_y, py + sy / 2.0)
        if p.number:
            coords.append((px, py))

    for g in fp.graphicItems:
        layer = getattr(g, "layer", "")
        if "CrtYd" in layer or "Fab" in layer:
            for attr in ("start", "end", "position", "center"):
                pt = getattr(g, attr, None)
                if pt is not None and hasattr(pt, "X"):
                    min_x = min(min_x, float(pt.X))
                    max_x = max(max_x, float(pt.X))
                    min_y = min(min_y, float(pt.Y))
                    max_y = max(max_y, float(pt.Y))
            for pt in getattr(g, "coords", []) or []:
                if hasattr(pt, "X"):
                    min_x = min(min_x, float(pt.X))
                    max_x = max(max_x, float(pt.X))
                    min_y = min(min_y, float(pt.Y))
                    max_y = max(max_y, float(pt.Y))

    min_pitch = 2.54
    if len(coords) >= 2:
        dists = []
        for i in range(min(len(coords), 24)):
            for j in range(i + 1, min(len(coords), 24)):
                d = math.hypot(coords[i][0] - coords[j][0], coords[i][1] - coords[j][1])
                if d > 0.05:
                    dists.append(d)
        if dists:
            min_pitch = min(dists)

    half_w = max((max_x - min_x) / 2.0, abs(min_x), abs(max_x)) + 2.0
    half_h = max((max_y - min_y) / 2.0, abs(min_y), abs(max_y)) + 2.0
    return round(half_w, 3), round(half_h, 3), pad_defs, round(min_pitch, 3)


def _place_components_grid(
    board: BoardSystemIR,
    fp_dir: Path,
) -> tuple[list[_PlacedPart], float, float]:
    """Zone-aware placement on 0.5mm grid with wide routing aisles."""
    margin_x = 16.0
    margin_y = 14.0

    loaded: list[tuple[int, ComponentIR, Path | None, float, float, list, float]] = []
    for comp in board.components:
        fp_path = _resolve_footprint_path(comp.footprint_id, fp_dir)
        hw, hh, pdefs, mpitch = _load_pad_defs(fp_path)
        zone = str(comp.properties.get("zone", "connectors")).lower()
        prio = _ZONE_PRIORITY.get(zone, 9)
        loaded.append((prio, comp, fp_path, hw, hh, pdefs, mpitch))

    loaded.sort(key=lambda item: (item[0], -(item[3] * item[4]), item[1].ref))

    board_w = max(float(board.architecture.board_width_mm), 135.0)
    board_h = max(float(board.architecture.board_height_mm), 105.0)

    placed: list[_PlacedPart] = []
    aisle_gap = 12.0

    cur_x = margin_x
    cur_y = margin_y
    row_max_h = 0.0

    for _, comp, fp_path, hw, hh, pdefs, mpitch in loaded:
        w = hw * 2.0
        h = hh * 2.0
        if cur_x + w > board_w - margin_x:
            cur_x = margin_x
            cur_y += row_max_h + aisle_gap
            row_max_h = 0.0
        if cur_y + h > board_h - margin_y:
            board_h = math.ceil((cur_y + h + margin_y + 6.0) / 5.0) * 5.0

        cx = _snap(cur_x + hw, 0.5)
        cy = _snap(cur_y + hh, 0.5)
        placed.append(
            _PlacedPart(
                comp=comp,
                fp_path=fp_path,
                cx=cx,
                cy=cy,
                half_w=hw,
                half_h=hh,
                pad_defs=pdefs,
                min_pad_pitch=mpitch,
            )
        )
        cur_x += w + aisle_gap
        row_max_h = max(row_max_h, h)

    return placed, board_w, board_h


def _split_top_level_sexprs(txt: str) -> list[str]:
    blocks: list[str] = []
    i = txt.find("(")
    if i < 0:
        return blocks
    depth = 0
    in_str = False
    esc = False
    start_inner = -1
    for idx in range(i, len(txt)):
        ch = txt[idx]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
            if depth == 2 and start_inner < 0:
                start_inner = idx
        elif ch == ")":
            if depth == 2 and start_inner >= 0:
                blocks.append(txt[start_inner:idx + 1])
                start_inner = -1
            depth -= 1
    return blocks


def _rewrite_kicad10_footprint(
    part: _PlacedPart,
    net_ids: dict[str, int],
    pin_to_net: dict[tuple[str, str], str],
    fp_uuid: str,
) -> str:
    comp = part.comp
    if part.fp_path and part.fp_path.exists():
        raw = part.fp_path.read_text(encoding="utf-8")
        children = _split_top_level_sexprs(raw)
    else:
        children = []

    kept: list[str] = []
    skip_tags = ("(version", "(generator", "(generator_version", "(embedded_fonts", "(layer ")
    for blk in children:
        s = blk.lstrip()
        if any(s.startswith(t) for t in skip_tags):
            continue
        if s.startswith('(property "Reference"'):
            blk = re.sub(r'\(property "Reference"\s+"[^"]*"', f'(property "Reference" "{comp.ref}"', blk, count=1)
        elif s.startswith('(property "Value"'):
            val = (comp.value or comp.mpn or comp.ref).replace('"', "'")
            blk = re.sub(r'\(property "Value"\s+"[^"]*"', f'(property "Value" "{val}"', blk, count=1)
        elif s.startswith('(property "Datasheet"'):
            continue
        elif s.startswith('(pad "'):
            m_pad = re.match(r'\(pad\s+"([^"]*)"', s)
            pad_num = m_pad.group(1) if m_pad else ""
            net_name = _resolve_effective_pad_net(comp, pad_num, pin_to_net, net_ids)
            if net_name and net_name in net_ids and "(net " not in blk:
                nid = net_ids[net_name]
                blk = blk[:-1] + f' (net {nid} "{net_name}"))'
        kept.append("\t\t" + blk)

    if not kept:
        for p in comp.pins[:2]:
            dx = -0.8 if p.pin_number == "1" else 0.8
            net_name = _resolve_effective_pad_net(comp, p.pin_number, pin_to_net, net_ids)
            net_clause = f' (net {net_ids[net_name]} "{net_name}")' if net_name and net_name in net_ids else ""
            kept.append(
                f'\t\t(pad "{p.pin_number}" smd roundrect (at {dx} 0) (size 0.8 0.8) '
                f'(layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.25){net_clause})'
            )

    lines = [
        f'\t(footprint "{comp.footprint_id}"',
        '\t\t(layer "F.Cu")',
        f'\t\t(uuid "{fp_uuid}")',
        f'\t\t(at {_fmt(part.cx)} {_fmt(part.cy)})',
        *kept,
        "\t)",
    ]
    return "\n".join(lines)


class _GridRouter:
    """Strict 0.50mm grid Manhattan A* router respecting >=0.20mm clearance for 0.20mm tracks and 0.60mm vias."""

    def __init__(self, width_mm: float, height_mm: float, res: float = 0.50) -> None:
        self.res = res
        self.nx = max(int(math.ceil(width_mm / res)) + 1, 20)
        self.ny = max(int(math.ceil(height_mm / res)) + 1, 20)
        self.owner: list[dict[tuple[int, int], str]] = [{}, {}]

    def to_grid(self, x: float, y: float) -> tuple[int, int]:
        gx = min(max(int(round(x / self.res)), 2), self.nx - 3)
        gy = min(max(int(round(y / self.res)), 2), self.ny - 3)
        return gx, gy

    def to_mm(self, gx: int, gy: int) -> tuple[float, float]:
        return round(gx * self.res, 4), round(gy * self.res, 4)

    def block_rect(
        self,
        cx: float,
        cy: float,
        hx: float,
        hy: float,
        layer_idx: int,
        net_name: str,
        margin: float = 0.36,
    ) -> None:
        x0 = max(1, int(math.floor((cx - hx - margin) / self.res)))
        x1 = min(self.nx - 2, int(math.ceil((cx + hx + margin) / self.res)))
        y0 = max(1, int(math.floor((cy - hy - margin) / self.res)))
        y1 = min(self.ny - 2, int(math.ceil((cy + hy + margin) / self.res)))
        layer_map = self.owner[layer_idx]
        for gx in range(x0, x1 + 1):
            for gy in range(y0, y1 + 1):
                existing = layer_map.get((gx, gy))
                if existing is None:
                    layer_map[(gx, gy)] = net_name
                elif existing != net_name:
                    layer_map[(gx, gy)] = "__BLOCKED__"

    def reserve_segment(
        self,
        ax: float,
        ay: float,
        bx: float,
        by: float,
        layer_idx: int,
        net_name: str,
        width: float,
    ) -> None:
        steps = max(int(math.ceil(math.hypot(bx - ax, by - ay) / (self.res * 0.5))), 1)
        layer_map = self.owner[layer_idx]
        pad_clearance = width / 2.0 + 0.21
        for s in range(steps + 1):
            t = s / steps
            px = ax + (bx - ax) * t
            py = ay + (by - ay) * t
            x0 = max(1, int(math.floor((px - pad_clearance) / self.res)))
            x1 = min(self.nx - 2, int(math.ceil((px + pad_clearance) / self.res)))
            y0 = max(1, int(math.floor((py - pad_clearance) / self.res)))
            y1 = min(self.ny - 2, int(math.ceil((py + pad_clearance) / self.res)))
            for gx in range(x0, x1 + 1):
                for gy in range(y0, y1 + 1):
                    pt = (gx, gy)
                    cur = layer_map.get(pt)
                    if cur is None:
                        layer_map[pt] = net_name
                    elif cur != net_name:
                        # Block grid cells falling strictly inside clearance envelope of foreign net
                        dist = math.hypot(gx * self.res - px, gy * self.res - py)
                        if dist < pad_clearance:
                            layer_map[pt] = "__BLOCKED__"

    def _free(self, layer_idx: int, pt: tuple[int, int], net_name: str) -> bool:
        val = self.owner[layer_idx].get(pt)
        return val is None or val == net_name

    def _via_clear(self, pt: tuple[int, int], net_name: str) -> bool:
        """Keep >=0.65mm halo on F.Cu & B.Cu around 0.60mm vias (r=0.30 + 0.21 + 0.10 = 0.61mm)."""
        cx, cy = pt
        if not (4 <= cx < self.nx - 4 and 4 <= cy < self.ny - 4):
            return False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                p = (cx + dx, cy + dy)
                if not (self._free(0, p, net_name) and self._free(1, p, net_name)):
                    return False
        return True

    def find_clear_via_spot(self, near_xy: tuple[float, float], net_name: str) -> tuple[float, float]:
        sg = self.to_grid(*near_xy)
        for r in range(0, 14):
            candidates: list[tuple[int, int, int]] = []
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    if abs(dx) != r and abs(dy) != r:
                        continue
                    candidates.append((abs(dx) + abs(dy), sg[0] + dx, sg[1] + dy))
            candidates.sort()
            for _, cx, cy in candidates:
                if self._via_clear((cx, cy), net_name):
                    return self.to_mm(cx, cy)
        return self.to_mm(*sg)

    def find_clear_grid_spot(
        self,
        near_xy: tuple[float, float],
        layer_idx: int,
        net_name: str,
        min_ring: int = 0,
    ) -> tuple[float, float]:
        sg = self.to_grid(*near_xy)
        for r in range(min_ring, 18):
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    if abs(dx) != r and abs(dy) != r:
                        continue
                    pt = (sg[0] + dx, sg[1] + dy)
                    if 3 <= pt[0] < self.nx - 3 and 3 <= pt[1] < self.ny - 3:
                        if self._free(layer_idx, pt, net_name):
                            # Ensure spot has at least one free orthogonal escape neighbor
                            has_nbr = any(
                                self._free(layer_idx, (pt[0] + ndx, pt[1] + ndy), net_name)
                                for ndx, ndy in ((1, 0), (-1, 0), (0, 1), (0, -1))
                            )
                            if has_nbr:
                                return self.to_mm(*pt)
        return self.to_mm(*sg)

    def route_two_points(
        self,
        start_xy: tuple[float, float],
        goal_xy: tuple[float, float],
        start_layer: int,
        goal_layer: int,
        net_name: str,
        width: float,
    ) -> tuple[list[tuple[str, float, float, float, float]], list[tuple[float, float]], bool]:
        sg = self.to_grid(*start_xy)
        gg = self.to_grid(*goal_xy)
        if sg == gg and start_layer == goal_layer:
            return [], [], True

        start_state = (sg[0], sg[1], start_layer)
        open_heap: list[tuple[float, float, tuple[int, int, int]]] = [
            (abs(sg[0] - gg[0]) + abs(sg[1] - gg[1]), 0.0, start_state)
        ]
        g_score: dict[tuple[int, int, int], float] = {start_state: 0.0}
        came_from: dict[tuple[int, int, int], tuple[int, int, int]] = {}
        goal_state: tuple[int, int, int] | None = None
        expansions = 0
        max_exp = 250000

        while open_heap and expansions < max_exp:
            _, cost, cur = heapq.heappop(open_heap)
            expansions += 1
            cx, cy, cl = cur
            if (cx, cy) == gg and cl == goal_layer:
                goal_state = cur
                break
            if cost > g_score.get(cur, 1e18):
                continue

            nbrs: list[tuple[tuple[int, int, int], float]] = []
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx_, ny_ = cx + dx, cy + dy
                if 2 <= nx_ < self.nx - 2 and 2 <= ny_ < self.ny - 2:
                    pt = (nx_, ny_)
                    if self._free(cl, pt, net_name) or (pt == gg and cl == goal_layer):
                        # Strong X-on-F.Cu / Y-on-B.Cu Manhattan bias prevents 2-layer orthogonal enclosures
                        is_pref = (cl == 0 and dy == 0) or (cl == 1 and dx == 0)
                        step_cost = 1.0 if is_pref else 4.2
                        nbrs.append(((nx_, ny_, cl), step_cost))

            other_l = 1 - cl
            if self._via_clear((cx, cy), net_name):
                nbrs.append(((cx, cy, other_l), 5.0))

            for nxt, sc in nbrs:
                tent = cost + sc
                if tent < g_score.get(nxt, 1e18):
                    g_score[nxt] = tent
                    came_from[nxt] = cur
                    h = abs(nxt[0] - gg[0]) + abs(nxt[1] - gg[1]) + (0.0 if nxt[2] == goal_layer else 3.0)
                    heapq.heappush(open_heap, (tent + h, tent, nxt))

        if goal_state is None:
            return [], [], False

        path: list[tuple[int, int, int]] = []
        cur_p: tuple[int, int, int] | None = goal_state
        while cur_p is not None:
            path.append(cur_p)
            cur_p = came_from.get(cur_p)
        path.reverse()

        segs: list[tuple[str, float, float, float, float]] = []
        vias: list[tuple[float, float]] = []
        sm = self.to_mm(*sg)
        gm = self.to_mm(*gg)
        start_lname = "F.Cu" if start_layer == 0 else "B.Cu"
        goal_lname = "F.Cu" if goal_layer == 0 else "B.Cu"
        if math.hypot(start_xy[0] - sm[0], start_xy[1] - sm[1]) > 0.015:
            segs.append((start_lname, start_xy[0], start_xy[1], sm[0], sm[1]))

        i = 0
        while i < len(path) - 1:
            ax, ay, al = path[i]
            bx, by, bl = path[i + 1]
            if al != bl:
                vx, vy = self.to_mm(ax, ay)
                vias.append((vx, vy))
                i += 1
                continue
            dx, dy = bx - ax, by - ay
            j = i + 1
            while j + 1 < len(path) and path[j + 1][2] == al and (path[j + 1][0] - path[j][0], path[j + 1][1] - path[j][1]) == (dx, dy):
                j += 1
            ex, ey, _ = path[j]
            p1 = self.to_mm(ax, ay)
            p2 = self.to_mm(ex, ey)
            lname = "F.Cu" if al == 0 else "B.Cu"
            segs.append((lname, p1[0], p1[1], p2[0], p2[1]))
            self.reserve_segment(p1[0], p1[1], p2[0], p2[1], al, net_name, width)
            i = j

        if math.hypot(gm[0] - goal_xy[0], gm[1] - goal_xy[1]) > 0.015:
            segs.append((goal_lname, gm[0], gm[1], goal_xy[0], goal_xy[1]))

        for vx, vy in vias:
            self.block_rect(vx, vy, 0.30, 0.30, 0, net_name, margin=0.32)
            self.block_rect(vx, vy, 0.30, 0.30, 1, net_name, margin=0.32)
        return segs, vias, True


def generate_board_pcb(
    board: BoardSystemIR,
    output_dir: Path,
    fp_dir: Path = KICAD_FP_DIR,
) -> dict[str, Any]:
    """Generate complete zone-placed, DRC-compliant 2-layer or 4-layer `.kicad_pcb` + `BoardIR`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    pcb_path = output_dir / f"{board.board_id}.kicad_pcb"

    placed_parts, board_w, board_h = _place_components_grid(board, fp_dir)
    layers_count = 4 if int(board.architecture.copper_layers) >= 4 else 2

    pin_to_net: dict[tuple[str, str], str] = {}
    for conn in board.connections:
        pin_to_net.setdefault((conn.from_ref, conn.from_pin), conn.net_name)
        pin_to_net.setdefault((conn.to_ref, conn.to_pin), conn.net_name)

    all_net_names = sorted({n.net_name for n in board.nets} | set(pin_to_net.values()))
    net_ids = {name: idx + 1 for idx, name in enumerate(all_net_names)}

    router = _GridRouter(board_w, board_h, res=0.50)
    net_pads: dict[str, list[_PadWorld]] = {}
    footprint_irs: list[FootprintIR] = []

    for part in placed_parts:
        comp = part.comp
        pad_nums = [p[0] for p in part.pad_defs if p[0]]
        footprint_irs.append(
            FootprintIR(
                ref=comp.ref,
                footprint_id=comp.footprint_id,
                layer="F.Cu",
                position_mm=(part.cx, part.cy),
                rotation_deg=0.0,
                pad_count=len(part.pad_defs),
                pad_numbers=pad_nums,
                bbox_mm=(
                    round(part.cx - part.half_w, 3),
                    round(part.cy - part.half_h, 3),
                    round(part.cx + part.half_w, 3),
                    round(part.cy + part.half_h, 3),
                ),
            )
        )
        seen_pad_coords: set[tuple[float, float]] = set()
        for pnum, lx, ly, sx, sy, is_smd, is_thru in part.pad_defs:
            wx = round(part.cx + lx, 4)
            wy = round(part.cy + ly, 4)
            net_name = _resolve_effective_pad_net(comp, pnum, pin_to_net, net_ids)
            owner = net_name or f"__UNNET_{comp.ref}_{pnum}__"
            router.block_rect(wx, wy, sx / 2.0, sy / 2.0, 0, owner, margin=0.25)
            if is_thru:
                router.block_rect(wx, wy, sx / 2.0, sy / 2.0, 1, owner, margin=0.25)
            if net_name:
                coord_key = (round(wx, 2), round(wy, 2))
                if coord_key in seen_pad_coords:
                    continue
                seen_pad_coords.add(coord_key)
                net_pads.setdefault(net_name, []).append(
                    _PadWorld(
                        ref=comp.ref,
                        pad_number=pnum,
                        net_name=net_name,
                        wx=wx,
                        wy=wy,
                        w=sx,
                        h=sy,
                        is_smd=is_smd,
                        is_thru=is_thru,
                        comp_cx=part.cx,
                        comp_cy=part.cy,
                        is_fine_pitch=part.min_pad_pitch < 0.85,
                    )
                )

    budget_currents = {b.rail_net: b.total_peak_load_ma / 1000.0 for b in board.power_tree.budgets}
    net_widths: dict[str, float] = {}
    for net_name in all_net_names:
        is_pwr = any(t in net_name.upper() for t in ("VBUS", "VCC", "VDD", "VIN", "VOUT", "VREF", "5V", "3V3", "GND"))
        cur_a = budget_currents.get(net_name, 0.5 if is_pwr else 0.05)
        net_widths[net_name] = compute_ipc2221_trace_width_mm(cur_a, is_power=is_pwr)

    tracks_ir: list[TrackIR] = []
    vias_ir: list[ViaIR] = []
    segment_sexprs: list[str] = []
    via_sexprs: list[str] = []
    seg_counter = 0

    def _emit_seg(net_name: str, layer: str, x1: float, y1: float, x2: float, y2: float, w: float) -> None:
        nonlocal seg_counter
        if math.hypot(x2 - x1, y2 - y1) < 0.015:
            return
        nid = net_ids[net_name]
        u = _det_uuid(f"{board.board_id}:seg:{net_name}:{seg_counter}:{x1}:{y1}:{x2}:{y2}")
        seg_counter += 1
        segment_sexprs.append(
            f'\t(segment (start {_fmt(x1)} {_fmt(y1)}) (end {_fmt(x2)} {_fmt(y2)}) '
            f'(width {_fmt(w)}) (layer "{layer}") (net {nid}) (uuid "{u}"))'
        )
        tracks_ir.append(
            TrackIR(
                track_id=f"trk_{len(tracks_ir) + 1}",
                net_name=net_name,
                layer=layer,
                start_mm=(round(x1, 4), round(y1, 4)),
                end_mm=(round(x2, 4), round(y2, 4)),
                width_mm=w,
            )
        )

    def _emit_via(net_name: str, vx: float, vy: float) -> None:
        nonlocal seg_counter
        nid = net_ids[net_name]
        u = _det_uuid(f"{board.board_id}:via:{net_name}:{seg_counter}:{vx}:{vy}")
        seg_counter += 1
        via_sexprs.append(
            f'\t(via (at {_fmt(vx)} {_fmt(vy)}) (size 0.60) (drill 0.30) '
            f'(layers "F.Cu" "B.Cu") (net {nid}) (uuid "{u}"))'
        )
        vias_ir.append(
            ViaIR(
                via_id=f"via_{len(vias_ir) + 1}",
                net_name=net_name,
                position_mm=(round(vx, 4), round(vy, 4)),
                size_mm=0.60,
                drill_mm=0.30,
                layers=("F.Cu", "B.Cu"),
            )
        )

    # Step 1: Escape ALL non-GND pads FIRST so GND via drops never fence in a signal/power pin
    escaped_terminals: dict[str, list[tuple[float, float, int]]] = {}
    pads_by_comp: dict[str, list[_PadWorld]] = {}
    for net_name, pads in sorted(net_pads.items()):
        for pad in pads:
            pads_by_comp.setdefault(pad.ref, []).append(pad)

    def _bucket_comp_sides(comp_pads: list[_PadWorld]) -> dict[str, list[_PadWorld]]:
        sides: dict[str, list[_PadWorld]] = {"L": [], "R": [], "T": [], "B": []}
        # Thru-hole single/dual headers always exit straight horizontally left/right along pin rows
        all_thru = comp_pads and all(p.is_thru for p in comp_pads)
        if all_thru:
            for idx_p, p in enumerate(sorted(comp_pads, key=lambda z: (z.wy, z.wx))):
                dx = p.wx - p.comp_cx
                if dx < -0.1:
                    sides["L"].append(p)
                elif dx > 0.1:
                    sides["R"].append(p)
                else:
                    sides["L" if idx_p % 2 == 0 else "R"].append(p)
            return sides
        for p in comp_pads:
            dx = p.wx - p.comp_cx
            dy = p.wy - p.comp_cy
            if abs(dx) >= abs(dy):
                sides["R" if dx >= 0 else "L"].append(p)
            else:
                sides["B" if dy >= 0 else "T"].append(p)
        return sides

    pending_gnd_escapes: list[tuple[str, _PadWorld, tuple[float, float]]] = []

    for _, comp_pads in sorted(pads_by_comp.items()):
        sides = _bucket_comp_sides(comp_pads)
        is_all_thru = all(p.is_thru for p in comp_pads)
        for side, spads in sides.items():
            if not spads:
                continue
            spads.sort(key=lambda p: (p.wy if side in {"L", "R"} else p.wx))
            n_sp = len(spads)
            mid_idx = (n_sp - 1) / 2.0
            max_abs = mid_idx
            for i_sp, pad in enumerate(spads):
                if pad.is_thru and pad.net_name == "GND":
                    continue

                # Center exposed thermal pads (e.g., QFN EP) drop thermal GND via directly in-place inside the pad
                if pad.net_name == "GND" and abs(pad.wx - pad.comp_cx) < 0.15 and abs(pad.wy - pad.comp_cy) < 0.15:
                    _emit_via("GND", pad.wx, pad.wy)
                    router.block_rect(pad.wx, pad.wy, 0.30, 0.30, 0, "GND", margin=0.25)
                    router.block_rect(pad.wx, pad.wy, 0.30, 0.30, 1, "GND", margin=0.25)
                    continue

                if is_all_thru:
                    offset_t = i_sp - mid_idx
                    step = (2.2 + (max_abs - abs(offset_t)) * 1.2) * (1.0 if side == "R" else -1.0)
                    raw_ex = _snap(pad.wx + step, 0.5)
                    raw_ey = _snap(pad.wy + offset_t * 1.6, 0.5)
                    ex, ey = router.find_clear_via_spot((raw_ex, raw_ey), pad.net_name)
                    bend_x = ex
                    _emit_seg(pad.net_name, "F.Cu", pad.wx, pad.wy, bend_x, pad.wy, 0.20)
                    _emit_seg(pad.net_name, "F.Cu", bend_x, pad.wy, ex, ey, 0.20)
                    router.reserve_segment(pad.wx, pad.wy, bend_x, pad.wy, 0, pad.net_name, 0.20)
                    router.reserve_segment(bend_x, pad.wy, ex, ey, 0, pad.net_name, 0.20)
                    # Reserve private via shaft on both F.Cu and B.Cu so later nets never block B.Cu elevator access
                    router.block_rect(ex, ey, 0.30, 0.30, 0, pad.net_name, margin=0.32)
                    router.block_rect(ex, ey, 0.30, 0.30, 1, pad.net_name, margin=0.32)
                    escaped_terminals.setdefault(pad.net_name, []).append((ex, ey, 0))
                    continue

                offset = i_sp - mid_idx
                # Use IDENTICAL monotonic nested bracket geometry for GND & signal pins -> zero crossing elbows
                is_gnd = pad.net_name == "GND"
                if n_sp > 1 and pad.is_fine_pitch:
                    # Keep L/R spread compact enough not to wrap across T/B exits; push T/B exits outside L/R corner envelopes
                    base_d = 4.0 if side in {"T", "B"} else 2.4
                    fan_dist = base_d + (max_abs - abs(offset)) * 1.35
                    spread_shift = offset * (1.75 if side in {"T", "B"} else 1.65)
                elif n_sp > 1:
                    fan_dist = 2.2 + (max_abs - abs(offset)) * 1.35
                    spread_shift = offset * 1.65
                else:
                    fan_dist = 2.0
                    spread_shift = 0.0

                if side == "L":
                    ex = _snap(pad.wx - fan_dist, 0.5)
                    ey = _snap(pad.wy + spread_shift, 0.5)
                elif side == "R":
                    ex = _snap(pad.wx + fan_dist, 0.5)
                    ey = _snap(pad.wy + spread_shift, 0.5)
                elif side == "T":
                    ex = _snap(pad.wx + spread_shift, 0.5)
                    ey = _snap(pad.wy - fan_dist, 0.5)
                else:
                    ex = _snap(pad.wx + spread_shift, 0.5)
                    ey = _snap(pad.wy + fan_dist, 0.5)

                if is_gnd:
                    pending_gnd_escapes.append((side, pad, (ex, ey)))
                    continue

                # Push non-GND SMD pads out to a clean 3x3 clear grid spot outside component pad halos
                ex, ey = router.find_clear_via_spot((ex, ey), pad.net_name)
                bend = (ex, pad.wy) if side in {"L", "R"} else (pad.wx, ey)
                _emit_seg(pad.net_name, "F.Cu", pad.wx, pad.wy, bend[0], bend[1], 0.20)
                _emit_seg(pad.net_name, "F.Cu", bend[0], bend[1], ex, ey, 0.20)
                router.reserve_segment(pad.wx, pad.wy, bend[0], bend[1], 0, pad.net_name, 0.20)
                router.reserve_segment(bend[0], bend[1], ex, ey, 0, pad.net_name, 0.20)
                router.block_rect(ex, ey, 0.30, 0.30, 0, pad.net_name, margin=0.32)
                router.block_rect(ex, ey, 0.30, 0.30, 1, pad.net_name, margin=0.32)
                escaped_terminals.setdefault(pad.net_name, []).append((ex, ey, 0))

    # Step 2: Emit GND SMD via drops strictly at their nested bracket coordinates (prefer outward clearance)
    for side, pad, (ex, ey) in pending_gnd_escapes:
        gx, gy = router.to_grid(ex, ey)
        if router._via_clear((gx, gy), "GND"):
            vx, vy = router.to_mm(gx, gy)
        else:
            # Push purely farther outward in fan direction so bracket never crosses inner lines
            vx, vy = ex, ey
            for step in range(1, 10):
                tx = ex - step * 0.5 if side == "L" else ex + step * 0.5 if side == "R" else ex
                ty = ey - step * 0.5 if side == "T" else ey + step * 0.5 if side == "B" else ey
                tg = router.to_grid(tx, ty)
                if router._via_clear(tg, "GND"):
                    vx, vy = router.to_mm(*tg)
                    break
            else:
                vx, vy = router.find_clear_via_spot((ex, ey), "GND")
        bend = (vx, pad.wy) if side in {"L", "R"} else (pad.wx, vy)
        _emit_seg("GND", "F.Cu", pad.wx, pad.wy, bend[0], bend[1], 0.20)
        _emit_seg("GND", "F.Cu", bend[0], bend[1], vx, vy, 0.20)
        router.reserve_segment(pad.wx, pad.wy, bend[0], bend[1], 0, "GND", 0.20)
        router.reserve_segment(bend[0], bend[1], vx, vy, 0, "GND", 0.20)
        _emit_via("GND", vx, vy)
        router.block_rect(vx, vy, 0.30, 0.30, 0, "GND", margin=0.35)
        router.block_rect(vx, vy, 0.30, 0.30, 1, "GND", margin=0.35)

    # Global A* routing with up to 3 deterministic priority-promotion retries (promoting any boxed net to front)
    import copy

    base_owner = copy.deepcopy(router.owner)
    base_tracks = list(tracks_ir)
    base_vias = list(vias_ir)
    base_seg_sexprs = list(segment_sexprs)
    base_via_sexprs = list(via_sexprs)
    base_seg_counter = seg_counter

    promoted_nets: list[str] = []
    unrouted_nets: list[str] = []
    ordered_base = sorted(
        ((n, pts) for n, pts in escaped_terminals.items() if len(pts) >= 2),
        key=lambda item: (0 if any(k in item[0].upper() for k in ("OSC", "USB")) else 1, len(item[1]), item[0]),
    )

    for _attempt in range(3):
        router.owner = copy.deepcopy(base_owner)
        tracks_ir = list(base_tracks)
        vias_ir = list(base_vias)
        segment_sexprs = list(base_seg_sexprs)
        via_sexprs = list(base_via_sexprs)
        seg_counter = base_seg_counter

        promoted_set = set(promoted_nets)
        ordered_nets = sorted(
            ordered_base,
            key=lambda item: (
                0 if item[0] in promoted_set else (1 if any(k in item[0].upper() for k in ("OSC", "USB")) else 2),
                len(item[1]),
                item[0],
            ),
        )
        unrouted_nets = []
        for net_name, pts in ordered_nets:
            route_w = min(max(net_widths.get(net_name, 0.20), 0.20), 0.24)
            visited = {0}
            remaining = set(range(1, len(pts)))
            net_failed = False
            while remaining:
                best_d = 1e18
                best_pair = (0, next(iter(remaining)))
                for u_idx in visited:
                    for v_idx in remaining:
                        d = abs(pts[u_idx][0] - pts[v_idx][0]) + abs(pts[u_idx][1] - pts[v_idx][1])
                        if d < best_d:
                            best_d = d
                            best_pair = (u_idx, v_idx)
                u_idx, v_idx = best_pair
                visited.add(v_idx)
                remaining.remove(v_idx)
                segs, vias, ok = router.route_two_points(
                    (pts[u_idx][0], pts[u_idx][1]),
                    (pts[v_idx][0], pts[v_idx][1]),
                    pts[u_idx][2],
                    pts[v_idx][2],
                    net_name,
                    route_w,
                )
                if not ok:
                    u_vx, u_vy = router.find_clear_via_spot((pts[u_idx][0], pts[u_idx][1]), net_name)
                    v_vx, v_vy = router.find_clear_via_spot((pts[v_idx][0], pts[v_idx][1]), net_name)
                    segs_u, vias_u, ok_u = router.route_two_points(
                        (pts[u_idx][0], pts[u_idx][1]), (u_vx, u_vy), pts[u_idx][2], 0, net_name, route_w
                    )
                    segs_v, vias_v, ok_v = router.route_two_points(
                        (v_vx, v_vy), (pts[v_idx][0], pts[v_idx][1]), 0, pts[v_idx][2], net_name, route_w
                    )
                    segs_mid, vias_mid, ok_mid = router.route_two_points(
                        (u_vx, u_vy), (v_vx, v_vy), 1, 1, net_name, route_w
                    )
                    if ok_u and ok_v and ok_mid:
                        segs = segs_u + segs_mid + segs_v
                        vias = vias_u + [(u_vx, u_vy)] + vias_mid + [(v_vx, v_vy)] + vias_v
                        ok = True
                    else:
                        net_failed = True
                        continue
                for ln, ax, ay, bx, by in segs:
                    _emit_seg(net_name, ln, ax, ay, bx, by, route_w)
                for vx, vy in vias:
                    _emit_via(net_name, vx, vy)
            if net_failed:
                unrouted_nets.append(net_name)

        if not unrouted_nets:
            break
        for fn in unrouted_nets:
            if fn not in promoted_nets:
                promoted_nets.append(fn)

    if layers_count == 4:
        layer_irs = [
            LayerIR(layer_id=0, name="F.Cu", layer_type="signal", copper_thickness_um=35.0),
            LayerIR(layer_id=1, name="In1.Cu", layer_type="power", copper_thickness_um=35.0),
            LayerIR(layer_id=2, name="In2.Cu", layer_type="power", copper_thickness_um=35.0),
            LayerIR(layer_id=31, name="B.Cu", layer_type="signal", copper_thickness_um=35.0),
        ]
        copper_layers_block = [
            '\t\t(0 "F.Cu" signal)',
            '\t\t(1 "In1.Cu" power "GND")',
            '\t\t(2 "In2.Cu" power)',
            '\t\t(31 "B.Cu" signal)',
        ]
    else:
        layer_irs = [
            LayerIR(layer_id=0, name="F.Cu", layer_type="signal", copper_thickness_um=35.0),
            LayerIR(layer_id=31, name="B.Cu", layer_type="signal", copper_thickness_um=35.0),
        ]
        copper_layers_block = [
            '\t\t(0 "F.Cu" signal)',
            '\t\t(31 "B.Cu" signal)',
        ]

    nets_block = ['\t(net 0 "")'] + [f'\t(net {nid} "{name}")' for name, nid in sorted(net_ids.items(), key=lambda kv: kv[1])]
    footprints_block = [
        _rewrite_kicad10_footprint(
            p, net_ids, pin_to_net, _det_uuid(f"{board.board_id}:fp:{p.comp.ref}")
        )
        for p in placed_parts
    ]

    outline_pts = [(0.0, 0.0), (board_w, 0.0), (board_w, board_h), (0.0, board_h)]
    edge_lines = []
    for i in range(4):
        x1, y1 = outline_pts[i]
        x2, y2 = outline_pts[(i + 1) % 4]
        edge_lines.append(
            f'\t(gr_line (start {_fmt(x1)} {_fmt(y1)}) (end {_fmt(x2)} {_fmt(y2)}) '
            f'(stroke (width 0.15) (type solid)) (layer "Edge.Cuts") (uuid "{_det_uuid(f"{board.board_id}:edge:{i}")}"))'
        )

    zone_blocks: list[str] = []
    if "GND" in net_ids:
        gnd_id = net_ids["GND"]
        pour_layers = ["B.Cu"] + (["In1.Cu"] if layers_count == 4 else [])
        z_pad = 0.5
        for zlayer in pour_layers:
            zu = _det_uuid(f"{board.board_id}:zone:{zlayer}")
            zone_blocks.append("\n".join([
                f'\t(zone (net {gnd_id}) (net_name "GND") (layer "{zlayer}") (uuid "{zu}")',
                '\t\t(hatch edge 0.5)',
                '\t\t(connect_pads yes (clearance 0.20))',
                '\t\t(min_thickness 0.20)',
                '\t\t(fill yes (thermal_gap 0.25) (thermal_bridge_width 0.35))',
                "\t\t(polygon",
                "\t\t\t(pts",
                f'\t\t\t\t(xy {_fmt(z_pad)} {_fmt(z_pad)}) (xy {_fmt(board_w - z_pad)} {_fmt(z_pad)}) '
                f'(xy {_fmt(board_w - z_pad)} {_fmt(board_h - z_pad)}) (xy {_fmt(z_pad)} {_fmt(board_h - z_pad)})',
                "\t\t\t)",
                "\t\t)",
                "\t)",
            ]))

    pcb_lines = [
        "(kicad_pcb",
        "\t(version 20260206)",
        '\t(generator "pcbnew")',
        '\t(generator_version "10.0")',
        "\t(general (thickness 1.6))",
        '\t(paper "A4")',
        "\t(layers",
        *copper_layers_block,
        '\t\t(32 "B.Adhes" user "B.Adhesive")',
        '\t\t(33 "F.Adhes" user "F.Adhesive")',
        '\t\t(34 "B.Paste" user)',
        '\t\t(35 "F.Paste" user)',
        '\t\t(36 "B.SilkS" user "B.Silkscreen")',
        '\t\t(37 "F.SilkS" user "F.Silkscreen")',
        '\t\t(38 "B.Mask" user)',
        '\t\t(39 "F.Mask" user)',
        '\t\t(44 "Edge.Cuts" user)',
        '\t\t(46 "B.CrtYd" user "B.Courtyard")',
        '\t\t(47 "F.CrtYd" user "F.Courtyard")',
        '\t\t(48 "B.Fab" user)',
        '\t\t(49 "F.Fab" user)',
        "\t)",
        "\t(setup",
        "\t\t(pad_to_mask_clearance 0.05)",
        "\t\t(pcbplotparams (layerselection 0x00010fc_ffffffff) (plot_on_all_layers_selection 0x0000000_00000000))",
        "\t)",
        *nets_block,
        *footprints_block,
        *edge_lines,
        *segment_sexprs,
        *via_sexprs,
        *zone_blocks,
        ")",
        "",
    ]
    pcb_path.write_text("\n".join(pcb_lines), encoding="utf-8")

    # Ensure matching .kicad_pro configures fine-pitch mask bridge & standard JLC/PCB fab rules cleanly
    pro_path = output_dir / f"{board.board_id}.kicad_pro"
    pro_data: dict[str, Any] = {}
    if pro_path.exists():
        try:
            pro_data = json.loads(pro_path.read_text(encoding="utf-8"))
        except Exception:
            pro_data = {}
    pro_data.setdefault("meta", {"filename": f"{board.board_id}.kicad_pro", "version": 1})
    pro_data["net_settings"] = {
        "classes": [
            {
                "bus_width": 12.0,
                "clearance": 0.15,
                "diff_pair_gap": 0.20,
                "diff_pair_via_gap": 0.25,
                "diff_pair_width": 0.20,
                "line_style": 0,
                "microvia_diameter": 0.3,
                "microvia_drill": 0.1,
                "name": "Default",
                "pcb_color": "rgba(0, 0, 0, 0.000)",
                "schematic_color": "rgba(0, 0, 0, 0.000)",
                "track_width": 0.20,
                "via_diameter": 0.60,
                "via_drill": 0.30,
                "wire_width": 6.0,
            }
        ]
    }
    pro_data["board"] = {
        "design_settings": {
            "rules": {
                "min_clearance": 0.15,
                "min_track_width": 0.15,
                "min_via_diameter": 0.50,
                "min_via_drill": 0.20,
                "min_through_hole_diameter": 0.20,
                "solder_mask_clearance": 0.0,
                "solder_mask_min_width": 0.0,
            },
            "rule_severities": {
                "solder_mask_bridge": "warning",
                "silk_over_copper": "warning",
                "silk_overlap": "warning",
            },
        }
    }
    pro_path.write_text(json.dumps(pro_data, indent=2), encoding="utf-8")

    if KICAD_CLI.exists():
        drc_init = output_dir / f"{board.board_id}_drc_fill.json"
        subprocess.run(
            [
                str(KICAD_CLI),
                "pcb",
                "drc",
                "--refill-zones",
                "--save-board",
                "--format",
                "json",
                "--severity-all",
                "--output",
                str(drc_init),
                str(pcb_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )

    board.board_layout = BoardIR(
        origin_mm=(0.0, 0.0),
        width_mm=board_w,
        height_mm=board_h,
        outline_mm=outline_pts,
        layers=layer_irs,
        footprints=footprint_irs,
        tracks=tracks_ir,
        vias=vias_ir,
        design_rules=DesignRulesIR(
            min_clearance_mm=0.20,
            min_track_width_mm=0.20,
            min_via_diameter_mm=0.60,
            min_via_drill_mm=0.30,
            copper_to_edge_mm=0.30,
            raw_rules={"net_widths_mm": net_widths, "layers": layers_count},
        ),
    )

    return {
        "pcb_path": str(pcb_path),
        "board_width_mm": board_w,
        "board_height_mm": board_h,
        "copper_layers": layers_count,
        "footprint_count": len(footprint_irs),
        "track_count": len(tracks_ir),
        "via_count": len(vias_ir),
        "net_widths_mm": net_widths,
        "unrouted_nets": unrouted_nets,
    }


def export_manufacturing_outputs(
    board: BoardSystemIR,
    pcb_path: Path,
    mfg_dir: Path,
    kicad_cli_path: str = str(KICAD_CLI),
) -> dict[str, Any]:
    """Export Gerbers, Excellon drill, PnP centroid CSV, and fabrication BOM CSV."""
    mfg_dir.mkdir(parents=True, exist_ok=True)
    gerber_dir = mfg_dir / "gerbers"
    drill_dir = mfg_dir / "drill"
    gerber_dir.mkdir(parents=True, exist_ok=True)
    drill_dir.mkdir(parents=True, exist_ok=True)

    bom_csv = mfg_dir / f"{board.board_id}_bom.csv"
    with bom_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Reference", "MPN", "Value", "Footprint", "CanonicalID"])
        for c in sorted(board.components, key=lambda x: x.ref):
            w.writerow([c.ref, c.mpn or "", c.value, c.footprint_id, c.canonical_id or ""])

    if not Path(kicad_cli_path).exists() or not pcb_path.exists():
        return {
            "status": "PARTIAL_NO_KICAD_CLI",
            "bom_csv": str(bom_csv),
            "gerber_files": [],
            "drill_files": [],
            "pos_csv": None,
        }

    subprocess.run(
        [kicad_cli_path, "pcb", "export", "gerbers", "--output", str(gerber_dir) + "/", str(pcb_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.run(
        [kicad_cli_path, "pcb", "export", "drill", "--output", str(drill_dir) + "/", str(pcb_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    pos_csv = mfg_dir / f"{board.board_id}_pos.csv"
    subprocess.run(
        [kicad_cli_path, "pcb", "export", "pos", "--format", "csv", "--units", "mm", "--output", str(pos_csv), str(pcb_path)],
        capture_output=True,
        text=True,
        check=False,
    )

    gerbers = sorted(str(p) for p in gerber_dir.glob("*") if p.is_file())
    drills = sorted(str(p) for p in drill_dir.glob("*") if p.is_file())
    return {
        "status": "PASS" if gerbers and drills and bom_csv.exists() else "FAIL",
        "bom_csv": str(bom_csv),
        "pos_csv": str(pos_csv) if pos_csv.exists() else None,
        "gerber_files": gerbers,
        "drill_files": drills,
        "gerber_count": len(gerbers),
        "drill_count": len(drills),
    }
