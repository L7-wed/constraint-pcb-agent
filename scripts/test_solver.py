#!/usr/bin/env python3
"""自研求解器离线自检：几何单测、官方双向复验、双层换孔能力边界、负例阻断。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from solver import (  # noqa: E402
    Board, route_pair, verify_plan, segment_clear, seg_seg_dist, seg_poly_dist,
    seg_poly_boundary_dist, rect_poly, point_in_poly, sha256_file,
)


def check(name: str, ok: bool, detail: str = "") -> dict:
    return {"name": name, "pass": bool(ok), "detail": detail}


def main() -> int:
    results: list[dict] = []
    ev = ROOT / "evidence" / "solver"
    board_path = ROOT / "evidence" / "phase1" / "board-case1.json"
    req_path = ROOT / "evidence" / "phase1" / "requests" / "REQ-001.json"
    board = Board(json.loads(board_path.read_text(encoding="utf-8")), sha256_file(board_path))
    req = json.loads(req_path.read_text(encoding="utf-8"))

    # 1) 基础几何单测
    results.append(check("geom:orthogonal_segments",
                         abs(seg_seg_dist((0, 0), (10, 0), (5, 3), (5, 8)) - 3.0) < 1e-9))
    results.append(check("geom:crossing_segments",
                         seg_seg_dist((0, 0), (10, 0), (5, -3), (5, 3)) < 1e-9))
    results.append(check("geom:point_in_rect",
                         point_in_poly(0, 0, rect_poly(0, 0, 10, 10))))
    results.append(check("geom:seg_poly_dist_inside_zero",
                         seg_poly_dist((0, 0), (1, 0), rect_poly(0, 0, 10, 10)) < 1e-9))
    results.append(check("geom:boundary_dist_inside_positive",
                         abs(seg_poly_boundary_dist((0, 0), (0, 0),
                                                    rect_poly(0, 0, 10, 10)) - 5.0) < 1e-9))

    # 2) 官方与自研双向复验对照
    cmp_path = ev / "comparison" / "comparison.json"
    if cmp_path.is_file():
        cmp = json.loads(cmp_path.read_text(encoding="utf-8"))
        results.append(check("solver:comparison_cross_check_all_pass",
                             cmp["cross_check_all_pass"]))
        for row in cmp["rows"]:
            net = row["net"]
            results.append(check(f"solver:{net}:official_and_self_pass",
                                 row["official"]["status"] == "pass" and
                                 row["self"]["status"] == "pass"))
            results.append(check(f"solver:{net}:lengths_match",
                                 abs(row["official"]["lengthMil"] -
                                     row["self"]["lengthMil"]) < 0.001))
            results.append(check(f"solver:{net}:official_check_on_self",
                                 row["cross_check"]["official_check_on_self_plan"]["status"] == "pass"))
            results.append(check(f"solver:{net}:self_check_on_official",
                                 row["cross_check"]["self_check_on_official_plan"]["status"] == "pass"))
    else:
        results.append(check("solver:comparison_exists", False, "missing comparison.json"))

    # 3) 双层换孔能力边界实证
    blocked = ev / "via-demo" / "blocked-board.json"
    if blocked.is_file():
        bb = Board(json.loads(blocked.read_text(encoding="utf-8")), sha256_file(blocked))
        off = json.loads((ev / "via-demo" / "official-GND.json").read_text(encoding="utf-8"))
        results.append(check("via_demo:official_single_layer_incomplete",
                             off["status"] == "incomplete"))
        two = dict(req, allowVias=True, layers=[1, 2])
        r = route_pair(bb, two)
        results.append(check("via_demo:self_two_layer_pass", r.status == "pass", r.reason))
        results.append(check("via_demo:uses_two_layers", r.layers == [1, 2]))
        results.append(check("via_demo:uses_two_vias", len(r.vias) == 2))
        results.append(check("via_demo:no_via_in_pad", all(
            seg_poly_dist(p, p, pad.poly) >= bb.rules["viaDiameterMil"] / 2 - 1e-9
            for p in r.vias for pad in bb.pads.values())))
        plan = json.loads((ev / "via-demo" / "self-via-GND.detail.json").read_text(encoding="utf-8"))
        plan = dict(plan, boardSha256=sha256_file(blocked),
                    requestSha256=sha256_file(req_path))
        chk = verify_plan(bb, two, plan, sha256_file(blocked), sha256_file(req_path))
        results.append(check("via_demo:independent_verify_pass", chk["status"] == "pass",
                             str(chk["errors"])))
    else:
        results.append(check("via_demo:fixture_exists", False))

    # 4) 负例阻断
    results.append(check("negative:net_mismatch",
                         route_pair(board, dict(req, net="VOUT")).status == "rejected"))
    results.append(check("negative:width_below_spec",
                         route_pair(board, dict(req, widthMil=1.0)).status == "rejected"))
    results.append(check("negative:missing_pad",
                         route_pair(board, dict(req, **{"from": "U9.1"})).status == "rejected"))
    results.append(check("negative:allow_via_in_pad_false_rejects_pad_center",
                         route_pair(board, dict(req, allowVias=True, layers=[1, 2],
                                                allowViaInPad=False)).vias != [(516.9, 840.6)]))
    # 5) 多网批量求解
    batch = ev / "batch-case1.json"
    if batch.is_file():
        b = json.loads(batch.read_text(encoding="utf-8"))
        results.append(check("batch:all_pass", b["all_pass"] and len(b["results"]) == 2))

    # 6) 无网络焊盘净距（官方 route check 抓出的真实漏判回归防护）
    cb = ev / "ripup" / "contention-board.json"
    if cb.is_file():
        cb_board = Board(json.loads(cb.read_text(encoding="utf-8")))
        results.append(check("netless_pad:is_obstacle", any(
            o.owner == "pad:U2.4" for o in cb_board.obstacles)))
        ok, _ = segment_clear(cb_board, "GND", 1, (1400.0, 750.6), (1600.0, 750.6), 10.0)
        results.append(check("netless_pad:blocks_route", not ok))

    # 7) 真实多网冲突轮次与 rip-up 证据（只读既有证据，不重跑 40s 搜索）
    cont = ev / "ripup" / "batch-contention.json"
    indep = ev / "ripup" / "independent-check.json"
    if cont.is_file() and indep.is_file():
        c = json.loads(cont.read_text(encoding="utf-8"))
        i = json.loads(indep.read_text(encoding="utf-8"))
        results.append(check("ripup:triggered", len(c["rip_up_events"]) >= 1
                             and len(c["rounds"]) >= 2))
        results.append(check("ripup:converged", c["converged"] and c["all_pass"]
                             and len(c["results"]) == 3))
        results.append(check("ripup:blockers_attributed", any(
            f["suspected_blockers"] for r in c["rounds"] for f in r["failed"])))
        results.append(check("ripup:coexisting_independent_pass",
                             i["all_coexisting_checks_pass"]))
        gnd = next((r for r in i["rows"] if r["request"] == "REQ-GND"), None)
        results.append(check("ripup:official_check_pass",
                             bool(gnd and gnd["official_check"].get("exit_code") == 0)))

    # 6b) 通孔焊盘（layer=12 / hole）在顶底双层均为障碍，且可从底层直接起止
    th_raw = {
        "outline": {"bbox": {"minX": 0, "minY": 0, "maxX": 400, "maxY": 300},
                    "points": [[0, 0], [400, 0], [400, 300], [0, 300]]},
        "rules": {"clearanceMil": 8, "clearanceTrackTrackMil": 8, "trackWidthMil": 10},
        "components": [
            {"designator": "H1", "layer": 1, "pads": [
                {"padNumber": "1", "net": "SIG", "x": 100, "y": 100, "width": 50, "height": 50,
                 "layer": 12, "hole": ["ROUND", 43.3]}]},
            {"designator": "S1", "layer": 2, "pads": [
                {"padNumber": "1", "net": "SIG", "x": 300, "y": 200, "width": 30, "height": 30, "layer": 2}]},
            {"designator": "O1", "layer": 1, "pads": [
                {"padNumber": "1", "net": "OTHER", "x": 200, "y": 100, "width": 40, "height": 40}]},
        ],
    }
    thb = Board(th_raw)
    ok_l1, _ = segment_clear(thb, "OTHER", 1, (50, 100), (150, 100), 10)
    ok_l2, _ = segment_clear(thb, "OTHER", 2, (50, 100), (150, 100), 10)
    results.append(check("th_pad:blocks_layer1_and_layer2", (not ok_l1) and (not ok_l2)))
    th_r = route_pair(thb, {"net": "SIG", "from": "H1.1", "to": "S1.1", "layer": 2,
                            "widthMil": 10, "allowVias": False, "stepMil": 10, "maxDetourMil": 400})
    results.append(check("th_pad:th_to_bottom_smd_routes_without_via",
                         th_r.status == "pass" and len(th_r.vias) == 0 and th_r.layers == [2], th_r.reason))

    out = {"ok": all(x["pass"] for x in results),
           "passed": sum(1 for x in results if x["pass"]),
           "failed": sum(1 for x in results if not x["pass"]),
           "total": len(results), "results": results}
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "results"}, ensure_ascii=False))
    if not out["ok"]:
        for r in results:
            if not r["pass"]:
                print("FAIL:", r["name"], r["detail"])
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
