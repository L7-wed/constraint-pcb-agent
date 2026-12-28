#!/usr/bin/env python3
"""自研约束感知确定性布线求解器（纯 Python 标准库）。

与官方 `pcb route solve` 的关系：
  - 官方 `route solve` 是单层、零过孔、单端点对的离线证明器；
  - 本求解器在真实板快照上做双层换孔、八方向 45°、精确几何净距、
    多网优先级顺序与 rip-up 重排，输出可写回的确定性路径；
  - 单层零过孔请求的输出格式与官方 `route check` 完全兼容，
    可由官方 `pcb route check` 独立复验，不靠自证。

用法：
  python3 scripts/solver.py solve --board board.json --from REQ.json --out plan.json
  python3 scripts/solver.py check --board board.json --from REQ.json --plan plan.json --out check.json
  python3 scripts/solver.py batch --board board.json --strategy strategy.json --out batch.json
"""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

EPS = 1e-9
# 八方向：先正交后 45°，顺序固定保证确定性
DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1),
        (1, 1), (1, -1), (-1, 1), (-1, -1))
LAYER_IDS = (1, 2)  # 1=TOP, 2=BOTTOM


# --------------------------------------------------------------------------- #
# 基础几何（单位 mil，y-UP，与板快照一致）
# --------------------------------------------------------------------------- #
def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def point_seg_dist(px: float, py: float,
                   ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 < EPS:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def seg_seg_dist(a: tuple[float, float], b: tuple[float, float],
                 c: tuple[float, float], d: tuple[float, float]) -> float:
    """两线段最短距离；相交返回 0。"""
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def on_seg(p, q, r):
        return (min(p[0], q[0]) - EPS <= r[0] <= max(p[0], q[0]) + EPS and
                min(p[1], q[1]) - EPS <= r[1] <= max(p[1], q[1]) + EPS)

    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    if ((o1 > EPS and o2 < -EPS) or (o1 < -EPS and o2 > EPS)) and \
       ((o3 > EPS and o4 < -EPS) or (o3 < -EPS and o4 > EPS)):
        return 0.0
    if abs(o1) <= EPS and on_seg(a, b, c):
        return 0.0
    if abs(o2) <= EPS and on_seg(a, b, d):
        return 0.0
    if abs(o3) <= EPS and on_seg(c, d, a):
        return 0.0
    if abs(o4) <= EPS and on_seg(c, d, b):
        return 0.0
    return min(point_seg_dist(a[0], a[1], c[0], c[1], d[0], d[1]),
               point_seg_dist(b[0], b[1], c[0], c[1], d[0], d[1]),
               point_seg_dist(c[0], c[1], a[0], a[1], b[0], b[1]),
               point_seg_dist(d[0], d[1], a[0], a[1], b[0], b[1]))


def point_in_poly(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > py) != (y2 > py):
            x_int = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            if px < x_int:
                inside = not inside
    return inside


def seg_poly_boundary_dist(a: tuple[float, float], b: tuple[float, float],
                           poly: list[tuple[float, float]]) -> float:
    """线段到多边形边界的最短距离（不判内外），用于板边净距。"""
    best = float("inf")
    n = len(poly)
    for i in range(n):
        best = min(best, seg_seg_dist(a, b, poly[i], poly[(i + 1) % n]))
    return best


def seg_poly_dist(a: tuple[float, float], b: tuple[float, float],
                  poly: list[tuple[float, float]]) -> float:
    """线段到多边形（含内部）距离；相交或在内部返回 0，用于障碍/禁布区。"""
    if point_in_poly(a[0], a[1], poly) or point_in_poly(b[0], b[1], poly):
        return 0.0
    n = len(poly)
    best = float("inf")
    for i in range(n):
        best = min(best, seg_seg_dist(a, b, poly[i], poly[(i + 1) % n]))
        if best < EPS:
            return 0.0
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    if point_in_poly(mid[0], mid[1], poly):
        return 0.0
    return best


def rect_poly(cx: float, cy: float, w: float, h: float,
              rot_deg: float = 0.0) -> list[tuple[float, float]]:
    c, s = math.cos(math.radians(rot_deg)), math.sin(math.radians(rot_deg))
    hw, hh = w / 2, h / 2
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    return [(cx + x * c - y * s, cy + x * s + y * c) for x, y in corners]


def circle_poly(cx: float, cy: float, r: float, n: int = 16) -> list[tuple[float, float]]:
    return [(cx + r * math.cos(2 * math.pi * i / n),
             cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


# --------------------------------------------------------------------------- #
# 板快照与障碍建模
# --------------------------------------------------------------------------- #
@dataclass
class Obstacle:
    net: str
    layer: int
    kind: str                      # "poly" | "seg" | "circle"
    geom: object                   # poly: list[(x,y)]; seg: (a,b,half_w); circle: (cx,cy,r)
    locked: bool = False
    owner: str = ""                # 生成该障碍的网络/请求，供 rip-up 使用
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    clearance: float = 0.0         # 该障碍要求的独立最小净距（如 Slot Region ≥11.8mil），取 max(板级净距, clearance)

    def __post_init__(self) -> None:
        if self.kind == "poly":
            xs = [p[0] for p in self.geom]
            ys = [p[1] for p in self.geom]
            self.bbox = (min(xs), min(ys), max(xs), max(ys))
        elif self.kind == "seg":
            (ax, ay), (bx, by), hw = self.geom
            self.bbox = (min(ax, bx) - hw, min(ay, by) - hw,
                         max(ax, bx) + hw, max(ay, by) + hw)
        elif self.kind == "circle":
            cx, cy, r = self.geom
            self.bbox = (cx - r, cy - r, cx + r, cy + r)


@dataclass
class Pad:
    ref: str                       # "U1.3"
    net: str
    layer: int
    x: float
    y: float
    poly: list[tuple[float, float]]
    bbox: tuple[float, float, float, float]


class Board:
    def __init__(self, data: dict, board_sha256: str = ""):
        self.raw = data
        self.sha256 = board_sha256
        self.rules = self._rules(data.get("rules", {}))
        self.outline = self._outline(data.get("outline", {}))
        self.pads: dict[str, Pad] = {}
        self.obstacles: list[Obstacle] = []
        self._grid: dict[tuple[int, int], list[Obstacle]] | None = None
        self._cell: float = 60.0
        self._load_pads(data)
        self._load_copper(data.get("copper", {}))

    def build_spatial_index(self, cell: float = 60.0) -> None:
        """按障碍 bbox 外扩净距建立均匀网格索引，仅减少精确几何检查的候选数，不改变判定。"""
        self._cell = cell
        clr = _obs_clearance(self, "")
        grid: dict[tuple[int, int], list[Obstacle]] = {}
        for ob in self.obstacles:
            x0, y0, x1, y1 = ob.bbox
            oclr = max(clr, ob.clearance or 0.0)
            ix0, iy0 = math.floor((x0 - oclr) / cell), math.floor((y0 - oclr) / cell)
            ix1, iy1 = math.floor((x1 + oclr) / cell), math.floor((y1 + oclr) / cell)
            for ix in range(ix0, ix1 + 1):
                for iy in range(iy0, iy1 + 1):
                    grid.setdefault((ix, iy), []).append(ob)
        self._grid = grid

    def query_obstacles(self, x0: float, y0: float, x1: float, y1: float,
                        pad: float = 0.0) -> list[Obstacle]:
        """取与查询矩形可能相交的障碍候选（去重）。"""
        if self._grid is None:
            return self.obstacles
        cell = self._cell
        seen: set[int] = set()
        out: list[Obstacle] = []
        for ix in range(math.floor((x0 - pad) / cell), math.floor((x1 + pad) / cell) + 1):
            for iy in range(math.floor((y0 - pad) / cell), math.floor((y1 + pad) / cell) + 1):
                for ob in self._grid.get((ix, iy), ()):
                    oid = id(ob)
                    if oid not in seen:
                        seen.add(oid)
                        out.append(ob)
        return out

    @staticmethod
    def _rules(r: dict) -> dict:
        return {
            "clearanceMil": float(r.get("clearanceMil", 6.0)),
            "clearanceTrackTrackMil": float(r.get("clearanceTrackTrackMil", r.get("clearanceMil", 6.0))),
            "trackWidthMil": float(r.get("trackWidthMil", 10.0)),
            "powerWidthMil": float(r.get("powerWidthMil", 20.0)),
            "trackWidthMinMil": float(r.get("trackWidthMinMil", 5.0)),
            "viaDrillMil": float(r.get("viaDrillMil", 12.0)),
            "viaDiameterMil": float(r.get("viaDiameterMil", 24.0)),
            "copperToEdgeMil": float(r.get("copperToEdgeMil", 10.0)),
            "source": r.get("source", "unknown"),
        }

    @staticmethod
    def _outline(o: dict) -> list[tuple[float, float]]:
        pts = o.get("points") or []
        if len(pts) >= 3:
            return [(float(p[0]), float(p[1])) for p in pts]
        bb = o.get("bbox", {})
        if bb:
            x0, y0, x1, y1 = (float(bb["minX"]), float(bb["minY"]),
                              float(bb["maxX"]), float(bb["maxY"]))
            return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return []

    def _load_pads(self, data: dict) -> None:
        for comp in data.get("components", []):
            des = comp.get("designator", "")
            layer = int(comp.get("layer", 1)) if comp.get("layer") in (1, 2) else 1
            for pad in comp.get("pads", []):
                ref = f"{des}.{pad.get('padNumber', '')}"
                x, y = float(pad["x"]), float(pad["y"])
                w, h = float(pad.get("width", 0) or 0), float(pad.get("height", 0) or 0)
                rot = float(pad.get("rotation", 0) or 0)
                shape = pad.get("shape") or []
                if shape and str(shape[0]).upper() in ("CIRCLE", "OVAL", "OBLONG"):
                    if w <= 0:
                        w = float(shape[1]) if len(shape) > 1 else 0.0
                    if h <= 0:
                        h = float(shape[2]) if len(shape) > 2 else w
                if w <= 0 or h <= 0:
                    poly = circle_poly(x, y, 10.0)
                elif shape and str(shape[0]).upper() == "CIRCLE":
                    poly = circle_poly(x, y, max(w, h) / 2)
                else:
                    poly = rect_poly(x, y, w, h, rot)
                xs, ys = [p[0] for p in poly], [p[1] for p in poly]
                raw_pl = pad.get("layer", layer)
                hole = pad.get("hole")
                is_th = raw_pl == 12 or (isinstance(hole, list) and len(hole) >= 2 and hole[1])
                pl = 0 if is_th else (int(raw_pl) if raw_pl in (1, 2) else layer)
                self.pads[ref] = Pad(
                    ref=ref, net=str(pad.get("net") or ""), layer=pl,
                    x=x, y=y, poly=poly,
                    bbox=(min(xs), min(ys), max(xs), max(ys)),
                )
                # 所有焊盘（含无网络散热焊盘）都是实物铜，必须作为异网障碍参与净距检查；
                # 通孔焊盘（layer=12 / 带钻孔 hole）同时贯通顶层与底层，layer=0 表示全层障碍。
                self.obstacles.append(Obstacle(
                    net=self.pads[ref].net, layer=0 if is_th else pl, kind="poly",
                    geom=poly, locked=True, owner="pad:" + ref,
                ))

    def _load_copper(self, copper: dict) -> None:
        for ln in copper.get("lines", []):
            layer = int(ln.get("layer", 1))
            if layer not in LAYER_IDS:
                continue
            a = (float(ln["startX"]), float(ln["startY"]))
            b = (float(ln["endX"]), float(ln["endY"]))
            hw = float(ln.get("lineWidth", self.rules["trackWidthMil"])) / 2
            self.obstacles.append(Obstacle(
                net=str(ln.get("net") or ""), layer=layer, kind="seg",
                geom=(a, b, hw), locked=bool(ln.get("locked", False)),
                owner="line:" + str(ln.get("primitiveId", "")),
            ))
        for arc in copper.get("arcs", []):
            layer = int(arc.get("layer", 1))
            if layer not in LAYER_IDS:
                continue
            # 圆弧以密集折线逼近，保守但精确
            cx, cy, r = float(arc.get("centerX", arc.get("x", 0))), \
                        float(arc.get("centerY", arc.get("y", 0))), \
                        float(arc.get("radius", 0))
            if r <= 0:
                continue
            start = math.radians(float(arc.get("startAngle", 0)))
            end = math.radians(float(arc.get("endAngle", 360)))
            steps = max(8, int(abs(end - start) / math.radians(10)))
            pts = [(cx + r * math.cos(start + (end - start) * i / steps),
                    cy + r * math.sin(start + (end - start) * i / steps))
                   for i in range(steps + 1)]
            hw = float(arc.get("lineWidth", self.rules["trackWidthMil"])) / 2
            for a, b in zip(pts, pts[1:]):
                self.obstacles.append(Obstacle(
                    net=str(arc.get("net") or ""), layer=layer, kind="seg",
                    geom=(a, b, hw), locked=bool(arc.get("locked", False)),
                    owner="arc:" + str(arc.get("primitiveId", "")),
                ))
        for via in copper.get("vias", []):
            x, y = float(via.get("x", 0)), float(via.get("y", 0))
            r = float(via.get("diameter", self.rules["viaDiameterMil"])) / 2
            ob = Obstacle(net=str(via.get("net") or ""), layer=0, kind="circle",
                          geom=(x, y, r), locked=bool(via.get("locked", False)),
                          owner="via:" + str(via.get("primitiveId", "")))
            self.obstacles.append(ob)
        for reg in copper.get("regions", []) + copper.get("pours", []):
            if reg.get("net"):
                continue  # 铺铜按同网可穿越处理；禁布区（无 net）作为全层障碍接入
            pts = reg.get("points") or []
            if len(pts) < 3 and reg.get("bbox"):
                bb = reg["bbox"]
                poly = [(bb["minX"], bb["minY"]), (bb["maxX"], bb["minY"]),
                        (bb["maxX"], bb["maxY"]), (bb["minX"], bb["maxY"])]
            else:
                poly = [(float(p[0]), float(p[1])) for p in pts] if len(pts) >= 3 else []
            if len(poly) >= 3:
                rlayer = int(reg.get("layer", 12)) if reg.get("layer") in (1, 2, 12) else 0
                self.obstacles.append(Obstacle(
                    net="", layer=0 if rlayer == 12 else rlayer, kind="poly", geom=poly, locked=True,
                    owner="keepout:" + str(reg.get("primitiveId", "")),
                    clearance=float(reg.get("clearance", 0.0) or 0.0),
                ))

    def add_route(self, net: str, segments: list[tuple[int, tuple[float, float],
                                                       tuple[float, float], float]],
                  vias: list[tuple[float, float]], owner: str, locked: bool = False) -> None:
        for layer, a, b, width in segments:
            self.obstacles.append(Obstacle(
                net=net, layer=layer, kind="seg", geom=(a, b, width / 2),
                locked=locked, owner=owner,
            ))
        for x, y in vias:
            self.obstacles.append(Obstacle(
                net=net, layer=0, kind="circle",
                geom=(x, y, self.rules["viaDiameterMil"] / 2),
                locked=locked, owner=owner,
            ))

    def remove_route(self, owner: str) -> int:
        before = len(self.obstacles)
        self.obstacles = [o for o in self.obstacles if o.owner != owner]
        return before - len(self.obstacles)


# --------------------------------------------------------------------------- #
# 精确几何净距检查
# --------------------------------------------------------------------------- #
def _obs_clearance(board: Board, net: str) -> float:
    """异网铜-铜净距取板级 clearanceMil 与 track-track 的较大值，保守。"""
    return max(board.rules["clearanceMil"], board.rules["clearanceTrackTrackMil"])


def _geom_dist(seg_a: tuple[float, float], seg_b: tuple[float, float],
               half_w: float, ob: Obstacle) -> float:
    """候选线段（含半宽）到障碍几何表面距离。"""
    if ob.kind == "seg":
        a, b, hw = ob.geom
        return seg_seg_dist(seg_a, seg_b, a, b) - half_w - hw
    if ob.kind == "poly":
        return seg_poly_dist(seg_a, seg_b, ob.geom) - half_w
    if ob.kind == "circle":
        cx, cy, r = ob.geom
        return point_seg_dist(cx, cy, seg_a[0], seg_a[1], seg_b[0], seg_b[1]) - half_w - r
    return float("inf")


def segment_clear(board: Board, net: str, layer: int,
                  a: tuple[float, float], b: tuple[float, float],
                  width: float) -> tuple[bool, str]:
    """检查一段走线是否与异网铜/禁布区/板边满足净距。"""
    half_w = width / 2
    clr = _obs_clearance(board, net)
    # 板边净距：线段须在板框内，且距板框边界 >= copperToEdge + half_w
    if board.outline:
        if not point_in_poly(a[0], a[1], board.outline) or \
           not point_in_poly(b[0], b[1], board.outline):
            return False, "outside_board"
        d_edge = seg_poly_boundary_dist(a, b, board.outline)
        if d_edge < board.rules["copperToEdgeMil"] + half_w - EPS:
            return False, "edge_clearance"
    candidates = board.query_obstacles(min(a[0], b[0]), min(a[1], b[1]),
                                       max(a[0], b[0]), max(a[1], b[1]), half_w)
    for ob in candidates:
        if ob.layer != 0 and ob.layer != layer:
            continue
        if ob.net == net and ob.net != "":
            continue
        # 无网络焊盘（如散热焊盘）同样是不可穿越的实物铜，必须满足净距；
        # 官方 pcb route check 会判穿过的走线 clearance 违规，故不得豁免。
        eff_clr = max(clr, ob.clearance or 0.0)
        if _geom_dist(a, b, half_w, ob) < eff_clr - EPS:
            return False, f"clearance:{ob.owner}"
    return True, ""


def via_clear(board: Board, net: str, p: tuple[float, float],
              allow_via_in_pad: bool = False) -> tuple[bool, str]:
    """检查过孔圆盘是否与异网铜/禁布区/板边满足净距，并默认禁止 via-in-pad。"""
    r = board.rules["viaDiameterMil"] / 2
    clr = _obs_clearance(board, net)
    if board.outline:
        if not point_in_poly(p[0], p[1], board.outline):
            return False, "outside_board"
        d_edge = seg_poly_boundary_dist(p, p, board.outline)
        if d_edge < board.rules["copperToEdgeMil"] + r - EPS:
            return False, "edge_clearance"
    if not allow_via_in_pad:
        for pad in board.pads.values():
            x0, y0, x1, y1 = pad.bbox
            if p[0] < x0 - r or p[0] > x1 + r or p[1] < y0 - r or p[1] > y1 + r:
                continue
            d = seg_poly_dist(p, p, pad.poly)
            if d < r - EPS:
                return False, "via_in_pad:" + pad.ref
    for ob in board.query_obstacles(p[0], p[1], p[0], p[1], r):
        if ob.layer != 0 and ob.layer not in LAYER_IDS:
            continue
        if ob.net == net and ob.net != "":
            continue
        if ob.kind == "circle":
            cx, cy, orad = ob.geom
            d = math.hypot(p[0] - cx, p[1] - cy) - r - orad
        elif ob.kind == "seg":
            a, b, hw = ob.geom
            d = point_seg_dist(p[0], p[1], a[0], a[1], b[0], b[1]) - r - hw
        else:
            d = -r if point_in_poly(p[0], p[1], ob.geom) else \
                seg_poly_dist(p, p, ob.geom) - r
        if d < max(clr, ob.clearance or 0.0) - EPS:
            return False, f"via_clearance:{ob.owner}"
    return True, ""


# --------------------------------------------------------------------------- #
# 路径规划：八方向 45° A*（双层换孔）
# --------------------------------------------------------------------------- #
@dataclass
class SolveResult:
    status: str                    # "pass" | "incomplete" | "rejected"
    reason: str = ""
    segments: list[tuple[int, tuple[float, float], tuple[float, float], float]] = field(default_factory=list)
    vias: list[tuple[float, float]] = field(default_factory=list)
    length_mil: float = 0.0
    bends: int = 0
    states: int = 0
    layers: list[int] = field(default_factory=list)


def _snap(x: float, y: float, ox: float, oy: float, step: float) -> tuple[int, int]:
    return int(round((x - ox) / step)), int(round((y - oy) / step))


def _simplify(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """合并共线点，保留 45°/90° 折点。"""
    if len(points) <= 2:
        return list(points)
    out = [points[0]]
    for i in range(1, len(points) - 1):
        a, b, c = out[-1], points[i], points[i + 1]
        v1 = (b[0] - a[0], b[1] - a[1])
        v2 = (c[0] - b[0], c[1] - b[1])
        cross = abs(v1[0] * v2[1] - v1[1] * v2[0])
        dot = v1[0] * v2[0] + v1[1] * v2[1]
        if cross > EPS or dot < 0:
            out.append(b)
    out.append(points[-1])
    return out


def route_pair(board: Board, req: dict, extra_obstacles: Iterable[Obstacle] = ()) -> SolveResult:
    """单层或双层端点对求解。req 兼容官方 schemaVersion 1，另支持可选 allow_vias。"""
    net = str(req["net"])
    width = float(req.get("widthMil", board.rules["trackWidthMil"]))
    if width < board.rules["trackWidthMinMil"] - EPS:
        return SolveResult("rejected", "width_below_spec")
    start_ref, end_ref = str(req["from"]), str(req["to"])
    if start_ref not in board.pads or end_ref not in board.pads:
        return SolveResult("rejected", "missing_pad")
    sp, ep = board.pads[start_ref], board.pads[end_ref]
    if sp.net != net or ep.net != net:
        return SolveResult("rejected", "net_mismatch")
    allow_vias = bool(req.get("allowVias", False))
    layers = tuple(req.get("layers", LAYER_IDS)) if allow_vias else (int(req.get("layer", 1)),)
    step = float(req.get("stepMil", 5.0))
    max_states = int(req.get("maxStates", 120000))
    max_detour = float(req.get("maxDetourMil", 600.0))
    via_penalty = float(req.get("viaPenaltyMil", 60.0))
    bend_penalty = float(req.get("bendPenaltyMil", 4.0))
    allow_via_in_pad = bool(req.get("allowViaInPad", False))

    saved = board.obstacles
    saved_grid = board._grid
    board.obstacles = list(saved) + list(extra_obstacles)
    board.build_spatial_index()
    try:
        ox, oy = sp.x, sp.y
        gx_end, gy_end = _snap(ep.x, ep.y, ox, oy, step)
        end_snap = (ox + gx_end * step, oy + gy_end * step)
        snap_err = math.hypot(end_snap[0] - ep.x, end_snap[1] - ep.y)
        if snap_err > step:
            return SolveResult("rejected", "endpoint_off_grid")
        straight = math.hypot(ep.x - sp.x, ep.y - sp.y)
        h_limit = straight + max_detour + snap_err

        # 起终点所在层必须可接入焊盘；通孔焊盘（sp.layer=0）可在层 1 或层 2 直接接入
        start_layers = tuple(l for l in layers if sp.layer in (0, l))
        end_layers = tuple(l for l in layers if ep.layer in (0, l))
        if not start_layers or not end_layers:
            return SolveResult("rejected", "pad_layer_unavailable")

        # 状态 (gx, gy, layer, dir_idx)，dir_idx=-1 表示起点
        goal_xy = (gx_end, gy_end)
        # 启发式：八方向八向距 * step（可采纳）
        def heur(gx: int, gy: int, layer: int) -> float:
            dx, dy = abs(gx - gx_end), abs(gy - gy_end)
            octile = max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy)
            return octile * step + (via_penalty if layer not in end_layers else 0.0)

        start_state = (0, 0, start_layers[0], -1)
        pq = []
        best: dict[tuple[int, int, int, int], float] = {}
        parent: dict[tuple[int, int, int, int], tuple] = {}
        for sl in start_layers:
            st0 = (0, 0, sl, -1)
            best[st0] = 0.0
            heapq.heappush(pq, (heur(0, 0, sl), 0.0, 0, st0))
        states = 0
        goal_state = None
        # 网格范围约束在板框 bbox 内
        obb = board.raw.get("outline", {}).get("bbox", {})
        if obb:
            x0, y0, x1, y1 = obb["minX"], obb["minY"], obb["maxX"], obb["maxY"]
        else:
            x0, y0, x1, y1 = min(p[0] for p in board.outline), min(p[1] for p in board.outline), \
                             max(p[0] for p in board.outline), max(p[1] for p in board.outline)

        while pq:
            f, g, seq, st = heapq.heappop(pq)
            if g > best.get(st, float("inf")) + EPS:
                continue
            states += 1
            if states > max_states:
                return SolveResult("incomplete", "max_states_exhausted", states=states)
            gx, gy, layer, d = st
            if (gx, gy) == goal_xy and layer in end_layers:
                goal_state = st
                break
            cx, cy = ox + gx * step, oy + gy * step
            # 八方向移动
            for di, (dx, dy) in enumerate(DIRS):
                nx, ny = gx + dx, gy + dy
                tx, ty = ox + nx * step, oy + ny * step
                if tx < x0 or tx > x1 or ty < y0 or ty > y1:
                    continue
                if math.hypot(tx - ox, ty - oy) > h_limit:
                    continue
                ok, why = segment_clear(board, net, layer, (cx, cy), (tx, ty), width)
                if not ok:
                    continue
                cost = step * (math.sqrt(2) if dx and dy else 1.0)
                if d >= 0 and di != d:
                    cost += bend_penalty
                ns = (nx, ny, layer, di)
                ng = g + cost
                if ng < best.get(ns, float("inf")) - EPS:
                    best[ns] = ng
                    parent[ns] = st
                    heapq.heappush(pq, (ng + heur(nx, ny, layer), ng, seq + 1, ns))
            # 换层（过孔）
            if allow_vias and len(layers) > 1:
                ok, why = via_clear(board, net, (cx, cy), allow_via_in_pad)
                if ok:
                    for nl in layers:
                        if nl == layer:
                            continue
                        ns = (gx, gy, nl, -1)
                        ng = g + via_penalty
                        if ng < best.get(ns, float("inf")) - EPS:
                            best[ns] = ng
                            parent[ns] = st
                            heapq.heappush(pq, (ng + heur(gx, gy, nl), ng, seq + 1, ns))
        if goal_state is None:
            return SolveResult("incomplete", "no_feasible_path", states=states)

        # 回溯状态路径
        chain = []
        cur = goal_state
        while cur != start_state:
            chain.append(cur)
            cur = parent[cur]
        chain.append(start_state)
        chain.reverse()
        # 按路径顺序分段（换层即断开），记录过孔
        segments: list[tuple[int, tuple[float, float], tuple[float, float], float]] = []
        vias: list[tuple[float, float]] = []
        runs: list[tuple[int, list[tuple[float, float]]]] = []
        cur_layer = chain[0][2]
        cur_pts = [(sp.x, sp.y)]
        for a, b in zip(chain, chain[1:]):
            if a[2] != b[2]:
                px, py = ox + a[0] * step, oy + a[1] * step
                cur_pts.append((px, py))
                runs.append((cur_layer, cur_pts))
                vias.append((px, py))
                cur_layer = b[2]
                cur_pts = [(px, py)]
            else:
                cur_pts.append((ox + b[0] * step, oy + b[1] * step))
        # 终点 snap 回真实焊盘中心
        cur_pts[-1] = (ep.x, ep.y)
        runs.append((cur_layer, cur_pts))
        for lyr, pts in runs:
            simp = _simplify(pts)
            for a, b in zip(simp, simp[1:]):
                if math.hypot(b[0] - a[0], b[1] - a[1]) > EPS:
                    segments.append((lyr, a, b, width))
        length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for _, a, b, _ in segments)
        # 折点数：同层相邻段方向变化
        bends = 0
        prev = None
        for lyr, a, b, _ in segments:
            dvec = (round((b[0] - a[0]) / max(EPS, math.hypot(b[0] - a[0], b[1] - a[1])) * 1000),
                    round((b[1] - a[1]) / max(EPS, math.hypot(b[0] - a[0], b[1] - a[1])) * 1000))
            if prev is not None and prev[0] == lyr and prev[1] != dvec:
                bends += 1
            prev = (lyr, dvec)
        out_layers = sorted(set(l for l, _, _, _ in segments))
        res = SolveResult("pass", "", segments=segments, vias=vias,
                          length_mil=length, bends=bends, states=states,
                          layers=out_layers)
        # 独立几何复核：逐段与逐过孔重验（与 verify_plan 同判据）
        for lyr, a, b, w in segments:
            ok, why = segment_clear(board, net, lyr, a, b, w)
            if not ok:
                return SolveResult("rejected", "self_check:" + why, segments=segments,
                                   vias=vias, length_mil=length, bends=bends,
                                   states=states, layers=out_layers)
        for p in vias:
            ok, why = via_clear(board, net, p, allow_via_in_pad)
            if not ok:
                return SolveResult("rejected", "self_check:" + why, segments=segments,
                                   vias=vias, length_mil=length, bends=bends,
                                   states=states, layers=out_layers)
        return res
    finally:
        board.obstacles = saved
        board._grid = saved_grid


# --------------------------------------------------------------------------- #
# Plan 输出与独立复验
# --------------------------------------------------------------------------- #
def plan_from_result(board: Board, req: dict, board_sha: str, req_sha: str,
                     res: SolveResult, preview: str = "") -> dict:
    """单层零过孔时输出与官方 `pcb route check` 严格兼容的纯净 plan（无额外字段）。"""
    pts: list[list[float]] = []
    if res.segments and (len(res.layers) == 1 and not res.vias):
        pts.append([res.segments[0][1][0], res.segments[0][1][1]])
        for _, _, b, _ in res.segments:
            pts.append([b[0], b[1]])
    return {
        "schemaVersion": 1,
        "status": res.status,
        "boardSha256": board_sha,
        "requestSha256": req_sha,
        "preview": preview,
        "candidate": {
            "net": req["net"],
            "layer": int(req.get("layer", 1)),
            "widthMil": float(req.get("widthMil", board.rules["trackWidthMil"])),
            "points": pts,
        },
        "search": {
            "status": "found" if res.status == "pass" else res.status,
            "points": pts,
            "states": res.states,
            "length": res.length_mil,
            "bends": res.bends,
        },
        "lengthMil": round(res.length_mil, 6),
        "bends": res.bends,
        "limitations": [
            "deterministic grid A* with exact measured geometry; no global optimality claim",
            "official pcb route check compatibility applies to single-layer zero-via plans only",
        ],
    }


def detail_from_result(board: Board, req: dict, res: SolveResult, plan: dict) -> dict:
    """自研求解器扩展明细（多层换孔、routes、搜索统计），与官方 plan 分离存放。"""
    return {
        "schemaVersion": 1,
        "status": res.status,
        "solver": "constraint-pcb-agent/scripts/solver.py v1.0",
        "reason": res.reason,
        "planSha256": hashlib.sha256(json.dumps(plan, ensure_ascii=False,
                                                sort_keys=True).encode("utf-8")).hexdigest(),
        "lengthMil": round(res.length_mil, 6),
        "bends": res.bends,
        "states": res.states,
        "layers": res.layers,
        "vias": [{"x": round(p[0], 6), "y": round(p[1], 6)} for p in res.vias],
        "routes": [
            {"layer": lyr, "widthMil": w,
             "points": [[a[0], a[1]], [b[0], b[1]]]}
            for lyr, a, b, w in res.segments
        ],
    }


def verify_plan(board: Board, req: dict, plan: dict,
                board_sha: str, req_sha: str, plan_sha: str = "") -> dict:
    """独立复验：只从 board+req+plan 重新验几何，不复用求解器搜索状态。"""
    errors: list[str] = []
    if plan.get("status") != "pass":
        errors.append("status_not_pass")
    if plan.get("boardSha256") != board_sha:
        errors.append("board_sha_mismatch")
    if plan.get("requestSha256") != req_sha:
        errors.append("request_sha_mismatch")
    net = str(req["net"])
    width = float(req.get("widthMil", board.rules["trackWidthMil"]))
    sp, ep = board.pads.get(str(req["from"])), board.pads.get(str(req["to"]))
    if not sp or not ep:
        errors.append("missing_endpoint_pad")
        return {"status": "fail", "errors": errors}
    if sp.net != net or ep.net != net:
        errors.append("net_mismatch")
    routes = plan.get("routes") or []
    if not routes:
        # 兼容官方单层 plan（只有 candidate.points）
        pts = (plan.get("candidate") or {}).get("points") or []
        routes = [{"layer": int(req.get("layer", 1)), "widthMil": width,
                   "points": pts}] if len(pts) >= 2 else []
        if routes:
            # 官方单层 plan 的几何复验
            pts = [(float(p[0]), float(p[1])) for p in routes[0]["points"]]
            if math.hypot(pts[0][0] - sp.x, pts[0][1] - sp.y) > EPS or \
               math.hypot(pts[-1][0] - ep.x, pts[-1][1] - ep.y) > EPS:
                errors.append("endpoint_mismatch")
            for a, b in zip(pts, pts[1:]):
                ok, why = segment_clear(board, net, int(req.get("layer", 1)), a, b, width)
                if not ok:
                    errors.append("segment:" + why)
                dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
                if dx > EPS and dy > EPS and abs(dx - dy) > 0.02:
                    errors.append("non_45_degree")
            return {"status": "pass" if not errors else "fail", "errors": errors,
                    "planSha256": plan_sha}
    # 自研多层 plan
    segs = []
    for r in routes:
        lyr = int(r["layer"])
        w = float(r.get("widthMil", width))
        pts = [(float(p[0]), float(p[1])) for p in r["points"]]
        if abs(w - width) > EPS:
            errors.append("width_mismatch")
        for a, b in zip(pts, pts[1:]):
            ok, why = segment_clear(board, net, lyr, a, b, w)
            if not ok:
                errors.append("segment:" + why)
            segs.append((lyr, a, b, w))
    if segs:
        if math.hypot(segs[0][1][0] - sp.x, segs[0][1][1] - sp.y) > EPS:
            errors.append("start_endpoint_mismatch")
        if math.hypot(segs[-1][2][0] - ep.x, segs[-1][2][1] - ep.y) > EPS:
            errors.append("end_endpoint_mismatch")
    vias = plan.get("vias") or []
    for v in vias:
        ok, why = via_clear(board, net, (float(v["x"]), float(v["y"])))
        if not ok:
            errors.append("via:" + why)
    return {"status": "pass" if not errors else "fail", "errors": errors,
            "planSha256": plan_sha}


def render_svg(board: Board, plan: dict, out: Path) -> None:
    """输出简单 SVG 预览（板框、焊盘、已有铜与候选路径）。"""
    bb = board.raw.get("outline", {}).get("bbox", {})
    x0, y0 = float(bb.get("minX", 0)), float(bb.get("minY", 0))
    x1, y1 = float(bb.get("maxX", 2000)), float(bb.get("maxY", 1500))
    w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
    pad = 40
    sx = sy = min(800 / (w + 2 * pad), 600 / (h + 2 * pad))
    def tx(x): return (x - x0 + pad) * sx
    def ty(y): return (y1 - y + pad) * sy  # y-UP -> SVG y-DOWN
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{int((w+2*pad)*sx)}" '
             f'height="{int((h+2*pad)*sy)}" viewBox="0 0 {int((w+2*pad)*sx)} {int((h+2*pad)*sy)}">',
             '<rect width="100%" height="100%" fill="#111827"/>']
    if board.outline:
        pts = " ".join(f"{tx(x):.2f},{ty(y):.2f}" for x, y in board.outline)
        parts.append(f'<polygon points="{pts}" fill="none" stroke="#6b7280" stroke-width="1.5"/>')
    for ob in board.obstacles:
        if ob.kind == "poly":
            pts = " ".join(f"{tx(x):.2f},{ty(y):.2f}" for x, y in ob.geom)
            color = "#f59e0b" if ob.net else "#ef4444"
            parts.append(f'<polygon points="{pts}" fill="{color}" fill-opacity="0.5"/>')
        elif ob.kind == "seg":
            a, b, hw = ob.geom
            color = "#38bdf8" if ob.net == plan.get("candidate", {}).get("net") else "#64748b"
            parts.append(f'<line x1="{tx(a[0]):.2f}" y1="{ty(a[1]):.2f}" '
                         f'x2="{tx(b[0]):.2f}" y2="{ty(b[1]):.2f}" '
                         f'stroke="{color}" stroke-width="{max(1, 2*hw*sx):.2f}"/>')
    for r in plan.get("routes", []):
        pts = r["points"]
        for a, b in zip(pts, pts[1:]):
            parts.append(f'<line x1="{tx(a[0]):.2f}" y1="{ty(a[1]):.2f}" '
                         f'x2="{tx(b[0]):.2f}" y2="{ty(b[1]):.2f}" '
                         f'stroke="#22c55e" stroke-width="{max(2, r["widthMil"]*sx):.2f}"/>')
    for v in plan.get("vias", []):
        parts.append(f'<circle cx="{tx(v["x"]):.2f}" cy="{ty(v["y"]):.2f}" '
                     f'r="{max(3, board.rules["viaDiameterMil"]/2*sx):.2f}" '
                     f'fill="#a855f7" stroke="#fff" stroke-width="1"/>')
    parts.append("</svg>")
    out.write_text("\n".join(parts), encoding="utf-8")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def cmd_solve(args) -> int:
    board_path, req_path, out_path = Path(args.board), Path(args.from_file), Path(args.out)
    board = Board(json.loads(board_path.read_text(encoding="utf-8")), sha256_file(board_path))
    req = json.loads(req_path.read_text(encoding="utf-8"))
    if args.allow_vias:
        req["allowVias"] = True
        req["layers"] = list(LAYER_IDS)
    res = route_pair(board, req)
    preview = str(out_path.with_suffix(".svg"))
    plan = plan_from_result(board, req, board.sha256, sha256_file(req_path), res, preview)
    detail = detail_from_result(board, req, res, plan)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    detail_path = out_path.with_name(out_path.stem + ".detail.json")
    detail_path.write_text(json.dumps(detail, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    render_svg(board, detail, Path(preview))
    if res.status == "pass":
        verify_obj = dict(detail, boardSha256=board.sha256,
                          requestSha256=sha256_file(req_path))
        chk = verify_plan(board, req, verify_obj, board.sha256, sha256_file(req_path))
        print(f"SOLVE pass net={req['net']} length={res.length_mil:.4f}mil "
              f"bends={res.bends} states={res.states} vias={len(res.vias)} "
              f"layers={res.layers} independent_check={chk['status']}")
        return 0 if chk["status"] == "pass" else 2
    print(f"SOLVE {res.status} net={req['net']} reason={res.reason} states={res.states}")
    return 1


def cmd_check(args) -> int:
    board_path, req_path, plan_path = Path(args.board), Path(args.from_file), Path(args.plan)
    board = Board(json.loads(board_path.read_text(encoding="utf-8")), sha256_file(board_path))
    req = json.loads(req_path.read_text(encoding="utf-8"))
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    # 自研 *.detail.json 不含 hash 字段，由当前 board/request 原始字节补齐
    plan.setdefault("boardSha256", sha256_file(board_path))
    plan.setdefault("requestSha256", sha256_file(req_path))
    result = verify_plan(board, req, plan, sha256_file(board_path),
                         sha256_file(req_path), sha256_file(plan_path))
    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"CHECK {result['status']} errors={result['errors']}")
    return 0 if result["status"] == "pass" else 1


def cmd_batch(args) -> int:
    """按策略顺序多网求解，含真实冲突归因、rip-up 与优先级重排重解。"""
    board_path, strat_path = Path(args.board), Path(args.strategy)
    board = Board(json.loads(board_path.read_text(encoding="utf-8")), sha256_file(board_path))
    strat = json.loads(strat_path.read_text(encoding="utf-8"))
    requests = strat.get("solve_requests", [])
    allow_vias = bool(args.allow_vias)
    prio_rank = {"P0": 0, "P1": 1, "P2": 2}
    order = {r["request_id"]: i for i, r in enumerate(requests)}
    prio = {r["request_id"]: prio_rank.get(r.get("priority", "P2"), 2) for r in requests}
    rounds_log: list[dict] = []
    rip_up_events: list[dict] = []
    results: dict[str, dict] = {}
    pending = list(requests)
    converged = False
    seen_signatures: set[tuple] = set()
    loop_detected = False
    for round_no in range(1, int(args.max_rounds) + 1):
        failed = []
        attempted, succeeded = [], []
        for r in pending:
            rid = r["request_id"]
            attempted.append(rid)
            req = dict(r["args"])
            if allow_vias and "allowVias" not in req:
                req["allowVias"] = True
                req["layers"] = list(LAYER_IDS)
            owner = "solver:" + rid
            res = route_pair(board, req)
            if res.status == "pass":
                locked = bool(r.get("lock_after_write", False))
                board.add_route(req["net"], res.segments, res.vias, owner, locked=locked)
                results[rid] = {
                    "net": req["net"], "status": "pass", "lengthMil": round(res.length_mil, 6),
                    "bends": res.bends, "vias": len(res.vias), "states": res.states,
                    "layers": res.layers, "priority": r.get("priority", "P2"),
                    "locked": locked, "round": round_no,
                    "geometry": {
                        "segments": [[lyr, [a[0], a[1]], [b[0], b[1]], w]
                                     for lyr, a, b, w in res.segments],
                        "vias": [[p[0], p[1]] for p in res.vias],
                        "request": req,
                    },
                }
                succeeded.append(rid)
            else:
                failed.append((r, res.reason))
        # 冲突归因：低优先级已布网抢占通道是失败的可疑对手（不吐坐标，仅留网与请求 ID）
        failed_detail = []
        for r, why in failed:
            blockers = [{"request": rid, "net": info["net"], "priority": info["priority"]}
                        for rid, info in results.items()
                        if prio[rid] > prio[r["request_id"]] and not info["locked"]]
            failed_detail.append({"request": r["request_id"], "net": r["args"]["net"],
                                  "priority": r.get("priority", "P2"), "reason": why,
                                  "suspected_blockers": blockers})
        rounds_log.append({"round": round_no, "attempted": attempted,
                           "succeeded": succeeded, "failed": failed_detail, "rip_up": None})
        if not failed:
            converged = True
            break
        signature = (tuple(sorted(succeeded)), tuple(sorted(r["request_id"] for r, _ in failed)))
        if signature in seen_signatures:
            loop_detected = True
            break
        seen_signatures.add(signature)
        # rip-up：按优先级逆序（P2→P1）拆未锁定网；P0 与已锁定网绝不拆
        to_rip = [rid for rid in reversed(list(results.keys()))
                  if prio[rid] > 0 and not results[rid]["locked"]]
        if not to_rip:
            break
        removed = []
        for rid in to_rip:
            n = board.remove_route("solver:" + rid)
            removed.append({"request": rid, "net": results[rid]["net"],
                            "removed_obstacles": n, "priority": results[rid]["priority"]})
            results.pop(rid, None)
        event = {"round": round_no, "trigger": [f["request"] for f in failed_detail],
                 "ripped": removed,
                 "policy": "按优先级逆序拆未锁定网；P0 与 locked 网豁免；被拆网重新入队并按 P0 优先重排"}
        rip_up_events.append(event)
        rounds_log[-1]["rip_up"] = event
        # 关键：被 rip-up 的网必须重入 pending，否则无法收敛
        replay = [r["request_id"] for r, _ in failed] + to_rip
        pending = [r for r in requests if r["request_id"] in set(replay)]
        pending.sort(key=lambda r: (prio[r["request_id"]], order[r["request_id"]]))
    out = {
        "board": str(board_path), "strategy": str(strat_path),
        "boardSha256": board.sha256, "allow_vias": allow_vias,
        "max_rounds": args.max_rounds, "rounds": rounds_log,
        "rip_up_events": rip_up_events, "results": results,
        "converged": converged, "all_pass": converged and len(results) == len(requests),
        "loop_detected": loop_detected,
        "human_intervention": (["重复轮次无新进展，停止迭代并输出人工介入清单"] if loop_detected
                               else (["已达到 max_rounds 仍未收敛，输出人工介入清单"]
                                     if not converged else [])),
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"BATCH all_pass={out['all_pass']} routed={len(results)}/{len(requests)} "
          f"rounds={len(rounds_log)} rip_up_events={len(rip_up_events)}")
    return 0 if out["all_pass"] else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="自研约束感知确定性布线求解器")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("solve")
    p.add_argument("--board", required=True)
    p.add_argument("--from", dest="from_file", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--allow-vias", action="store_true", help="启用双层换孔（超出官方单层零过孔范围）")
    p.set_defaults(func=cmd_solve)
    p = sub.add_parser("check")
    p.add_argument("--board", required=True)
    p.add_argument("--from", dest="from_file", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--out")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("batch")
    p.add_argument("--board", required=True)
    p.add_argument("--strategy", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--allow-vias", action="store_true")
    p.add_argument("--max-rounds", type=int, default=4)
    p.set_defaults(func=cmd_batch)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
