#!/usr/bin/env python3
"""布局约束与自动布局最小验证离线自检（纯标准库，无需 EDA 窗口）。

用法：python3 scripts/test_layout.py [--out evidence/layout/layout-tests.json]
"""
import argparse
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apply_layout  # noqa: E402
from layout_core import (LayoutBoard, LayoutProblem, bbox_gap, edge_distance,  # noqa: E402
                         loop_perimeter, pad_distance)
from layout_opt import legalize, optimize  # noqa: E402
from validate_spec import validate  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def check(name, cond, detail=""):
    return {"name": name, "pass": bool(cond), "detail": str(detail)}


def mini_board(caps_xy, ic_xy=(0.0, 0.0), lock_refs=()):
    """构造合成测试板：1 个 IC（电源(0,0)/地(0,40) 相对中心）+ 若干 2 端去耦电容。"""
    comps = []
    ic_pads = [
        {"padNumber": "1", "net": "5V", "x": ic_xy[0], "y": ic_xy[1], "width": 20, "height": 20},
        {"padNumber": "2", "net": "GND", "x": ic_xy[0], "y": ic_xy[1] + 40, "width": 20, "height": 20},
    ]
    comps.append({"designator": "U9", "primitiveId": "pid_U9", "layer": 1, "rotation": 0,
                  "x": ic_xy[0], "y": ic_xy[1],
                  "bbox": {"minX": ic_xy[0] - 30, "minY": ic_xy[1] - 20, "maxX": ic_xy[0] + 30, "maxY": ic_xy[1] + 60},
                  "pads": ic_pads})
    for i, (x, y) in enumerate(caps_xy):
        ref = f"C{i + 1}"
        comps.append({"designator": ref, "primitiveId": f"pid_{ref}", "layer": 1, "rotation": 0,
                      "x": x, "y": y + 10,
                      "bbox": {"minX": x - 40, "minY": y - 30, "maxX": x + 40, "maxY": y + 50},
                      "pads": [
                          {"padNumber": "1", "net": "5V", "x": x, "y": y, "width": 20, "height": 20},
                          {"padNumber": "2", "net": "GND", "x": x, "y": y + 40, "width": 20, "height": 20},
                      ]})
    data = {
        "outline": {"bbox": {"minX": -200, "minY": -200, "maxX": 1000, "maxY": 1000},
                    "points": [[-200, -200], [-200, 1000], [1000, 1000], [1000, -200]]},
        "rules": {"clearanceMil": 6, "trackWidthMil": 10},
        "components": comps,
    }
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    results = []

    spec = json.loads((ROOT / "cases/case_b4_layout/constraints.json").read_text(encoding="utf-8"))
    v = validate(spec)
    results.append(check("layout_spec_pass", v["ok"] and v["stats"]["B"] == 8, v.get("stats")))

    # --- 校验器负例 ---
    def bad_case(name, mut):
        s = copy.deepcopy(spec)
        mut(s)
        r = validate(s)
        results.append(check(name, not r["ok"], ";".join(r["errors"][:2])))

    bad_case("layout_missing_obj_blocks", lambda s: (s["constraints"][0].pop("layout")))
    bad_case("layout_layer_A_blocks", lambda s: s["constraints"][0].update(enforce_layer="A"))
    bad_case("layout_eda_action_blocks", lambda s: s["constraints"][0].update(eda_action={"cmd": "pcb config track", "args": {}}))
    bad_case("layout_bool_threshold_blocks", lambda s: s["constraints"][0]["layout"].update(max_distance_mil=True))
    bad_case("layout_negative_distance_blocks", lambda s: s["constraints"][0]["layout"].update(max_distance_mil=-5))
    bad_case("layout_bad_edge_blocks", lambda s: s["constraints"][6]["layout"].update(edge="north"))
    bad_case("layout_min_gt_max_edge_blocks", lambda s: s["constraints"][6]["layout"].update(min_distance_mil=200, max_distance_mil=100))
    bad_case("layout_missing_kind_blocks", lambda s: s["constraints"][0].pop("kind"))
    bad_case("layout_min_spacing_negative_blocks", lambda s: s["constraints"][7]["layout"].update(min_gap_mil=-1))
    bad_case("layout_negative_min_spacing_ok", lambda s: s["layoutOptions"].update(minGapMil=-2))

    # --- 精确几何单测 ---
    results.append(check("bbox_gap_axis", abs(bbox_gap((0, 0, 10, 10), (30, 0, 40, 10)) - 20.0) < 1e-6))
    results.append(check("bbox_gap_diagonal", abs(bbox_gap((0, 0, 10, 10), (40, 40, 50, 50)) - 30 * (2 ** 0.5)) < 1e-6))
    results.append(check("bbox_gap_overlap_negative", abs(bbox_gap((0, 0, 20, 20), (15, 0, 40, 10)) - (-5.0)) < 1e-6))
    ob = (-100, -200, 100, 200)
    results.append(check("edge_distance_right_negY", abs(edge_distance((0, -180, 50, -150), "right", ob) - 50.0) < 1e-6))
    results.append(check("edge_distance_top_negY", abs(edge_distance((0, -180, 50, -150), "top", ob) - 350.0) < 1e-6))

    mb = mini_board([(60, 0), (600, 600)])
    bobj = LayoutBoard(mb)
    pos = bobj.initial_centers
    # IC 电源(0,0) 地(0,40)，C1 电源(60,0) 地(60,40)：回路 = 60+40+60+40 = 200 mil
    per = loop_perimeter(bobj, "U9", "C1", "5V", "GND", pos)
    results.append(check("loop_perimeter_exact_200", per is not None and abs(per - 200.0) < 1e-6, per))
    results.append(check("pad_distance_exact_60", abs(pad_distance(bobj, "C1", "U9", "5V", pos) - 60.0) < 1e-6))

    # --- 初始重叠合法化 + 锁定不动 + 局部搜索收敛 ---
    syn_spec = {
        "schemaVersion": 1, "project": "syn",
        "layoutOptions": {"movableRefs": ["C1", "C2", "C3", "U9"], "lockedRefs": ["U9"], "minGapMil": 12, "boardMarginMil": 20, "seed": 7, "iterations": 4000},
        "constraints": [{
            "id": "C-LAY-901", "kind": "layout", "source": "test source 2026-12-28 v1",
            "scope": "layout:C1,C2,C3->U9.5V", "quantified_rule": "去耦电容 5V 焊盘到 U9 的 5V 引脚距离 ≤300 mil",
            "priority": "P0", "enforce_layer": "B", "verify_command": "layout_metrics.py", "confidence": 0.95, "human_confirmed": True,
            "layout": {"type": "decoupling_distance", "cap_refs": ["C1", "C2", "C3"], "ic_ref": "U9", "power_net": "5V", "max_distance_mil": 300, "hard": False, "weight": 2.0},
        }],
    }
    results.append(check("synthetic_spec_pass", validate(syn_spec)["ok"]))
    # U9 声明在 movableRefs 但同时 locked → 必须从 movable 剔除
    congested = mini_board([(200, 200), (205, 202), (198, 204)], lock_refs=())
    bobj2 = LayoutBoard(congested, locked_refs=["U9"])
    pb2 = LayoutProblem(bobj2, syn_spec)
    results.append(check("locked_excluded_from_movable", "U9" not in pb2.movable_refs and "U9" in pb2.locked_refs))
    init2 = {r: list(v) for r, v in bobj2.initial_centers.items()}
    import random
    leg, ok = legalize(pb2, init2, random.Random(7))
    results.append(check("legalize_resolves_initial_overlap", ok and not pb2.hard_violations(leg)))
    best, _ = optimize(pb2, iterations=4000, seed=7)
    ev = pb2.evaluate(best)
    results.append(check("optimizer_congested_all_pass", ev["summary"]["hard_feasible"] and ev["summary"]["B_layer_satisfied"] == 1, ev["summary"]))
    results.append(check("optimizer_locked_never_moved", best["U9"] == init2["U9"]))
    best2, _ = optimize(pb2, iterations=4000, seed=7)
    results.append(check("optimizer_deterministic_same_seed", best == best2))

    # --- 不可行硬约束诚实失败（不伪报 pass）---
    infeas_spec = copy.deepcopy(syn_spec)
    infeas_spec["layoutOptions"]["movableRefs"] = ["C1"]
    infeas_spec["layoutOptions"]["lockedRefs"] = []
    infeas_spec["constraints"] = [
        {"id": "C-LAY-902", "kind": "layout", "source": "test source 2026-12-28 v1",
         "scope": "layout:C1@left", "quantified_rule": "C1 左边距在 50–60 mil 内",
         "priority": "P0", "enforce_layer": "B", "verify_command": "layout_metrics.py", "confidence": 0.95, "human_confirmed": True,
         "layout": {"type": "board_edge", "refs": ["C1"], "edge": "left", "min_distance_mil": 50, "max_distance_mil": 60, "hard": True}},
        {"id": "C-LAY-903", "kind": "layout", "source": "test source 2026-12-28 v1",
         "scope": "layout:C1@left2", "quantified_rule": "C1 左边距同时在 400–410 mil 内（矛盾约束）",
         "priority": "P0", "enforce_layer": "B", "verify_command": "layout_metrics.py", "confidence": 0.95, "human_confirmed": True,
         "layout": {"type": "board_edge", "refs": ["C1"], "edge": "left", "min_distance_mil": 400, "max_distance_mil": 410, "hard": True}},
    ]
    bobj3 = LayoutBoard(mini_board([(500, 500)]))
    pb3 = LayoutProblem(bobj3, infeas_spec)
    results.append(check("contradictory_hard_edge_detected_infeasible", pb3.box_bounds("C1") is None and bool(pb3.hard_violations(pb3.board.initial_centers))))

    # --- 写回锁定保护门（mock CLI，验证拒绝时不发出任何 modify）---
    fake_list = {"components": [
        {"designator": "U4", "primitiveId": "pidU4", "locked": True, "rotation": 0,
         "bbox": {"minX": 100, "minY": 100, "maxX": 200, "maxY": 200}},
        {"designator": "C6", "primitiveId": "pidC6", "locked": False, "rotation": 0,
         "bbox": {"minX": 500, "minY": 500, "maxX": 600, "maxY": 600}},
    ]}
    calls = []
    orig_run_cli = apply_layout.run_cli

    def mock_run_cli(cmd, timeout=120):
        calls.append(cmd)
        if cmd[0] == "pcb" and cmd[1] == "list":
            return {"cmd": cmd, "exit_code": 0, "stdout": json.dumps({"ok": True, "result": fake_list}), "stderr": ""}
        if cmd[0] == "pcb" and cmd[1] == "dump":
            out = Path(cmd[cmd.index("--out") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"components": fake_list["components"], "outline": {"bbox": {"minX": 0, "minY": 0, "maxX": 1000, "maxY": 1000}}}))
            return {"cmd": cmd, "exit_code": 0, "stdout": "ok", "stderr": ""}
        return {"cmd": cmd, "exit_code": 0, "stdout": '{"ok":true,"result":{}}', "stderr": ""}

    import tempfile
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        pl = {"placements": [
            {"designator": "U4", "primitiveId": "pidU4", "x": 800, "y": 800, "movable": True, "moved": True, "locked": False, "rotation": 0},
            {"designator": "C6", "primitiveId": "pidC6", "x": 400, "y": 400, "movable": True, "moved": True, "locked": False, "rotation": 0},
        ], "lockedRefs": []}
        (td / "pl.json").write_text(json.dumps(pl), encoding="utf-8")
        try:
            apply_layout.run_cli = mock_run_cli
            rc = apply_layout.cmd_apply(type("A", (), {
                "placement": str(td / "pl.json"), "out_dir": str(td / "out"), "project": "P", "doc": "PCB1",
                "tolerance": 1.0, "no_lock": False})())
        finally:
            apply_layout.run_cli = orig_run_cli
        modify_calls = [c for c in calls if "modify" in c]
        results.append(check("apply_refuses_moving_live_locked_exit2", rc == 2, f"exit={rc}"))
        results.append(check("apply_locked_guard_zero_modify_calls", len(modify_calls) == 0, f"modify calls={len(modify_calls)}"))

        # --- restore 回归测试：float 参数转字符串、先恢复 rotation 再恢复 center、锁态恢复 ---
        snap = {"components": [{"designator": "C6", "primitiveId": "pidC6", "rotation": 90,
                                 "bbox": {"minX": 110, "minY": 210, "maxX": 190, "maxY": 290}}]}
        state = {"locked": True, "rotation": 0, "cx": 900.0, "cy": 800.0}
        restore_cmds = []

        def mock_restore_cli(cmd, timeout=120):
            restore_cmds.append(list(cmd))
            assert all(isinstance(x, str) for x in cmd), f"non-str CLI arg: {cmd}"
            if cmd[0] == "pcb" and cmd[1] == "list":
                items = [{"designator": "C6", "primitiveId": "pidC6", "locked": state["locked"],
                          "rotation": state["rotation"],
                          "bbox": {"minX": state["cx"] - 40, "minY": state["cy"] - 30,
                                   "maxX": state["cx"] + 40, "maxY": state["cy"] + 30}}]
                return {"cmd": cmd, "exit_code": 0, "stdout": json.dumps({"ok": True, "result": {"components": items}}), "stderr": ""}
            if "--patch" in cmd:
                p = json.loads(cmd[cmd.index("--patch") + 1])
                state["rotation"] = p["rotation"]
            if "--center" in cmd:
                state["cx"] = float(cmd[cmd.index("--x") + 1])
                state["cy"] = float(cmd[cmd.index("--y") + 1])
            if cmd[:2] == ["pcb", "lock"]:
                state["locked"] = "--unlock" not in cmd
            return {"cmd": cmd, "exit_code": 0, "stdout": '{"ok":true,"result":{}}', "stderr": ""}

        try:
            apply_layout.run_cli = mock_restore_cli
            (td / "snap.json").write_text(json.dumps(snap), encoding="utf-8")
            rc_r = apply_layout.cmd_restore(type("A", (), {
                "positions_from": str(td / "snap.json"), "original_locked_ids": "", "project": "P", "doc": "PCB1",
                "out_dir": str(td / "rst"), "tolerance": 1.0})())
        finally:
            apply_layout.run_cli = orig_run_cli
        restore_cmds_local = [c for c in restore_cmds if "--center" in c or "--patch" in c]
        results.append(check("restore_mock_ok_and_str_args", rc_r == 0, f"rc={rc_r}"))
        results.append(check("restore_rotates_before_center",
                             len(restore_cmds_local) >= 2 and "--patch" in restore_cmds_local[0] and "--center" in restore_cmds_local[-1]))

    passed = sum(1 for r in results if r["pass"])
    out = {"passed": passed, "total": len(results), "all_pass": passed == len(results), "results": results}
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(f"LAYOUT TESTS {passed}/{len(results)} all_pass={out['all_pass']}")
    for r in results:
        if not r["pass"]:
            print("  FAIL", r["name"], r["detail"])
    sys.exit(0 if out["all_pass"] else 1)


if __name__ == "__main__":
    main()
