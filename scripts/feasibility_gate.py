#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Layout-agnostic feasibility gate: can the requested PCB be laid out and routed?

Inputs (all offline, no EasyEDA client required):
  --board         a `pcb dump` / board.json / netlist fixture with outline,
                  components[].bbox, components[].pads and copperLayers
  --requirements  optional user spec: outline size, fixed holes / locked refs,
                  DRC rules, max layers, impedance targets, edge windows
                  (can also be derived from cases/*/constraints.json)

The gate deliberately separates layout-agnostic checks (part can physically fit,
fixed holes are valid, routing capacity, impedance stackup) from diagnostics of
the current placement, so a user-supplied *new* outline does not get falsely
blocked by old component coordinates.

Routing capacity is an explicit, conservative heuristic (Euclidean MST per net
x track pitch vs. free copper area x utilization); it is a go/no-go screening
estimate, NOT a claim of exact routability -- always confirm with the autorouter.

Impedance reachability uses the official JLC SI9000 inverse-width truth values
measured on 2026-12-28 (see output/gates/gate1/fast_inverse_results.json in the
experiment workspace); unmeasured combinations are flagged for online SI9000.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Official SI9000 truth table (measured, back-substituted error <= 0.005 ohm)
# key = (stackup, mode, target_ohm, struct_type)
# value = required top trace width W1 in mil
# ---------------------------------------------------------------------------
SI9000_WIDTH_MIL = {
    ("JLC04161H-3313A", "single", 50, "CoatedMicrostrip1B"): 14.37,
    ("JLC04161H-3313A", "diff", 90, "DiffEdgeCoupledCoatedMicrostrip1B"): 9.16,
    ("JLC04161H-7628B", "single", 50, "CoatedMicrostrip1B"): 39.67,
    ("JLC04161H-7628B", "single", 50, "SurfaceCoplanarWaveguideWithLowerGnd1B"): 17.83,
    ("JLC04161H-7628B", "diff", 90, "DiffSurfaceCoplanarWaveguideWithLowerGnd1B"): 18.20,
}

# The two verified stackup geometries (mil) for coplanar fallback advice
STACKUP_H1_MIL = {"JLC04161H-3313A": 8.126, "JLC04161H-7628B": 21.748}

POWER_NETS = {"GND", "3V3", "+5V", "UVCC", "VCC", "VIN", "VOUT", "5V", "3.3V", "VBUS"}
DEFAULT_RULES = {
    "clearanceMil": 6.0,
    "trackWidthMil": 10.0,
    "trackWidthMinMil": 5.0,
    "powerWidthMil": 20.0,
    "viaDrillMil": 12.0,
    "viaDiameterMil": 24.0,
    "copperToEdgeMil": 10.0,
}


def _num(v, default=None):
    try:
        if v is None:
            return default
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def polygon_area(points):
    """Shoelace area in mil^2 (absolute)."""
    pts = [(float(p[0]), float(p[1])) for p in points]
    if len(pts) < 3:
        return 0.0
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def polygon_bbox(points):
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return {"minX": min(xs), "minY": min(ys), "maxX": max(xs), "maxY": max(ys)}


def dist_point_to_segment(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def dist_point_to_polygon(px, py, points):
    """Signed-ish distance: positive inside convex/simple polygon, negative outside."""
    if not points:
        return -1e9
    dmin = min(dist_point_to_segment(px, py, points[i][0], points[i][1],
                                     points[(i + 1) % len(points)][0], points[(i + 1) % len(points)][1])
               for i in range(len(points)))
    # ray casting
    inside = False
    n = len(points)
    j = n - 1
    for i in range(n):
        xi, yi = float(points[i][0]), float(points[i][1])
        xj, yj = float(points[j][0]), float(points[j][1])
        if ((yi > py) != (yj > py)) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return dmin if inside else -dmin


def rect_gap(a, b):
    """Edge-to-edge gap between two axis-aligned bboxes; negative means overlap."""
    gx = max(a["minX"] - b["maxX"], b["minX"] - a["maxX"])
    gy = max(a["minY"] - b["maxY"], b["minY"] - a["maxY"])
    if gx >= 0 and gy >= 0:
        return math.hypot(gx, gy)
    return max(gx, gy)


def _bbox_of(comp):
    bb = comp.get("bbox")
    if isinstance(bb, dict) and all(_num(bb.get(k)) is not None for k in ("minX", "minY", "maxX", "maxY")):
        return {k: float(bb[k]) for k in ("minX", "minY", "maxX", "maxY")}
    x, y = _num(comp.get("x")), _num(comp.get("y"))
    if x is None or y is None:
        return None
    pads = comp.get("pads") or []
    if not pads:
        return {"minX": x, "minY": y, "maxX": x, "maxY": y}
    return {
        "minX": min(float(p["x"]) - float(p.get("width", 0)) / 2 for p in pads),
        "minY": min(float(p["y"]) - float(p.get("height", 0)) / 2 for p in pads),
        "maxX": max(float(p["x"]) + float(p.get("width", 0)) / 2 for p in pads),
        "maxY": max(float(p["y"]) + float(p.get("height", 0)) / 2 for p in pads),
    }


def _mst_length(points):
    """Euclidean MST length for a net's pad coordinates."""
    n = len(points)
    if n < 2:
        return 0.0
    used = [False] * n
    dist = [float("inf")] * n
    dist[0] = 0.0
    total = 0.0
    for _ in range(n):
        u = -1
        for i in range(n):
            if not used[i] and (u < 0 or dist[i] < dist[u]):
                u = i
        used[u] = True
        total += dist[u]
        for v in range(n):
            if not used[v]:
                d = math.hypot(points[u][0] - points[v][0], points[u][1] - points[v][1])
                if d < dist[v]:
                    dist[v] = d
    return total


def _check(results, cid, category, status, value, limit, message, suggestion=""):
    results.append({
        "id": cid,
        "category": category,
        "status": status,
        "blocking": status == "block",
        "value": value,
        "limit": limit,
        "message": message,
        "suggestion": suggestion,
    })


def evaluate(board, requirements=None, constraints=None):
    """Run all feasibility checks. Returns a structured JSON-serializable report."""
    req = requirements or {}
    con = constraints or {}
    results = []
    comps = board.get("components") or []
    rules = dict(DEFAULT_RULES)
    rules.update({k: v for k, v in (board.get("rules") or {}).items() if k in DEFAULT_RULES})
    rules.update({k.replace("_mil", "Mil"): v for k, v in req.items() if k.replace("_mil", "Mil") in DEFAULT_RULES})

    clearance = max(0.0, _num(req.get("clearance_mil"), _num(rules["clearanceMil"], 6.0)))
    track_w = max(0.0, _num(req.get("track_width_mil"), _num(rules["trackWidthMil"], 10.0)))
    min_w = max(0.0, _num(req.get("track_width_min_mil"), _num(rules["trackWidthMinMil"], 5.0)))
    max_w = _num(req.get("track_width_max_mil"))
    copper_edge = max(0.0, _num(req.get("copper_to_edge_mil"), _num(rules["copperToEdgeMil"], 10.0)))
    margin = max(copper_edge, _num(req.get("board_margin_mil"), copper_edge))
    min_gap = max(0.0, _num(req.get("min_gap_mil"), clearance))
    layers = int(_num(board.get("copperLayers"), 2))
    layers_max = int(_num(req.get("layers_max"), layers))
    layers_min = int(_num(req.get("layers_min"), 1))

    # ---- 1. Outline (user requirement overrides the snapshot outline) ----
    outline = req.get("outline") or board.get("outline") or {}
    w_req, h_req = _num(req.get("board_width_mil")), _num(req.get("board_height_mil"))
    points = (req.get("outline") or {}).get("points")
    if isinstance(points, list) and len(points) >= 3:
        poly = [(float(p[0]), float(p[1])) for p in points]
    elif w_req and h_req:
        poly = [(0.0, 0.0), (0.0, h_req), (w_req, h_req), (w_req, 0.0)]
    else:
        points = outline.get("points")
        if isinstance(points, list) and len(points) >= 3:
            poly = [(float(p[0]), float(p[1])) for p in points]
        else:
            bb = outline.get("bbox") or {}
            x0, y0 = _num(bb.get("minX"), 0.0), _num(bb.get("minY"), 0.0)
            x1, y1 = _num(bb.get("maxX")), _num(bb.get("maxY"))
            poly = [(x0, y0), (x0, y1), (x1, y1), (x1, y0)] if x1 and y1 else []
    area = polygon_area(poly)
    ob = polygon_bbox(poly) if poly else {"minX": 0, "minY": 0, "maxX": 0, "maxY": 0}
    bw, bh = ob["maxX"] - ob["minX"], ob["maxY"] - ob["minY"]
    _check(results, "outline_valid", "board", "pass" if area > 0 else "block",
           round(area, 2), ">0", "板框多边形有效" if area > 0 else "板框缺失或退化",
           "" if area > 0 else "先提供有效板框尺寸或多边形")
    if area <= 0:
        return _finalize(results, {}, board, req, {}, layers, layers_max)

    # ---- 2. Component area density & individual fit (layout-agnostic) ----
    bboxes = {}
    pad_area = 0.0
    for c in comps:
        des = c.get("designator") or c.get("id") or "?"
        bb = _bbox_of(c)
        if bb:
            bboxes[des] = bb
        for p in c.get("pads") or []:
            pad_area += abs(_num(p.get("width"), 0.0) * _num(p.get("height"), 0.0))
    comp_area = sum((b["maxX"] - b["minX"]) * (b["maxY"] - b["minY"]) for b in bboxes.values())
    density = comp_area / area
    max_density = _num(req.get("max_component_area_ratio"), 0.75)
    warn_density = _num(req.get("warn_component_area_ratio"), 0.55)
    if density > max_density:
        dstatus = "block"
        dmsg = f"元件包围盒总面积占板框 {density:.1%}，超过硬上限 {max_density:.0%}"
        dsug = f"至少扩大板框面积至 {comp_area / max_density:.0f} mil^2，或改用更小封装/减少器件"
    elif density > warn_density:
        dstatus = "warn"
        dmsg = f"元件占用率 {density:.1%}，超过舒适上限 {warn_density:.0%}"
        dsug = "布局与布线会拥挤，建议预留更多板边或改用 4 层板"
    else:
        dstatus = "pass"
        dmsg = f"元件占用率 {density:.1%}，在 {warn_density:.0%} 舒适线内"
        dsug = ""
    _check(results, "component_area_density", "assembly", dstatus,
           round(density, 4), round(max_density, 4), dmsg, dsug)

    # A part can fit unrotated or rotated 90 deg, including margin on all sides
    too_big = []
    for des, bb in bboxes.items():
        pw, ph = bb["maxX"] - bb["minX"], bb["maxY"] - bb["minY"]
        ok = (pw + 2 * margin <= bw and ph + 2 * margin <= bh) or \
             (ph + 2 * margin <= bw and pw + 2 * margin <= bh)
        if not ok:
            too_big.append({"ref": des, "w_mil": round(pw, 1), "h_mil": round(ph, 1)})
    _check(results, "component_fit", "assembly", "block" if too_big else "pass",
           len(too_big), 0,
           f"{len(too_big)} 个器件即使旋转 90° 也放不进板框（含 {margin:.1f} mil 板边裕量）" if too_big
           else f"全部 {len(bboxes)} 个器件在 0°/90° 下可放入板框",
           "扩大板框或换更小封装: " + ", ".join(x["ref"] for x in too_big[:8]) if too_big else "")

    # ---- 3. Fixed holes / locked component positions ----
    locked_refs = set(req.get("locked_refs") or (con.get("layoutOptions") or {}).get("lockedRefs") or [])
    fixed_holes = req.get("fixed_holes") or []
    # also accept designator -> {x, y, diameter_mil}
    if isinstance(fixed_holes, dict):
        fixed_holes = [dict(v, designator=k) for k, v in fixed_holes.items()]
    holes = []
    for h in fixed_holes:
        des = h.get("designator") or h.get("ref")
        x, y = _num(h.get("x")), _num(h.get("y"))
        if x is None or y is None and des in bboxes:
            bb = bboxes.get(des) or {}
            x, y = (bb.get("minX", 0) + bb.get("maxX", 0)) / 2, (bb.get("minY", 0) + bb.get("maxY", 0)) / 2
        dia = _num(h.get("diameter_mil"))
        if dia is None and des:
            cb = bboxes.get(des)
            if cb:
                dia = min(cb["maxX"] - cb["minX"], cb["maxY"] - cb["minY"])
        dia = dia or 100.0
        if x is not None and y is not None:
            holes.append({"designator": des or "HOLE", "x": float(x), "y": float(y), "diameter_mil": float(dia)})
    locked_refs.update(h["designator"] for h in holes if h["designator"] in bboxes)

    hole_edge_bad = []
    for h in holes:
        d = dist_point_to_polygon(h["x"], h["y"], poly)
        if d - h["diameter_mil"] / 2 < copper_edge - 1e-6:
            hole_edge_bad.append({"ref": h["designator"], "edge_dist_mil": round(d - h["diameter_mil"] / 2, 2)})
    hole_edge_min = min((dist_point_to_polygon(h["x"], h["y"], poly) - h["diameter_mil"] / 2 for h in holes), default=None)
    _check(results, "fixed_hole_edge_clearance", "fixed_holes",
           "block" if hole_edge_bad else "pass",
           round(hole_edge_min, 2) if hole_edge_min is not None else "n/a",
           round(copper_edge, 2),
           f"{len(hole_edge_bad)} 个指定孔位铜皮距板边不足" if hole_edge_bad
           else (f"{len(holes)} 个指定孔位距板边均 >= {copper_edge:.1f} mil" if holes else "无指定孔位"),
           "内移孔位或外扩板框: " + ", ".join(x["ref"] for x in hole_edge_bad) if hole_edge_bad else "")

    hole_pair_bad = []
    hole_pair_min = None
    for i in range(len(holes)):
        for j in range(i + 1, len(holes)):
            a, b = holes[i], holes[j]
            gap = math.hypot(a["x"] - b["x"], a["y"] - b["y"]) - (a["diameter_mil"] + b["diameter_mil"]) / 2
            hole_pair_min = gap if hole_pair_min is None else min(hole_pair_min, gap)
            if gap < min_gap - 1e-6:
                hole_pair_bad.append({"a": a["designator"], "b": b["designator"], "gap_mil": round(gap, 2)})
    _check(results, "fixed_hole_spacing", "fixed_holes",
           "block" if hole_pair_bad else "pass",
           round(hole_pair_min, 2) if hole_pair_min is not None else "n/a",
           round(min_gap, 2),
           f"{len(hole_pair_bad)} 对指定孔位净距不足" if hole_pair_bad
           else (f"指定孔位两两净距均 >= {min_gap:.1f} mil" if len(holes) > 1 else "无需孔间距校验"),
           "拉开孔位间距或减小孔径: " + ", ".join(f"{x['a']}-{x['b']}" for x in hole_pair_bad) if hole_pair_bad else "")

    hole_vs_locked_bad = []
    hole_vs_locked_min = None
    for h in holes:
        for des in locked_refs:
            if des == h["designator"] or des not in bboxes:
                continue
            bb = bboxes[des]
            cx = min(max(h["x"], bb["minX"]), bb["maxX"])
            cy = min(max(h["y"], bb["minY"]), bb["maxY"])
            gap = math.hypot(h["x"] - cx, h["y"] - cy) - h["diameter_mil"] / 2
            hole_vs_locked_min = gap if hole_vs_locked_min is None else min(hole_vs_locked_min, gap)
            if gap < min_gap - 1e-6:
                hole_vs_locked_bad.append({"hole": h["designator"], "locked": des, "gap_mil": round(gap, 2)})
    _check(results, "fixed_hole_vs_locked_parts", "fixed_holes",
           "block" if hole_vs_locked_bad else "pass",
           round(hole_vs_locked_min, 2) if hole_vs_locked_min is not None else "n/a",
           round(min_gap, 2),
           f"{len(hole_vs_locked_bad)} 处指定孔位与锁定器件冲突" if hole_vs_locked_bad
           else "指定孔位与锁定器件无冲突",
           "移动孔位或解除器件锁定" if hole_vs_locked_bad else "")

    # ---- 4. board_edge hard constraint windows (from constraints.json or req) ----
    edge_cons = list(req.get("edge_constraints") or [])
    for c in (con.get("constraints") or []):
        lay = c.get("layout") or {}
        if lay.get("type") == "board_edge" and c.get("priority") in ("hard", "P0", "P1", 3, 1.0, 1.5):
            edge_cons.append({
                "refs": lay.get("refs") or [],
                "edge": lay.get("edge"),
                "min_distance_mil": lay.get("min_distance_mil"),
                "max_distance_mil": lay.get("max_distance_mil"),
                "id": c.get("id"),
            })
    edge_bad = []
    edge_checked = 0
    for ec in edge_cons:
        lo, hi = _num(ec.get("min_distance_mil")), _num(ec.get("max_distance_mil"))
        if lo is None or hi is None or hi < lo:
            continue
        edge = ec.get("edge")
        span = {"left": bw, "right": bw, "top": bh, "bottom": bh}.get(edge, 0.0)
        for des in ec.get("refs") or []:
            if des == "*" or des not in bboxes:
                continue
            edge_checked += 1
            bb = bboxes[des]
            need = (bb["maxX"] - bb["minX"]) if edge in ("left", "right") else (bb["maxY"] - bb["minY"])
            # board_edge measures the nearest-side distance to the named edge
            # (may be negative when an overhanging connector is allowed).
            # Window is feasible iff it intersects the reachable distance range.
            max_d = span - margin if lo < 0 else span - need - margin
            lo_eff, hi_eff = max(lo, margin if lo >= 0 else lo), min(hi, max_d)
            if hi_eff < lo_eff:
                edge_bad.append({"id": ec.get("id"), "ref": des, "edge": edge,
                                 "window_mil": [lo, hi], "reachable_mil": [round(lo_eff, 1), round(hi_eff, 1)]})
    _check(results, "edge_constraint_window", "fixed_holes",
           "block" if edge_bad else "pass", len(edge_bad), 0,
           f"{len(edge_bad)} 个板边硬约束窗口与板内可达区间无交集" if edge_bad
           else (f"{edge_checked} 条板边硬约束窗口可达" if edge_checked else "无板边硬约束"),
           "放宽板边距离窗口或换更小封装" if edge_bad else "")

    # ---- 5. Routing capacity (MST track-area heuristic) ----
    net_pads = {}
    for c in comps:
        for p in c.get("pads") or []:
            n = p.get("net")
            if not n or n.startswith("$"):
                continue
            x, y = _num(p.get("x")), _num(p.get("y"))
            if x is not None and y is not None:
                net_pads.setdefault(n, []).append((x, y))
    sig_nets = {n: pts for n, pts in net_pads.items() if n.upper() not in POWER_NETS}
    pwr_nets = {n: pts for n, pts in net_pads.items() if n.upper() in POWER_NETS}
    # if no coordinates available (pure schematic netlist), approximate by fanout
    mst_sig = sum(_mst_length(pts) for pts in sig_nets.values())
    if mst_sig == 0 and sig_nets:
        mst_sig = sum(max(0.0, len(pts) - 1) * 0.6 * math.hypot(bw, bh) / 3.0 for pts in sig_nets.values())
    pitch = track_w + clearance
    free_area = max(0.0, area - comp_area)
    utilization = _num(req.get("routing_utilization"), 0.22)
    capacity_per_layer = free_area * utilization
    track_area_need = mst_sig * pitch
    needed_layers = max(1, int(math.ceil(track_area_need / capacity_per_layer))) if capacity_per_layer > 0 else 99
    # Only reserve dedicated inner planes when explicitly requested (e.g. 4-layer
    # stackup); 2-layer boards route power on signal layers + copper pours.
    plane_layers = int(_num(req.get("reserved_plane_layers"), 0))
    total_needed = needed_layers + plane_layers
    capacity_ok = total_needed <= layers_max and needed_layers <= layers
    _check(results, "routing_capacity", "routing",
           "block" if not capacity_ok else ("warn" if total_needed == layers_max else "pass"),
           {"signal_layers_needed": needed_layers, "total_layers_needed": total_needed,
            "available_layers": layers, "layers_max": layers_max,
            "mst_signal_length_mil": round(mst_sig, 1),
            "track_area_need_mil2": round(track_area_need, 1),
            "capacity_per_layer_mil2": round(capacity_per_layer, 1)},
           {"layers_max": layers_max, "utilization": utilization},
           (f"估算需 {total_needed} 层（信号 {needed_layers} + 平面 {plane_layers}），"
            f"超过允许 {layers_max} 层" if not capacity_ok else
            f"估算需 {total_needed} 层，在允许 {layers_max} 层内（MST 启发式，需布线器复核）"),
           "增加层数 / 放宽板框 / 减小线宽线距" if not capacity_ok else "")

    # ---- 6. Impedance stackup reachability (official SI9000 truth values) ----
    imp_targets = req.get("impedance_targets") or []
    imp_notes = []
    online_required = []
    imp_bad = []
    for t in imp_targets:
        stack = t.get("stackup") or "JLC04161H-3313A"
        mode = t.get("mode") or "single"
        ohm = int(round(_num(t.get("target_ohm"), 50)))
        struct = t.get("struct_type")
        key_candidates = [(stack, mode, ohm, struct)] if struct else [
            k for k in SI9000_WIDTH_MIL if k[0] == stack and k[1] == mode and k[2] == ohm]
        hit = next((k for k in key_candidates if k in SI9000_WIDTH_MIL), None)
        if not hit:
            online_required.append({"net": t.get("net"), "stackup": stack, "mode": mode, "target_ohm": ohm})
            continue
        w_need = SI9000_WIDTH_MIL[hit]
        lo_ok = min_w <= w_need
        hi_ok = max_w is None or w_need <= max_w
        imp_notes.append({
            "net": t.get("net"), "stackup": stack, "mode": mode, "target_ohm": ohm,
            "struct_type": hit[3], "required_width_mil": w_need,
            "within_width_rules": lo_ok and hi_ok,
        })
        if not (lo_ok and hi_ok):
            imp_bad.append({"net": t.get("net"), "required_width_mil": w_need,
                            "min_w_mil": min_w, "max_w_mil": max_w})
    _check(results, "impedance_reachability", "impedance",
           "block" if imp_bad else ("warn" if online_required else "pass"),
           {"measured": imp_notes, "requires_online_si9000": online_required},
           {"min_width_mil": min_w, "max_width_mil": max_w},
           (f"{len(imp_bad)} 个阻抗目标所需线宽超出规则允许范围" if imp_bad else
            (f"{len(online_required)} 个阻抗组合未经 SI9000 实测，须在线反算" if online_required else
             (f"{len(imp_notes)} 个阻抗目标在线宽规则内可达" if imp_notes else "未指定阻抗目标"))),
           ("7628 叠构 50Ω 普通微带需 39.67mil；改共面带下地 D1=4mil 可降到 17.83mil，"
            "或改用 3313 叠构（14.37mil）" if imp_bad else
            "调用官方 SI9000 在线反算后再写入规则" if online_required else ""))

    # ---- 7. Diagnostics only: current placement (never blocks a new outline) ----
    pasted_out = []
    for des, bb in bboxes.items():
        corners = [(bb["minX"], bb["minY"]), (bb["minX"], bb["maxY"]),
                   (bb["maxX"], bb["minY"]), (bb["maxX"], bb["maxY"])]
        if any(dist_point_to_polygon(x, y, poly) < copper_edge for x, y in corners):
            pasted_out.append(des)
    overlaps = []
    bbl = list(bboxes.items())
    for i in range(len(bbl)):
        for j in range(i + 1, len(bbl)):
            if rect_gap(bbl[i][1], bbl[j][1]) < -min_gap:
                overlaps.append([bbl[i][0], bbl[j][0]])
    diagnostics = {
        "current_placement_out_of_board": pasted_out,
        "current_placement_overlaps": overlaps[:20],
        "note": "仅反映输入快照的旧坐标，不阻断新板框可行性判定；布局优化器会重排可移动器件。",
    }

    summary = {
        "outline_bbox": {k: round(v, 2) for k, v in ob.items()},
        "outline_width_mil": round(bw, 2),
        "outline_height_mil": round(bh, 2),
        "outline_area_mil2": round(area, 2),
        "components": len(comps),
        "pads": sum(len(c.get("pads") or []) for c in comps),
        "signal_nets": len(sig_nets),
        "power_nets": len(pwr_nets),
        "component_bbox_area_mil2": round(comp_area, 2),
        "pad_area_mil2": round(pad_area, 2),
        "component_area_ratio": round(density, 4),
        "fixed_holes": len(holes),
        "locked_refs": sorted(locked_refs),
        "edge_constraints": len(edge_cons),
        "copper_layers": layers,
        "layers_max": layers_max,
        "estimated_signal_layers": needed_layers,
        "estimated_total_layers": total_needed,
    }
    return _finalize(results, summary, board, req, diagnostics, layers, layers_max)


def _finalize(results, summary, board, req, diagnostics, layers, layers_max):
    blocks = [r for r in results if r["blocking"]]
    warns = [r for r in results if r["status"] == "warn"]
    if not blocks:
        verdict = "feasible_with_warnings" if warns else "feasible"
        reason = "可行性评估通过" if not warns else f"可行但有 {len(warns)} 项需关注"
    else:
        cats = {r["category"] for r in blocks}
        ids = {r["id"] for r in blocks}
        if "fixed_holes" in cats:
            verdict = "need_hole_or_outline_change"
            reason = "指定孔位或板边约束窗口冲突，需调整孔位/板框/锁定器件"
        elif "impedance" in cats:
            verdict = "need_stackup_or_coplanar_change"
            reason = "阻抗目标在当前叠构与线宽规则下不可达，需改叠构或共面地"
        elif "component_fit" in ids or ("assembly" in cats and "component_area_density" in ids):
            verdict = "need_smaller_parts"
            reason = "器件封装过大或密度超限，需缩小封装/减少器件/扩大板框"
        elif "routing" in cats:
            verdict = "needs_more_layers"
            reason = "估算布线层数超过允许层数，需加层、扩板或放宽线宽线距"
        else:
            verdict = "infeasible"
            reason = f"存在 {len(blocks)} 项硬阻断"
    suggestions = [r["suggestion"] for r in blocks + warns if r.get("suggestion")]
    return {
        "schemaVersion": "1.0",
        "tool": "feasibility_gate",
        "verdict": verdict,
        "reason": reason,
        "can_auto_layout_and_route": verdict in ("feasible", "feasible_with_warnings"),
        "blocking_count": len(blocks),
        "warning_count": len(warns),
        "checks": results,
        "summary": summary,
        "diagnostics": diagnostics,
        "suggestions": suggestions,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="PCB layout/routing feasibility gate (offline)")
    ap.add_argument("--board", required=True, help="board dump / board.json / netlist fixture")
    ap.add_argument("--requirements", help="optional user requirements JSON")
    ap.add_argument("--constraints", help="optional constraints.json (board_edge hints)")
    ap.add_argument("--out", help="write JSON report to this path")
    ap.add_argument("--strict", action="store_true", help="exit 2 if not auto-layoutable")
    a = ap.parse_args(argv)
    board = json.loads(Path(a.board).read_text(encoding="utf-8"))
    req = json.loads(Path(a.requirements).read_text(encoding="utf-8")) if a.requirements else {}
    con = json.loads(Path(a.constraints).read_text(encoding="utf-8")) if a.constraints else {}
    report = evaluate(board, req, con)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if a.out:
        p = Path(a.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    print(f"[feasibility] {report['verdict']}: {report['reason']} "
          f"(blocks={report['blocking_count']}, warns={report['warning_count']})", file=sys.stderr)
    if a.strict and not report["can_auto_layout_and_route"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
