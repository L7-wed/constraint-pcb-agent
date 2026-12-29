#!/usr/bin/env python3
"""Offline self-test for fixed keep-out extraction (synthetic fixtures only)."""
import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_keepouts import check_keepouts, extract_from_epcb2, parse_keepouts, shape_gap

DOCHEAD = json.dumps({"type": "DOCHEAD"}, separators=(",", ":"))


def rec(meta, payload):
    return (json.dumps(dict({"type": "FILL"}, **meta), separators=(",", ":"))
            + "||" + json.dumps(payload, separators=(",", ":")) + "|")


def fixture():
    lines = [
        DOCHEAD + "||" + json.dumps({"docType": "PCB", "uuid": "abc"}, separators=(",", ":")) + "|",
        rec({"id": "e832"}, {"layerId": 12, "netName": "", "path": [["CIRCLE", 2066.9, 1082.7, 41.3]]}),
        rec({"id": "e1078"}, {"layerId": 12, "netName": "", "path": [["CIRCLE", 2066.9, 118.1, 41.3]]}),
        rec({"id": "e813"}, {"layerId": 1, "netName": "$1N7995", "path": [["R", 393.7, 1844.9, 324.4, 40.2, 0, 0]]}),
        rec({"id": "e817"}, {"layerId": 1, "netName": "PC_5V", "path": [["R", 659.3, 1917.3, 58.6, 46.0, 0, 0]]}),
        rec({"id": "e900"}, {"layerId": 2, "netName": "GND", "path": [["R", 0, 0, 100, 100, 0, 0]]}),
        rec({"id": "e901"}, {"layerId": 1, "netName": "", "path": [["R", 0, 0, 10, 10, 0, 0]]}),
    ]
    return "\n".join(lines)


def run_suite():
    results = []
    def check(name, cond):
        results.append({"name": name, "ok": bool(cond)})

    ko = parse_keepouts(fixture())
    check("two_mechanical_slots", len(ko["slots"]) == 2)
    check("three_fixed_copper_patches", len(ko["fixed_copper"]) == 3)
    check("slot_ids", [s["id"] for s in ko["slots"]] == ["e832", "e1078"])
    check("slot_circle_center", ko["slots"][0]["cx"] == 2066.9 and ko["slots"][0]["r"] == 41.3)
    check("copper_net_names", sorted({c["net"] for c in ko["fixed_copper"]}) == ["$1N7995", "GND", "PC_5V"])
    check("copper_layers", sorted({c["layer"] for c in ko["fixed_copper"]}) == [1, 2])
    check("netless_top_fill_excluded", "e901" not in [c["id"] for c in ko["fixed_copper"]])
    check("counts_match", ko["counts"] == {"slots": 2, "fixed_copper": 3})

    gap_circle_rect = shape_gap({"shape": "circle", "cx": 0, "cy": 0, "r": 10},
                                {"shape": "rect", "minX": 20, "minY": -5, "maxX": 40, "maxY": 5})
    check("circle_rect_gap", abs(gap_circle_rect - 10.0) < 1e-6)
    gap_overlap = shape_gap({"shape": "circle", "cx": 0, "cy": 0, "r": 10},
                            {"shape": "circle", "cx": 5, "cy": 0, "r": 10})
    check("circle_overlap_negative", abs(gap_overlap + 15.0) < 1e-6)
    gap_rects = shape_gap({"shape": "rect", "minX": 0, "minY": 0, "maxX": 10, "maxY": 10},
                          {"shape": "rect", "minX": 15, "minY": 0, "maxX": 25, "maxY": 10})
    check("rect_rect_gap", abs(gap_rects - 5.0) < 1e-6)

    comps = [
        {"designator": "LED17", "bbox": {"minX": 2050, "minY": 1060, "maxX": 2075, "maxY": 1100}},
        {"designator": "C3", "bbox": {"minX": 400, "minY": 1840, "maxX": 420, "maxY": 1860}, "net": "GND"},
        {"designator": "SAFE", "bbox": {"minX": 1000, "minY": 500, "maxX": 1020, "maxY": 520}},
    ]
    v = check_keepouts(comps, ko, clearance_mil=6.0)
    check("detects_slot_violation", any(x["designator"] == "LED17" and x["kind"] == "slots" for x in v))
    check("detects_foreign_copper_violation", any(x["designator"] == "C3" and x["kind"] == "fixed_copper" for x in v))
    check("safe_component_clean", not any(x["designator"] == "SAFE" for x in v))
    check("same_net_copper_allowed", not any(x["designator"] == "C3" and x["keepout_id"] == "e900" for x in v))
    check("no_bbox_skipped", check_keepouts([{"designator": "NOBB"}], ko) == [])

    # file-based extraction round-trip
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "sample.epcb2"
        p.write_text(fixture(), encoding="utf-8")
        fk = extract_from_epcb2(p)
        check("file_extract_matches", fk["counts"] == ko["counts"])
        check("file_extract_slots", len(fk["slots"]) == 2)
        check("file_extract_nets", "PC_5V" in {c["net"] for c in fk["fixed_copper"]})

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
    print(f"[test_extract_keepouts] {out['passed']}/{out['total']} passed")
    return 0 if out["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
