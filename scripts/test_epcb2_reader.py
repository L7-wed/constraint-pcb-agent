#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline self-test for the native .epcb2 reader (both v3 and v4 record shapes)."""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from epcb2_reader import parse_epcb2, _outline_from_path  # noqa: E402


def _doc(doc_type, uuid, recs):
    out = [({"type": "DOCHEAD", "ticket": 1, "id": uuid},
            {"docType": doc_type, "uuid": uuid})]
    for typ, rid, payload in recs:
        out.append(({"type": typ, "ticket": 2, "id": rid}, payload))
    return out


def _write_epcb2(path, docs):
    lines = []
    for doc in docs:
        for meta, payload in doc:
            lines.append(json.dumps(meta, ensure_ascii=False, separators=(",", ":")) + "||" +
                         json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "|")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _v3_fixture(path):
    docs = [
        _doc("DEVICE", "dev-u1", [
            ("META", "META", {"title": "AMS1117-3.3", "attributes": {"Footprint": "fp-sot223"}}),
        ]),
        _doc("FOOTPRINT", "fp-sot223", [
            ("META", "META", {"title": "SOT-223-3_TL"}),
            ("PAD", "ie10", {"num": "1", "centerX": -50, "centerY": 0, "layerId": 1,
                             "defaultPad": {"width": 40, "height": 60}, "hole": None}),
            ("PAD", "ie11", {"num": "2", "centerX": 50, "centerY": 0, "layerId": 1,
                             "defaultPad": {"width": 40, "height": 60}, "hole": None}),
        ]),
        _doc("PCB", "pcb-uuid", [
            ("CANVAS", "CANVAS", {"originX": 0, "originY": 0, "yAxisDirection": "up"}),
            ("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer"}),
            ("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom Layer"}),
            ("COMPONENT", "e0", {"x": 1000, "y": 500, "angle": 90, "layerId": 1, "locked": True,
                                 "attrs": {"Unique ID": "gge1"}}),
            ("ATTR", "e0-e12", {"key": "Footprint", "value": "fp-sot223"}),
            ("ATTR", "e0-e13", {"key": "Designator", "value": "U1"}),
            ("ATTR", "e0-e0", {"key": "Device", "value": "dev-u1"}),
            ("PAD_NET", '["PAD_NET","e0","1","ie10"]', {"padNet": "VIN"}),
            ("PAD_NET", '["PAD_NET","e0","2","ie11"]', {"padNet": "VOUT"}),
            ("POLY", "e1", {"layerId": 11, "polyType": "BOARD_OUTLINE",
                            "path": ["R", 0, 2000, 1500, 1000, 0, 39.3701]}),
            ("LINE", "e2", {"layerId": 1, "netName": "VIN", "startX": 0, "startY": 0,
                            "endX": 10, "endY": 10, "width": 10}),
        ]),
    ]
    _write_epcb2(path, docs)


def _v4_fixture(path):
    docs = [
        _doc("DEVICE", "dev-pr", [
            ("META", "META", {"title": "R_0402", "attributes": {"Footprint": "fp-r0402",
                                                                 "Designator": "PR?"}}),
        ]),
        _doc("FOOTPRINT", "fp-r0402", [
            ("META", "META", {"title": "R0402"}),
            ("PAD", "ie4", {"num": "1", "centerX": -20, "centerY": 0, "layerId": 1,
                            "defaultPad": {"width": 20, "height": 20}, "hole": None}),
            ("PAD", "ie5", {"num": "2", "centerX": 20, "centerY": 0, "layerId": 1,
                            "defaultPad": {"width": 20, "height": 20}, "hole": None}),
        ]),
        _doc("PCB", "pcb-v4", [
            ("LAYER", '["LAYER",1]', {"layerType": "TOP"}),
            ("LAYER", '["LAYER",2]', {"layerType": "BOTTOM"}),
            ("COMPONENT", "ie146132", {"x": 500, "y": 800, "angle": -90, "layerId": 1,
                                       "locked": False, "attrs": {"Unique ID": "u-v4"}}),
            ("ATTR", "ie146132e146132-e146137", {"parentId": "ie146132",
                                                 "key": "Device", "value": "dev-pr"}),
            ("ATTR", "ie146132e146132-e146138", {"parentId": "ie146132",
                                                 "key": "Designator", "value": "PR39"}),
            ("PAD_NET", '["PAD_NET","ie146132","1"]', {"padNet": "ISEN"}),
            ("PAD_NET", '["PAD_NET","ie146132","2"]', {"padNet": "GND"}),
            ("POLY", "p1", {"layerId": 11, "polyType": "BOARD_OUTLINE",
                            "path": [0, 0, "L", 0, 1000, "ARC", -90, 50, 1050]}),
            ("POLY", "p2", {"layerId": 11, "polyType": "BOARD_OUTLINE",
                            "path": [50, 1050, "L", 1000, 1050]}),
        ]),
    ]
    _write_epcb2(path, docs)


def run_suite():
    results = []

    def check(name, cond, detail=""):
        results.append({"name": name, "ok": bool(cond), "detail": str(detail)})

    with tempfile.TemporaryDirectory() as td:
        p3, p4 = Path(td) / "v3.epcb2", Path(td) / "v4.epcb2"
        _v3_fixture(p3)
        _v4_fixture(p4)

        b3 = parse_epcb2(p3)
        check("v3_component_count", len(b3["components"]) == 1)
        c3 = b3["components"][0]
        check("v3_designator", c3["designator"] == "U1", c3["designator"])
        check("v3_device_title", c3["device"] == "AMS1117-3.3", c3["device"])
        check("v3_footprint_title", c3["footprint"] == "SOT-223-3_TL", c3["footprint"])
        check("v3_locked", c3["locked"] is True)
        check("v3_pad_count", len(c3["pads"]) == 2)
        check("v3_pad1_net", c3["pads"][0]["net"] == "VIN", c3["pads"][0]["net"])
        check("v3_pad2_net", c3["pads"][1]["net"] == "VOUT", c3["pads"][1]["net"])
        # 90 deg rotation of local (-50,0) -> (0,-50), added to (1000,500)
        check("v3_pad_rotation", abs(c3["pads"][0]["x"] - 1000) < 1e-6
              and abs(c3["pads"][0]["y"] - 450) < 1e-6, c3["pads"][0])
        check("v3_layer_count", b3["copperLayers"] == 2)
        check("v3_outline_rect", b3["outline"]["bbox"] ==
              {"minX": 0.0, "minY": 0.0, "maxX": 1500.0, "maxY": 1000.0}, b3["outline"]["bbox"])
        check("v3_stats", b3["stats"]["nets"] == 2 and b3["stats"]["pads"] == 2)
        b3c = parse_epcb2(p3, include_copper=True)
        check("v3_copper_lines", len(b3c["copper"]["lines"]) == 1)

        b4 = parse_epcb2(p4)
        check("v4_component_count", len(b4["components"]) == 1)
        c4 = b4["components"][0]
        check("v4_designator", c4["designator"] == "PR39", c4["designator"])
        check("v4_device_from_device_uuid", c4["device"] == "R_0402", c4["device"])
        check("v4_footprint_from_device_meta", c4["footprint"] == "R0402", c4["footprint"])
        check("v4_pad_net_3element", sorted(p["net"] for p in c4["pads"]) == ["GND", "ISEN"],
              [p["net"] for p in c4["pads"]])
        check("v4_multisegment_outline", b4["outline"]["bbox"] ==
              {"minX": 0.0, "minY": 0.0, "maxX": 1000.0, "maxY": 1050.0}, b4["outline"]["bbox"])

        pts, bb = _outline_from_path(["R", 0, 1720, 2880.3543, 1719.8031, 0, 39.3701])
        check("outline_R_variant", abs(bb["maxX"] - 2880.3543) < 0.01 and len(pts) == 4)
        pts2, bb2 = _outline_from_path([2165.3543, 3897.6378, "L", 2165.3543, 3188.9764,
                                        "ARC", 90, 2322.8346, 3031.4961])
        check("outline_L_ARC", len(pts2) == 3 and bb2["minX"] == 2165.3543,
              (pts2, bb2))

    passed = sum(1 for r in results if r["ok"])
    return {"all_pass": passed == len(results), "passed": passed,
            "total": len(results), "results": results}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    out = run_suite()
    txt = json.dumps(out, ensure_ascii=False, indent=2)
    if a.out:
        p = Path(a.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt + "\n", encoding="utf-8")
    else:
        print(txt)
    print(f"[test_epcb2_reader] {out['passed']}/{out['total']} passed")
    return 0 if out["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
