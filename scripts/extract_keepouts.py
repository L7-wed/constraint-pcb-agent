#!/usr/bin/env python3
"""Extract mechanical slots and fixed net-bound copper from native .epcb2 streams.

Real-board case (COMHUB_V5, 2026-12-29) showed that a placement optimizer which
knows only pads and board outline can move parts onto fixed board cutouts (layer 12)
or onto pre-existing net-bound copper patches, producing clearances that routing
cannot repair. This module turns those fixed primitives into explicit keep-outs.

Pure stdlib, read-only on the source file, no EasyEDA CLI dependency.
"""
import argparse
import json
import math
from pathlib import Path

SLOT_LAYERS = {12, 13}
COPPER_LAYERS = {1, 2}


def _records(text):
    """Yield (meta, payload) dicts from a native record stream."""
    for line in text.replace("|\r\n", "|\n").splitlines():
        if "||" not in line:
            continue
        meta_s, rest = line.split("||", 1)
        payload_s = rest.rsplit("|", 1)[0] if rest.endswith("|") else rest
        try:
            meta = json.loads(meta_s)
            payload = json.loads(payload_s)
        except (ValueError, TypeError):
            continue
        if isinstance(meta, dict) and isinstance(payload, dict):
            yield meta, payload


def _shapes(path_expr):
    """Decode EasyEDA FILL path expressions into normalized shapes."""
    out = []
    for expr in path_expr or []:
        if not isinstance(expr, list) or not expr:
            continue
        kind = str(expr[0]).upper()
        nums = [float(v) for v in expr[1:] if isinstance(v, (int, float))]
        if kind == "CIRCLE" and len(nums) >= 3:
            out.append({"shape": "circle", "cx": nums[0], "cy": nums[1], "r": nums[2]})
        elif kind == "R" and len(nums) >= 4:
            out.append({"shape": "rect", "minX": nums[0], "minY": nums[1],
                        "maxX": nums[0] + nums[2], "maxY": nums[1] + nums[3]})
        elif kind == "L" and len(nums) >= 6:
            pts = [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
            out.append({"shape": "poly", "points": pts})
    return out


def parse_keepouts(text):
    """Return {'slots': [...], 'fixed_copper': [...]} from a .epcb2 text stream."""
    slots, copper = [], []
    for meta, payload in _records(text):
        if meta.get("type") != "FILL":
            continue
        layer = payload.get("layerId")
        net = (payload.get("netName") or "").strip()
        pid = str(meta.get("id") or "")
        shapes = _shapes(payload.get("path"))
        if layer in SLOT_LAYERS:
            for i, sh in enumerate(shapes):
                slots.append(dict(sh, id=f"{pid}:{i}" if i else pid, layer=layer))
        elif layer in COPPER_LAYERS and net:
            for i, sh in enumerate(shapes):
                copper.append(dict(sh, id=f"{pid}:{i}" if i else pid, layer=layer, net=net))
    return {"slots": slots, "fixed_copper": copper,
            "counts": {"slots": len(slots), "fixed_copper": len(copper)}}


def extract_from_epcb2(path):
    return parse_keepouts(Path(path).read_text(encoding="utf-8", errors="replace"))


def _rect_from_bbox(bbox):
    return {"shape": "rect", "minX": float(bbox["minX"]), "minY": float(bbox["minY"]),
            "maxX": float(bbox["maxX"]), "maxY": float(bbox["maxY"])}


def shape_gap(a, b):
    """Minimum separation between two normalized shapes (negative = overlap)."""
    if a["shape"] == "circle" and b["shape"] == "circle":
        return math.hypot(a["cx"] - b["cx"], a["cy"] - b["cy"]) - a["r"] - b["r"]
    if a["shape"] == "rect" and b["shape"] == "rect":
        return _rect_gap(a, b)
    if a["shape"] == "circle" and b["shape"] == "rect":
        c, r = a, b
    elif a["shape"] == "rect" and b["shape"] == "circle":
        c, r = b, a
    else:
        def poly_box(poly):
            return _rect_from_bbox({"minX": min(p[0] for p in poly["points"]),
                                    "minY": min(p[1] for p in poly["points"]),
                                    "maxX": max(p[0] for p in poly["points"]),
                                    "maxY": max(p[1] for p in poly["points"])})
        return _rect_gap(poly_box(a) if a["shape"] == "poly" else a,
                         poly_box(b) if b["shape"] == "poly" else b)
    dx = max(0.0, r["minX"] - c["cx"], c["cx"] - r["maxX"])
    dy = max(0.0, r["minY"] - c["cy"], c["cy"] - r["maxY"])
    return math.hypot(dx, dy) - c["r"]


def _rect_gap(a, b):
    dx = max(0.0, a["minX"] - b["maxX"], b["minX"] - a["maxX"])
    dy = max(0.0, a["minY"] - b["maxY"], b["minY"] - a["maxY"])
    if dx > 0 or dy > 0:
        return math.hypot(dx, dy)
    return -min(a["maxX"] - a["minX"], b["maxX"] - b["minX"],
                a["maxY"] - a["minY"], b["maxY"] - b["minY"])


def check_keepouts(components, keepouts, clearance_mil=6.0):
    """Flag component bboxes violating slots or other-net fixed copper patches."""
    violations = []
    for comp in components:
        ref = comp.get("designator") or comp.get("ref")
        bb = comp.get("bbox")
        if not bb:
            continue
        box = _rect_from_bbox(bb)
        comp_net = comp.get("net")
        for kind in ("slots", "fixed_copper"):
            for ko in keepouts.get(kind, []):
                if kind == "fixed_copper" and ko.get("net") == comp_net:
                    continue
                gap = shape_gap(box, ko)
                if gap < clearance_mil:
                    violations.append({"designator": ref, "kind": kind,
                                       "keepout_id": ko.get("id"), "gap_mil": round(gap, 4)})
    return violations


def main():
    ap = argparse.ArgumentParser(description="Extract fixed keep-outs from native .epcb2")
    ap.add_argument("--epcb2", required=True, help="path to a read-only .epcb2 file")
    ap.add_argument("--out", help="optional JSON output path")
    ap.add_argument("--board", help="optional board JSON with component bboxes to check")
    ap.add_argument("--clearance-mil", type=float, default=6.0)
    args = ap.parse_args()
    result = extract_from_epcb2(args.epcb2)
    if args.board:
        board = json.loads(Path(args.board).read_text(encoding="utf-8"))
        result["violations"] = check_keepouts(board.get("components", []), result, args.clearance_mil)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    print(text[:2000])


if __name__ == "__main__":
    main()
