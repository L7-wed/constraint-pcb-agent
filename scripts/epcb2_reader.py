#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline, read-only parser for native EasyEDA Pro `.epcb2` documents.

`.epcb2` is a plain-text record stream: `{meta}||{payload}|` lines bundled with
embedded SYMBOL / DEVICE / FOOTPRINT / PCB documents. This reader reconstructs
the same normalized board shape as `pcb dump` (components + designators + pad
netlist + outline + copper layer count) WITHOUT launching the EDA client or
daemon, so shipped real-world boards can be used as offline gold standards.

Linkage verified on real user projects:
  PCB.COMPONENT (id=e0, x, y, angle, locked)
    -> PCB.ATTR (id="e0-e13", key="Designator", value="CN4")
    -> PCB.ATTR (id="e0-e12", key="Footprint", value=<footprint_uuid>)
    -> FOOTPRINT[footprint_uuid].PAD (id="ie10", num="1", centerX/Y, defaultPad)
    -> PCB.PAD_NET (id=["PAD_NET","e0","1","ie10"], padNet="BOOT0")
  PCB.POLY (layerId=11, polyType="BOARD_OUTLINE", path=...)
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path


def _iter_records(path):
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    for line in raw.split("|\n"):
        line = line.strip().rstrip("|")
        if "||" not in line:
            continue
        m_str, p_str = line.split("||", 1)
        try:
            meta = json.loads(m_str)
            payload = json.loads(p_str)
        except Exception:
            continue
        yield meta, payload


def _split_documents(path):
    """Group records by DOCHEAD into {docType: [list of (meta, payload)]}."""
    docs = []
    cur = None
    for meta, payload in _iter_records(path):
        if meta.get("type") == "DOCHEAD":
            cur = {"docType": payload.get("docType"), "uuid": payload.get("uuid"), "recs": []}
            docs.append(cur)
        if cur is not None:
            cur["recs"].append((meta, payload))
    return docs


def _meta_title(recs):
    for meta, payload in recs:
        if meta.get("type") == "META":
            return payload.get("title") or ""
    return ""


def _device_meta(recs):
    for meta, payload in recs:
        if meta.get("type") == "META":
            attrs = payload.get("attributes") or {}
            return {
                "title": payload.get("title") or "",
                "footprint_uuid": attrs.get("Footprint") or "",
                "designator": attrs.get("Designator") or "",
            }
    return {"title": "", "footprint_uuid": "", "designator": ""}


def _outline_from_path(path_expr):
    """Return (polygon_points, bbox) from a BOARD_OUTLINE path expression."""
    if not isinstance(path_expr, list) or not path_expr:
        return [], None
    if path_expr[0] == "R":
        # ["R", x, y, w, h, corner_type, corner_radius] (6 numbers)
        nums = [float(v) for v in path_expr[1:] if isinstance(v, (int, float))]
        if len(nums) >= 4:
            x, y, w, h = nums[0], nums[1], abs(nums[2]), abs(nums[3])
            # Some revisions store x=0,y=height,w,h and draw downward; use
            # origin (0,0) consistently for layout-agnostic comparisons.
            pts = [[0.0, 0.0], [0.0, h], [w, h], [w, 0.0]]
            return pts, {"minX": 0.0, "minY": 0.0, "maxX": w, "maxY": h}
        return [], None
    # Polyline/arc path: start x,y then 'L' x1 y1 [x2 y2 ...] / 'ARC' sweep endX endY
    pts = []
    if len(path_expr) >= 2 and all(isinstance(path_expr[k], (int, float)) for k in (0, 1)):
        pts.append([float(path_expr[0]), float(path_expr[1])])
        i = 2
    else:
        i = 0
    while i < len(path_expr):
        cmd = path_expr[i]
        i += 1
        if cmd == "L":
            while (i + 1 < len(path_expr) and isinstance(path_expr[i], (int, float))
                   and isinstance(path_expr[i + 1], (int, float))):
                pts.append([float(path_expr[i]), float(path_expr[i + 1])])
                i += 2
        elif cmd == "ARC" and i + 2 < len(path_expr):
            # ARC sweep angle followed by end point coordinates
            i += 1
            pts.append([float(path_expr[i]), float(path_expr[i + 1])])
            i += 2
        else:
            break
    if len(pts) < 2:
        return [], None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    bb = {"minX": min(xs), "minY": min(ys), "maxX": max(xs), "maxY": max(ys)}
    return pts, bb


def _transform_pad(px, py, angle, cx, cy):
    a = math.radians(float(angle or 0.0))
    ca, sa = math.cos(a), math.sin(a)
    return cx + px * ca - py * sa, cy + px * sa + py * ca


def parse_epcb2(path, include_copper=False):
    """Parse one `.epcb2` file into a normalized board dictionary."""
    docs = _split_documents(path)
    footprints = {}
    devices = {}
    pcb = None
    for doc in docs:
        if doc["docType"] == "FOOTPRINT" and doc["uuid"]:
            pads = []
            for meta, payload in doc["recs"]:
                if meta.get("type") == "PAD":
                    dp = payload.get("defaultPad") or {}
                    pads.append({
                        "id": meta.get("id"),
                        "num": str(payload.get("num") or ""),
                        "x": float(payload.get("centerX") or 0.0),
                        "y": float(payload.get("centerY") or 0.0),
                        "width": float(dp.get("width") or 0.0),
                        "height": float(dp.get("height") or 0.0),
                        "layerId": payload.get("layerId"),
                        "hole": payload.get("hole"),
                        "specialPad": payload.get("specialPad") or [],
                    })
            footprints[doc["uuid"]] = {"title": _meta_title(doc["recs"]), "pads": pads}
        elif doc["docType"] == "DEVICE" and doc["uuid"]:
            devices[doc["uuid"]] = _device_meta(doc["recs"])
        elif doc["docType"] == "PCB" and pcb is None:
            pcb = doc
    if pcb is None:
        raise ValueError(f"no PCB document found in {path}")

    recs = pcb["recs"]
    comps = {}
    comp_by_uid = {}
    attrs = {}
    pad_nets = {}       # (component_id, footprint_pad_id) -> net
    pad_nets_by_num = {}  # (component_id, pad_number) -> net
    strings = []
    outline_candidates = []
    layer_types = set()
    lines, vias = [], []
    for meta, payload in recs:
        t = meta.get("type")
        rid = meta.get("id")
        if t == "COMPONENT":
            comps[rid] = payload
            uid = (payload.get("attrs") or {}).get("Unique ID")
            if uid:
                comp_by_uid[uid] = rid
        elif t == "ATTR":
            cid = payload.get("parentId")
            if not cid and isinstance(rid, str) and "-" in rid:
                cid = rid.rsplit("-", 1)[0]
            if cid:
                attrs.setdefault(cid, {})[payload.get("key")] = payload.get("value")
        elif t == "PAD_NET" and isinstance(rid, str) and rid.startswith("["):
            try:
                arr = json.loads(rid)
            except Exception:
                continue
            if isinstance(arr, list) and len(arr) >= 3 and arr[0] == "PAD_NET":
                net = payload.get("padNet") or ""
                if len(arr) >= 4:
                    pad_nets[(arr[1], arr[3])] = net
                pad_nets_by_num[(arr[1], str(arr[2]))] = net
        elif t == "STRING":
            strings.append(payload)
        elif t == "POLY" and payload.get("polyType") == "BOARD_OUTLINE":
            pts, bb = _outline_from_path(payload.get("path"))
            if bb:
                outline_candidates.append((pts, bb))
        elif t == "LAYER" and payload.get("layerType") in ("TOP", "BOTTOM", "INNER"):
            layer_types.add(payload["layerType"])
        elif include_copper and t == "LINE" and payload.get("layerId") in (1, 2):
            lines.append({
                "layer": payload["layerId"], "net": payload.get("netName") or "",
                "startX": payload.get("startX"), "startY": payload.get("startY"),
                "endX": payload.get("endX"), "endY": payload.get("endY"),
                "lineWidth": payload.get("width"),
            })
        elif include_copper and t == "VIA":
            vias.append({
                "x": payload.get("centerX"), "y": payload.get("centerY"),
                "net": payload.get("netName") or "",
                "diameter": payload.get("viaDiameter"), "hole": payload.get("holeDiameter"),
            })

    # Multiple BOARD_OUTLINE POLY segments form one continuous contour; merge
    # all their points into a single outline bbox, then fall back to component
    # extents if no valid outline geometry exists.
    outline_pts = [p for pts, _ in outline_candidates for p in pts]
    if outline_pts:
        xs = [p[0] for p in outline_pts]
        ys = [p[1] for p in outline_pts]
        outline_bb = {"minX": min(xs), "minY": min(ys), "maxX": max(xs), "maxY": max(ys)}
    elif comps:
        xs = [float(c.get("x") or 0) for c in comps.values()]
        ys = [float(c.get("y") or 0) for c in comps.values()]
        outline_bb = {"minX": min(xs) - 50, "minY": min(ys) - 50,
                      "maxX": max(xs) + 50, "maxY": max(ys) + 50}
        outline_pts = [[outline_bb["minX"], outline_bb["minY"]],
                       [outline_bb["minX"], outline_bb["maxY"]],
                       [outline_bb["maxX"], outline_bb["maxY"]],
                       [outline_bb["maxX"], outline_bb["minY"]]]

    out_comps = []
    for cid, c in comps.items():
        a = attrs.get(cid, {})
        dev_uuid = a.get("Device") or (c.get("attrs") or {}).get("Unique ID") or ""
        dev = devices.get(dev_uuid, {})
        fp_uuid = a.get("Footprint") or dev.get("footprint_uuid") or ""
        fp = footprints.get(fp_uuid, {"title": "", "pads": []})
        cx, cy = float(c.get("x") or 0.0), float(c.get("y") or 0.0)
        angle = float(c.get("angle") or 0.0)
        pads = []
        for p in fp["pads"]:
            px, py = _transform_pad(p["x"], p["y"], angle, cx, cy)
            w, h = p["width"], p["height"]
            # rotate 90/270 swaps width/height
            if int(round(angle / 90.0)) % 2 == 1:
                w, h = h, w
            net = pad_nets.get((cid, p["id"])) or pad_nets_by_num.get((cid, p["num"])) or ""
            pads.append({
                "padNumber": p["num"],
                "net": net,
                "x": px, "y": py, "width": w, "height": h,
                "layer": 12 if p["hole"] else p["layerId"],
                "hole": p["hole"],
            })
        if pads:
            bb = {
                "minX": min(p["x"] - p["width"] / 2 for p in pads),
                "minY": min(p["y"] - p["height"] / 2 for p in pads),
                "maxX": max(p["x"] + p["width"] / 2 for p in pads),
                "maxY": max(p["y"] + p["height"] / 2 for p in pads),
            }
        else:
            bb = {"minX": cx, "minY": cy, "maxX": cx, "maxY": cy}
        # v4 boards omit Designator ATTR; nearest silkscreen text acts as fallback
        designator = a.get("Designator")
        if not designator and pads:
            cx_pad = sum(p["x"] for p in pads) / len(pads)
            cy_pad = sum(p["y"] for p in pads) / len(pads)
            cand = [s for s in strings if s.get("text") and
                    math.hypot(float(s.get("x") or 0) - cx_pad, float(s.get("y") or 0) - cy_pad) < 250]
            if cand:
                designator = min(cand, key=lambda s: math.hypot(
                    float(s.get("x") or 0) - cx_pad, float(s.get("y") or 0) - cy_pad))["text"]
        out_comps.append({
            "primitiveId": cid,
            "designator": designator or cid,
            "device": dev.get("title") or fp["title"] or a.get("Device") or "",
            "footprint": fp["title"],
            "layer": c.get("layerId"),
            "x": cx, "y": cy, "rotation": angle,
            "locked": bool(c.get("locked")),
            "bbox": bb,
            "pads": pads,
        })

    board = {
        "outline": {"points": outline_pts, "bbox": outline_bb, "source": "epcb2-reader"},
        "components": out_comps,
        "copperLayers": max(1, len(layer_types)),
        "rules": {},
        "source": str(path),
        "stats": {
            "components": len(out_comps),
            "pads": sum(len(c["pads"]) for c in out_comps),
            "nets": len({p["net"] for c in out_comps for p in c["pads"] if p["net"]}),
            "locked_components": sum(1 for c in out_comps if c["locked"]),
            "layer_types": sorted(layer_types),
        },
    }
    if include_copper:
        board["copper"] = {"lines": lines, "vias": vias}
    return board


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only native .epcb2 -> normalized board JSON")
    ap.add_argument("epcb2", help="path to a .epcb2 file")
    ap.add_argument("--out", help="write normalized board JSON")
    ap.add_argument("--include-copper", action="store_true")
    a = ap.parse_args(argv)
    board = parse_epcb2(a.epcb2, include_copper=a.include_copper)
    txt = json.dumps(board, ensure_ascii=False, indent=1)
    if a.out:
        p = Path(a.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt + "\n", encoding="utf-8")
    else:
        print(txt)
    print(f"[epcb2_reader] {board['stats']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
