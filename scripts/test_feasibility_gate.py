#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline self-test suite for the layout/routing feasibility gate."""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from feasibility_gate import evaluate, main as gate_main  # noqa: E402


def _load(rel):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def _by_id(report):
    return {c["id"]: c for c in report["checks"]}


def _rect_board(w, h, comps=None, layers=2):
    return {
        "outline": {"bbox": {"minX": 0, "minY": 0, "maxX": w, "maxY": h},
                    "points": [[0, 0], [0, h], [w, h], [w, 0]]},
        "components": comps or [],
        "copperLayers": layers,
        "rules": {"clearanceMil": 6.0, "trackWidthMil": 10.0,
                  "trackWidthMinMil": 5.0, "copperToEdgeMil": 10.0},
    }


def _comp(des, x, y, w, h, net="SIG"):
    return {
        "designator": des, "device": "PART", "x": x, "y": y,
        "bbox": {"minX": x - w / 2, "minY": y - h / 2,
                 "maxX": x + w / 2, "maxY": y + h / 2},
        "pads": [{"padNumber": "1", "net": net, "x": x, "y": y, "width": w, "height": h}],
    }


def run_suite():
    results = []

    def check(name, cond, detail=""):
        results.append({"name": name, "ok": bool(cond), "detail": str(detail)})

    board = _load("evidence/placement-priors/esp32-netlist.json")
    cons = _load("cases/case_esp32_fullboard/constraints.json")
    rep = evaluate(board, constraints=cons)
    c = _by_id(rep)
    check("real_board_verdict", rep["verdict"] == "feasible_with_warnings", rep["verdict"])
    check("real_board_auto_ok", rep["can_auto_layout_and_route"] is True)
    check("real_board_zero_blocks", rep["blocking_count"] == 0, rep["blocking_count"])
    check("real_board_one_warn", rep["warning_count"] == 1, rep["warning_count"])
    check("real_board_outline_pass", c["outline_valid"]["status"] == "pass")
    check("real_board_component_fit_pass", c["component_fit"]["status"] == "pass")
    check("real_board_density_warn", c["component_area_density"]["status"] == "warn"
          and abs(c["component_area_density"]["value"] - 0.5921) < 0.001,
          c["component_area_density"]["value"])
    check("real_board_edge_windows_pass", c["edge_constraint_window"]["status"] == "pass"
          and c["edge_constraint_window"]["value"] == 0, c["edge_constraint_window"]["value"])
    check("real_board_routing_pass", c["routing_capacity"]["status"] == "pass"
          and c["routing_capacity"]["value"]["signal_layers_needed"] == 1,
          c["routing_capacity"]["value"])
    check("real_board_components_37", rep["summary"]["components"] == 37)
    check("real_board_pads_180", rep["summary"]["pads"] == 180)
    check("real_board_signal_nets_33", rep["summary"]["signal_nets"] == 33)
    check("real_board_power_nets_4", rep["summary"]["power_nets"] == 4)
    check("real_board_2_layers", rep["summary"]["copper_layers"] == 2)
    check("real_board_no_current_overlaps", len(rep["diagnostics"]["current_placement_overlaps"]) == 0)

    # New, smaller outline: layout-agnostic fit and density must block
    small = evaluate(board, {"board_width_mil": 800, "board_height_mil": 800})
    cs = _by_id(small)
    check("small_outline_fit_block", cs["component_fit"]["status"] == "block"
          and cs["component_fit"]["value"] > 0, cs["component_fit"]["value"])
    check("small_outline_density_block", cs["component_area_density"]["status"] == "block")
    check("small_outline_verdict", small["verdict"] == "need_smaller_parts", small["verdict"])
    check("small_outline_not_auto", small["can_auto_layout_and_route"] is False)
    check("small_outline_suggestion", small["suggestions"] and "封装" in small["suggestions"][0])

    # Fixed holes: valid / edge violation / spacing violation / locked conflict
    good_holes = [
        {"designator": "MH1", "x": 100, "y": 100, "diameter_mil": 100},
        {"designator": "MH2", "x": 1868.5, "y": 100, "diameter_mil": 100},
        {"designator": "MH3", "x": 100, "y": 1868.5, "diameter_mil": 100},
    ]
    gh = evaluate(board, {"fixed_holes": good_holes})
    cg = _by_id(gh)
    check("fixed_holes_valid_edge", cg["fixed_hole_edge_clearance"]["status"] == "pass")
    check("fixed_holes_valid_spacing", cg["fixed_hole_spacing"]["status"] == "pass")
    check("fixed_holes_count", gh["summary"]["fixed_holes"] == 3)

    bad_edge = evaluate(board, {"fixed_holes": [{"designator": "MH1", "x": 30, "y": 30, "diameter_mil": 100}]})
    cbe = _by_id(bad_edge)
    check("hole_too_close_to_edge_block", cbe["fixed_hole_edge_clearance"]["status"] == "block")
    check("hole_edge_verdict", bad_edge["verdict"] == "need_hole_or_outline_change", bad_edge["verdict"])
    check("hole_edge_value", cbe["fixed_hole_edge_clearance"]["value"] == -20.0,
          cbe["fixed_hole_edge_clearance"]["value"])

    bad_pair = evaluate(board, {"fixed_holes": [
        {"designator": "MH1", "x": 300, "y": 300, "diameter_mil": 100},
        {"designator": "MH2", "x": 350, "y": 300, "diameter_mil": 100},
    ]})
    check("hole_pair_overlap_block", _by_id(bad_pair)["fixed_hole_spacing"]["status"] == "block")
    check("hole_pair_gap_value", _by_id(bad_pair)["fixed_hole_spacing"]["value"] == -50.0)

    locked_conflict = evaluate(board, {
        "fixed_holes": [{"designator": "MH1", "x": 1005, "y": 1245, "diameter_mil": 120}],
        "locked_refs": ["U1"],
    })
    clc = _by_id(locked_conflict)
    check("hole_vs_locked_block", clc["fixed_hole_vs_locked_parts"]["status"] == "block")
    check("hole_vs_locked_verdict", locked_conflict["verdict"] == "need_hole_or_outline_change")

    dict_holes = evaluate(board, {"fixed_holes": {"MH1": {"x": 100, "y": 100, "diameter_mil": 100}}})
    check("fixed_holes_dict_form", dict_holes["summary"]["fixed_holes"] == 1)

    # Impossible board_edge window
    bad_edge_win = evaluate(board, {"edge_constraints": [
        {"refs": ["U1"], "edge": "left", "min_distance_mil": 1800, "max_distance_mil": 1900},
    ]})
    check("edge_window_infeasible_block",
          _by_id(bad_edge_win)["edge_constraint_window"]["status"] == "block")
    check("edge_window_verdict", bad_edge_win["verdict"] == "need_hole_or_outline_change")

    # Routing capacity: 10 dense signal nets squeezed on a 400x400 1-layer board
    many = []
    for i in range(20):
        x, y = 60 + (i % 5) * 70, 60 + (i // 5) * 90
        many.append({
            "designator": f"U{i}", "device": "PART", "x": x, "y": y,
            "bbox": {"minX": x - 20, "minY": y - 20, "maxX": x + 20, "maxY": y + 20},
            "pads": [
                {"padNumber": "1", "net": "GND", "x": x - 10, "y": y, "width": 10, "height": 10},
                {"padNumber": "2", "net": f"BUS{i % 10}", "x": x + 10, "y": y, "width": 10, "height": 10},
            ],
        })
    tiny = evaluate(_rect_board(400, 400, many, layers=1), {"layers_max": 1})
    ct = _by_id(tiny)
    check("routing_capacity_block", ct["routing_capacity"]["status"] == "block", ct["routing_capacity"]["value"])
    check("routing_capacity_needs_more_layers", tiny["verdict"] == "needs_more_layers", tiny["verdict"])

    # Impedance truth table (official SI9000 back-substituted values)
    def imp_req(ohm, stack, mode="single", struct=None, max_w=20):
        t = {"net": "USB_D+", "target_ohm": ohm, "stackup": stack, "mode": mode}
        if struct:
            t["struct_type"] = struct
        return {"track_width_max_mil": max_w, "impedance_targets": [t]}

    i3313 = evaluate(board, imp_req(50, "JLC04161H-3313A"))
    ci = _by_id(i3313)["impedance_reachability"]
    check("imp_3313_50ohm_pass", ci["status"] == "pass"
          and ci["value"]["measured"][0]["required_width_mil"] == 14.37, ci["value"])
    i7628 = evaluate(board, imp_req(50, "JLC04161H-7628B"))
    ci7 = _by_id(i7628)["impedance_reachability"]
    check("imp_7628_50ohm_block", ci7["status"] == "block"
          and ci7["value"]["measured"][0]["required_width_mil"] == 39.67, ci7["value"])
    check("imp_7628_suggests_coplanar", any("17.83" in s for s in i7628["suggestions"]))
    check("imp_7628_verdict", i7628["verdict"] == "need_stackup_or_coplanar_change")
    i_coplanar = evaluate(board, imp_req(50, "JLC04161H-7628B",
                                         struct="SurfaceCoplanarWaveguideWithLowerGnd1B"))
    check("imp_7628_coplanar_pass",
          _by_id(i_coplanar)["impedance_reachability"]["status"] == "pass")
    i_diff3313 = evaluate(board, imp_req(90, "JLC04161H-3313A", mode="diff"))
    check("imp_3313_diff90_pass",
          _by_id(i_diff3313)["impedance_reachability"]["value"]["measured"][0]["required_width_mil"] == 9.16)
    i_diff7628 = evaluate(board, imp_req(90, "JLC04161H-7628B", mode="diff"))
    check("imp_7628_diff90_pass",
          _by_id(i_diff7628)["impedance_reachability"]["value"]["measured"][0]["required_width_mil"] == 18.20)
    i_unknown = evaluate(board, imp_req(100, "JLC04161H-3313A"))
    check("imp_unknown_requires_online",
          _by_id(i_unknown)["impedance_reachability"]["status"] == "warn"
          and len(_by_id(i_unknown)["impedance_reachability"]["value"]["requires_online_si9000"]) == 1)

    # All shipped offline cases must be feasible
    for name in ("case1_mcu_min", "case2_dcdc_sensor", "case3_smartcar_camera"):
        cb = _load(f"cases/{name}/board.json")
        cr = evaluate(cb)
        check(f"case_{name}_feasible", cr["verdict"] == "feasible", cr["verdict"])

    # Determinism, input immutability and strict CLI exit code
    snapshot = copy.deepcopy(board)
    r1 = evaluate(board, constraints=cons)
    r2 = evaluate(board, constraints=cons)
    check("deterministic", json.dumps(r1, sort_keys=True) == json.dumps(r2, sort_keys=True))
    check("input_immutable", board == snapshot)
    import contextlib
    import io
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        req_path = Path(td) / "req.json"
        req_path.write_text(json.dumps({"board_width_mil": 800, "board_height_mil": 800}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = gate_main(["--board", str(ROOT / "evidence/placement-priors/esp32-netlist.json"),
                            "--requirements", str(req_path), "--strict"])
            rc_ok = gate_main(["--board", str(ROOT / "evidence/placement-priors/esp32-netlist.json"),
                               "--strict"])
        check("strict_cli_blocks", rc == 2, rc)
        check("strict_cli_passes", rc_ok == 0, rc_ok)

    passed = sum(1 for r in results if r["ok"])
    return {"all_pass": passed == len(results), "passed": passed, "total": len(results), "results": results}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="write JSON report")
    a = ap.parse_args(argv)
    out = run_suite()
    txt = json.dumps(out, ensure_ascii=False, indent=2)
    if a.out:
        p = Path(a.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt + "\n", encoding="utf-8")
    else:
        print(txt)
    print(f"[test_feasibility_gate] {out['passed']}/{out['total']} passed")
    return 0 if out["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
