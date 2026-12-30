#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞线交叉与密集扇出可视化热区。

读 layout_opt.py 产出的 placement JSON（含 wiring.cross_points / wiring.dense_fanout_refs
与 board 几何），叠加器件轮廓与板框，输出 SVG 热区图：红色圆点 = 飞线交叉位置，
橙/黄色渐变 = 密集扇出器件，帮助定位「飞线交叉混乱」的具体位置与来源器件。

用法：
  python scripts/wiring_heatmap.py --placement <placement.json> --board <board.json> --out heatmap.svg
"""
import argparse
import json
import math
from pathlib import Path


def load_board(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    comps = {}
    for c in d.get("components", []):
        comps[c["designator"]] = c
    outline = d.get("outline", {})
    return comps, outline


def resolve_component_positions(placement, comps):
    """返回 ref -> (x, y, rotation)，优先取 finalPositions/finalAngles，回退 placements。"""
    fp = placement.get("finalPositions", {})
    fa = placement.get("finalAngles", {})
    pos = {}
    for ref, c in comps.items():
        x, y = c.get("x", 0), c.get("y", 0)
        rot = c.get("rotation", 0)
        if ref in fp:
            x, y = fp[ref][0], fp[ref][1]
        if ref in fa:
            rot = fa[ref]
        pos[ref] = (x, y, rot)
    return pos


def comp_bbox(ref, c, pos):
    x, y, rot = pos[ref]
    # 器件包围盒近似：取焊盘包围盒（若无焊盘则用 c 的 bbox）
    if c.get("pads"):
        xs = [p["x"] - p.get("width", 0) / 2 for p in c["pads"]] + \
             [p["x"] + p.get("width", 0) / 2 for p in c["pads"]]
        ys = [p["y"] - p.get("height", 0) / 2 for p in c["pads"]] + \
             [p["y"] + p.get("height", 0) / 2 for p in c["pads"]]
        # 焊盘是绝对坐标（board dump），此处仅作参考；若器件被移动，需按 delta 平移
        dx = x - c.get("x", 0)
        dy = y - c.get("y", 0)
        xs = [v + dx for v in xs]
        ys = [v + dy for v in ys]
        return (min(xs), min(ys), max(xs), max(ys))
    b = c.get("bbox", {})
    return (b.get("minX", x), b.get("minY", y), b.get("maxX", x), b.get("maxY", y))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--placement", required=True)
    ap.add_argument("--board", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    placement = json.loads(Path(args.placement).read_text(encoding="utf-8"))
    comps, outline = load_board(args.board)
    pos = resolve_component_positions(placement, comps)

    wiring = placement.get("wiring") or {}
    cross_points = wiring.get("cross_points", [])
    dense = wiring.get("dense_fanout_refs", [])

    # 板框 bbox
    bb = outline.get("bbox") or {}
    all_x = [v[0] for v in pos.values()] + [bb.get("minX", 0), bb.get("maxX", 0)]
    all_y = [v[1] for v in pos.values()] + [bb.get("minY", 0), bb.get("maxY", 0)]
    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    pad = 50
    W = 1400
    scale = min((W - 2 * pad) / max((max_x - min_x), 1), 1.0)
    H = int((max_y - min_y) * scale) + 2 * pad

    def tx(x):
        return pad + (x - min_x) * scale

    def ty(y):
        return pad + (y - min_y) * scale

    # 密集扇出热度：fanout 归一化到 0..1
    max_fan = max((d["fanout"] for d in dense), default=1)

    parts = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" font-family="system-ui,sans-serif">')
    parts.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="#111827"/>')

    # 板框
    if bb:
        parts.append(f'<rect x="{tx(bb["minX"])}" y="{ty(bb["minY"])}" '
                     f'width="{(bb["maxX"]-bb["minX"])*scale}" height="{(bb["maxY"]-bb["minY"])*scale}" '
                     f'fill="#1f2937" stroke="#4b5563" stroke-width="1"/>')

    # 器件（密集扇出按热度着色）
    hot = {d["ref"]: d["fanout"] for d in dense}
    for ref, c in comps.items():
        b = comp_bbox(ref, c, pos)
        x0, y0, x1, y1 = b
        w = (x1 - x0) * scale
        h = (y1 - y0) * scale
        if w <= 0 or h <= 0:
            continue
        if ref in hot:
            t = hot[ref] / max_fan  # 0..1
            fill = f"hsl({int(20 - 20 * t)}, 90%, {int(45 + 15 * t)}%)"
        else:
            fill = "#374151"
        parts.append(f'<rect x="{tx(x0)}" y="{ty(y0)}" width="{w:.1f}" height="{h:.1f}" '
                     f'fill="{fill}" stroke="#6b7280" stroke-width="0.5"/>')
        if w > 18 and h > 10:
            parts.append(f'<text x="{tx(x0)}" y="{ty(y0)+h/2+3}" font-size="9" fill="#e5e7eb">{ref}</text>')

    # 交叉点（红色圆点）
    for cp in cross_points:
        x, y = tx(cp["x"]), ty(cp["y"])
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#ef4444" stroke="#7f1d1d" stroke-width="0.6">'
                     f'<title>交叉 {cp.get("a")} x {cp.get("b")}</title></circle>')

    # 图例
    parts.append(f'<text x="10" y="{H-12}" font-size="11" fill="#9ca3af">'
                 f'交叉 {len(cross_points)} 处（红） · 密集扇出器件（橙→红越热） · 板框 {bb.get("minX",0)}..{bb.get("maxX",0)} mil</text>')
    parts.append("</svg>")

    Path(args.out).write_text("\n".join(parts), encoding="utf-8")
    print(json.dumps({
        "out": args.out, "crossings": len(cross_points),
        "dense_fanout_refs": len(dense),
        "mst_len_mil": wiring.get("mst_len_mil"),
        "fanout_entropy": wiring.get("fanout_entropy"),
        "near_touch": wiring.get("near_touch"),
        "cluster_pull": wiring.get("cluster_pull"),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
