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

    # --- 旋转与 HPWL 参数硬门禁负例 ---
    bad_case("rotationAngles_45deg_blocks", lambda s: s["layoutOptions"].update(rotationAngles=[0, 45]))
    bad_case("rotationAngles_bool_blocks", lambda s: s["layoutOptions"].update(rotationAngles=[True]))
    bad_case("rotationByRef_360_blocks", lambda s: s["layoutOptions"].update(rotationByRef={"C4": [360]}))
    bad_case("wirelengthWeight_negative_blocks", lambda s: s["layoutOptions"].update(wirelengthWeight=-1))
    bad_case("wirelengthWeight_bool_blocks", lambda s: s["layoutOptions"].update(wirelengthWeight=True))
    bad_case("fixedRotationRefs_str_blocks", lambda s: s["layoutOptions"].update(fixedRotationRefs="C4"))

    # --- 精确旋转几何（EDA y-up 逆时针 +90°：dx,dy -> -dy,dx）---
    # mini_board 中 C1 中心 (x, y+10)，pad1 偏移 (0,-10)、pad2 偏移 (0,+30)；尺寸 80x80；U9 尺寸 60x80
    c1 = bobj.comps["C1"]
    u9 = bobj.comps["U9"]
    results.append(check("rot90_pad_offset_ccw_exact",
                         abs(c1.pads_at((100, 200), "5V", 90)[0][0] - 110.0) < 1e-6 and
                         abs(c1.pads_at((100, 200), "5V", 90)[0][1] - 200.0) < 1e-6 and
                         abs(u9.pads_at((50, 60), "GND", 90)[0][0] - 30.0) < 1e-6 and
                         abs(u9.pads_at((50, 60), "GND", 90)[0][1] - 60.0) < 1e-6))
    results.append(check("rot90_swaps_non_square_size", u9.size_at(90) == (80.0, 60.0) and u9.size_at(0) == (60.0, 80.0)))

    # 旋转下 box_bounds 应随尺寸交换：硬左边窗口 400~410，w 在 90° 下为 80 → cx ∈ [ox0+400+40, ox0+410+40] = [240, 250]
    bobj_r = LayoutBoard(mini_board([(300, 500)]))
    spec_r = {
        "schemaVersion": 1, "project": "t-rot", "layoutOptions": {
            "movableRefs": ["C1"], "minGapMil": 10, "boardMarginMil": 10,
            "rotationAngles": [0, 90, 180, 270], "fixedRotationRefs": ["U9"], "wirelengthWeight": 1.0,
            "excludeNetsFromWirelength": ["GND"], "seed": 7, "iterations": 2500,
        },
        "constraints": [
            {"id": "C-ROT-001", "kind": "layout", "source": "test fixture v1.0 2026-12-28",
             "scope": "U9", "quantified_rule": "C1 左侧板边距离 400~410 mil", "priority": "P1",
             "enforce_layer": "B", "verify_command": "layout_metrics.py", "confidence": 0.95, "human_confirmed": True,
             "layout": {"type": "board_edge", "refs": ["C1"], "edge": "left", "min_distance_mil": 400, "max_distance_mil": 410, "hard": True}},
            {"id": "C-ROT-002", "kind": "layout", "source": "test fixture v1.0 2026-12-28",
             "scope": "U9", "quantified_rule": "C1 到 U9 5V 焊盘距离 <= 120 mil", "priority": "P1",
             "enforce_layer": "B", "verify_command": "layout_metrics.py", "confidence": 0.95, "human_confirmed": True,
             "layout": {"type": "decoupling_distance", "cap_refs": ["C1"], "ic_ref": "U9", "power_net": "5V", "max_distance_mil": 120, "hard": False, "weight": 2.0}},
        ],
    }
    pb_r = LayoutProblem(bobj_r, spec_r)
    results.append(check("rotation_allowed_for_C1_fixed_for_U9",
                         pb_r.allowed_angles["C1"] == [0.0, 90.0, 180.0, 270.0] and pb_r.allowed_angles["U9"] == [0.0]))
    results.append(check("box_bounds_swaps_width_at_90",
                         abs(pb_r.box_bounds("U9", 0)[0] - (-200 + 10 + 30)) < 1e-6 and
                         abs(pb_r.box_bounds("U9", 90)[0] - (-200 + 10 + 40)) < 1e-6))
    # C1 放 (160,0) 时 90° 后 pad1 (电源) 在 (160+10, 0)=(170,0)，合法且不重叠 U9
    ang_r = {r: pb_r.board.initial_angles[r] for r in bobj_r.comps}
    pos_r0 = pb_r.board.initial_centers
    in_win = [245.0, 510.0]
    results.append(check("move_is_legal_angle_param",
                         pb_r.move_is_legal(pos_r0, "C1", in_win, angle=90, angles=ang_r) and
                         not pb_r.move_is_legal(pos_r0, "C1", in_win, angle=45, angles=ang_r)))

    bp1, ba1, st1 = optimize(pb_r, iterations=2500, seed=7, return_angles=True)
    bp2, ba2, st2 = optimize(pb_r, iterations=2500, seed=7, return_angles=True)
    results.append(check("rot_optimizer_deterministic_and_legal",
                         ba1 == ba2 and bp1 == bp2 and not pb_r.hard_violations(bp1, angles=ba1)
                         and abs(ba1["U9"]) < 1e-6, f"ang={ba1}"))

    # HPWL 代价：C1 越靠近 U9（同网 5V），net_hpwl 越小且 wirelengthWeight 生效
    far_pos = {r: [v[0], v[1]] for r, v in bobj_r.comps.items() if False}
    far_pos = {r: list(v) for r, v in pb_r.board.initial_centers.items()}
    far_pos["C1"] = [500.0, 500.0]
    near_pos = dict(far_pos)
    near_pos["C1"] = [60.0, 0.0]
    results.append(check("hpwl_smaller_when_connected_parts_closer",
                         pb_r.net_hpwl(near_pos) < pb_r.net_hpwl(far_pos)))

    # 只转不移（rotation-only）写回：mock EDA 状态验证先 patch 后 center、回读角度误差为 0
    rot_state = {"locked": False, "rotation": 0, "cx": 550.0, "cy": 550.0}
    rot_calls = []
    def mock_rot_apply_cli(cmd, timeout=120):
        rot_calls.append(list(cmd))
        assert all(isinstance(x, str) for x in cmd)
        if cmd[0] == "pcb" and cmd[1] == "list":
            items = [{"designator": "C6", "primitiveId": "pidC6", "locked": rot_state["locked"],
                      "rotation": rot_state["rotation"],
                      "bbox": {"minX": rot_state["cx"] - 40, "minY": rot_state["cy"] - 40,
                               "maxX": rot_state["cx"] + 40, "maxY": rot_state["cy"] + 40}}]
            return {"cmd": cmd, "exit_code": 0, "stdout": json.dumps({"ok": True, "result": {"components": items}}), "stderr": ""}
        if cmd[0] == "pcb" and cmd[1] == "dump":
            out = Path(cmd[cmd.index("--out") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"components": [], "outline": {"bbox": {"minX": 0, "minY": 0, "maxX": 1000, "maxY": 1000}}}))
            return {"cmd": cmd, "exit_code": 0, "stdout": "ok", "stderr": ""}
        if "--patch" in cmd:
            rot_state["rotation"] = json.loads(cmd[cmd.index("--patch") + 1])["rotation"]
        if "--center" in cmd:
            rot_state["cx"] = float(cmd[cmd.index("--x") + 1])
            rot_state["cy"] = float(cmd[cmd.index("--y") + 1])
        return {"cmd": cmd, "exit_code": 0, "stdout": '{"ok":true,"result":{}}', "stderr": ""}

    with tempfile.TemporaryDirectory() as td2:
        td2 = Path(td2)
        pl_rot = {"placements": [
            {"designator": "C6", "primitiveId": "pidC6", "x": 550, "y": 550, "movable": True,
             "moved": True, "rotated": True, "locked": False, "rotation": 90},
        ], "lockedRefs": []}
        (td2 / "pl.json").write_text(json.dumps(pl_rot), encoding="utf-8")
        try:
            apply_layout.run_cli = mock_rot_apply_cli
            rc_rot = apply_layout.cmd_apply(type("A", (), {
                "placement": str(td2 / "pl.json"), "out_dir": str(td2 / "out"), "project": "P", "doc": "PCB1",
                "tolerance": 1.0, "no_lock": True})())
        finally:
            apply_layout.run_cli = orig_run_cli
        rep_rot = json.loads((td2 / "out" / "apply-report.json").read_text(encoding="utf-8"))
        results.append(check("apply_rotation_only_target_executes_and_verifies",
                             rc_rot == 0 and rep_rot["ok"] and rep_rot["maxTargetRotationErrorDeg"] == 0.0
                             and rot_state["rotation"] == 90 and len(rep_rot["modifySteps"]) == 2))

    # --- proximity_distance / keepout_zone / 负 board_edge 最小距离 ---
    bad_case("layout_proximity_missing_net_blocks",
             lambda s: s["constraints"][0].update(layout={"type": "proximity_distance", "refs": ["C1"], "target_ref": "U1", "max_distance_mil": 100}))
    bad_case("layout_keepout_zero_depth_blocks",
             lambda s: s["constraints"][0].update(layout={"type": "keepout_zone", "anchor_ref": "U1", "edge": "top", "depth_mil": 0, "refs": ["*"]}))
    bad_case("layout_board_edge_below_minus100_blocks",
             lambda s: s["constraints"][6]["layout"].update(min_distance_mil=-120))

    kb = mini_board([(500, 500)], ic_xy=(0, 0))
    kb["components"].append({
        "designator": "J1", "primitiveId": "pid_J1", "layer": 1, "rotation": 180,
        "x": 100, "y": 920, "bbox": {"minX": 0, "minY": 840, "maxX": 200, "maxY": 1000},
        "pads": [{"padNumber": "1", "net": "5V", "x": 100, "y": 940, "width": 20, "height": 20}],
    })
    # 板框上沿扩到 1300，使 J1 顶部上方的 250 mil 插拔禁布区完全位于板内
    kb["outline"] = {"bbox": {"minX": -200, "minY": -200, "maxX": 1000, "maxY": 1300},
                     "points": [[-200, -200], [-200, 1300], [1000, 1300], [1000, -200]]}
    kboard = LayoutBoard(kb)

    def kitem(cid, lay, hard=True):
        return {"id": cid, "kind": "layout", "enforce_layer": "B", "priority": "P1",
                "layout": dict({"hard": hard}, **lay)}

    prox_it = {"id": "C-PRX-001", "kind": "layout", "enforce_layer": "B", "priority": "P1",
               "layout": {"type": "proximity_distance", "refs": ["C1"], "target_ref": "J1",
                          "net": "5V", "max_distance_mil": 200, "measure": "pad"}}  # 不写 hard 验证默认软约束
    pos_far = {r: list(v) for r, v in kboard.initial_centers.items()}
    prob_far = LayoutProblem(kboard, {"constraints": [prox_it]}, movable_refs=["C1"])
    ev_far = prob_far.evaluate(pos_far)
    results.append(check("proximity_far_violated_and_soft_not_hard",
                         not ev_far["constraints"][0]["satisfied"] and ev_far["summary"]["hard_feasible"],
                         ev_far["constraints"][0].get("measured")))
    # C1 移到 J1 电源焊盘 (100, 940) 附近：C1 电源焊盘偏移 dx=0, dy=-10 → 目标中心约 (100, 950)
    pos_near = dict(pos_far)
    pos_near["C1"] = [100.0, 950.0]
    ev_near = prob_far.evaluate(pos_near)
    results.append(check("proximity_near_satisfied",
                         ev_near["constraints"][0]["satisfied"] and ev_near["constraints"][0]["measured"] <= 200,
                         ev_near["constraints"][0].get("measured")))

    ko_it = kitem("C-KOZ-001", {"type": "keepout_zone", "anchor_ref": "J1", "edge": "top",
                                "depth_mil": 250, "refs": ["*"]})
    prob_ko = LayoutProblem(kboard, {"constraints": [ko_it], "layoutOptions": {"boardMarginMil": 0}},
                            movable_refs=["C1", "J1"])
    # J1 顶边 bbox maxY=1000 → 禁区矩形 (0, 1000, 200, 1250)
    p_in = dict(pos_far)
    p_in["C1"] = [100.0, 1100.0]
    hv_in = prob_ko.hard_violations(p_in)
    results.append(check("keepout_hard_detects_intrusion_and_move_illegal",
                         "hard_constraint:C-KOZ-001" in hv_in and len(hv_in) == 1
                         and not prob_ko.move_is_legal(p_in, "C1", [110.0, 1120.0])
                         and prob_ko.move_is_legal(p_in, "C1", [350.0, 1150.0]), hv_in))
    # 移动锚定件 J1 使禁区扫到别的器件也应被拒（把 J1 右移到 x=350，禁区覆盖 C1(350,1150)）
    p_c_fixed = dict(p_in)
    p_c_fixed["C1"] = [350.0, 1150.0]
    results.append(check("keepout_anchor_move_sweeping_other_part_blocked",
                         not prob_ko.move_is_legal(p_c_fixed, "J1", [350.0, 920.0], angles=kboard.initial_angles)))

    # 优化器应能把初始落在禁区内的 C1 合法化出来（另加入硬 board_edge 避免 J1 初始贴边外矛盾）
    prob_ko_init = LayoutProblem(kboard, {"constraints": [ko_it], "layoutOptions": {"boardMarginMil": 0}},
                                 movable_refs=["C1"])
    kboard.initial_centers["C1"] = list(p_in["C1"])
    opt_res = optimize(prob_ko_init, iterations=3000, seed=7, return_angles=True)
    op, oa, _ = opt_res
    results.append(check("keepout_optimizer_legalizes_from_intrusion",
                         not prob_ko_init.hard_violations(op, angles=oa), prob_ko_init.hard_violations(op, angles=oa)))

    # 负 board_edge 用真实顶板边：临时把 outline 顶边改回 y=1000 使 d_top=0 基准清晰
    kb_edge = copy.deepcopy(kb)
    kb_edge["outline"] = {"bbox": {"minX": -200, "minY": -200, "maxX": 1000, "maxY": 1000},
                          "points": [[-200, -200], [-200, 1000], [1000, 1000], [1000, -200]]}
    eboard = LayoutBoard(kb_edge)
    oh_it = kitem("C-EDG-099", {"type": "board_edge", "refs": ["J1"], "edge": "top",
                                "min_distance_mil": -60, "max_distance_mil": 25})
    prob_oh = LayoutProblem(eboard, {"constraints": [oh_it], "layoutOptions": {"boardMarginMil": 20}},
                            movable_refs=["J1"])
    bb_oh = prob_oh.box_bounds("J1", 180)
    pos_e = dict(prob_oh.board.initial_centers)
    pos_e["J1"] = [100.0, 975.0]  # 顶边 = 975+80 = 1055 → d_top = 1000-1055 = -55 ∈ [-60, 25]
    results.append(check("negative_board_edge_overhang_bounds_and_violations",
                         bb_oh is not None and bb_oh[3] >= 979.0 and not prob_oh.hard_violations(pos_e, angles=eboard.initial_angles),
                         bb_oh))

    # --- MST 飞线与交叉惩罚 / 增量跟踪 / 网格吸附 ---
    from layout_core import _seg_proper_cross, RatsnestTracker
    results.append(check("seg_proper_cross_strict_geometry",
                         _seg_proper_cross((0, 0, 100, 100), (0, 100, 100, 0))
                         and not _seg_proper_cross((0, 0, 50, 50), (50, 50, 100, 0))
                         and not _seg_proper_cross((0, 0, 100, 0), (150, 10, 200, 10))))

    # 构造 4 器件交叉拓扑：J1 在左、H 在中（可转 0/180）、J2 在右、J3 下方引入跨网
    comps_m = [
        {"designator": "J1", "primitiveId": "pJ1", "layer": 1, "rotation": 0, "x": 100, "y": 500,
         "bbox": {"minX": 70, "minY": 380, "maxX": 130, "maxY": 620},
         "pads": [{"padNumber": "1", "net": "NA", "x": 100, "y": 580, "width": 20, "height": 20},
                  {"padNumber": "2", "net": "NB", "x": 100, "y": 420, "width": 20, "height": 20}]},
        {"designator": "H1", "primitiveId": "pH", "layer": 1, "rotation": 0, "x": 500, "y": 500,
         "bbox": {"minX": 480, "minY": 430, "maxX": 520, "maxY": 570},
         "pads": [{"padNumber": "1", "net": "NA", "x": 500, "y": 560, "width": 20, "height": 20},
                  {"padNumber": "2", "net": "NB", "x": 500, "y": 440, "width": 20, "height": 20}]},
        {"designator": "J2", "primitiveId": "pJ2", "layer": 1, "rotation": 0, "x": 900, "y": 500,
         "bbox": {"minX": 870, "minY": 380, "maxX": 930, "maxY": 620},
         "pads": [{"padNumber": "1", "net": "NA", "x": 900, "y": 580, "width": 20, "height": 20},
                  {"padNumber": "2", "net": "NB", "x": 900, "y": 420, "width": 20, "height": 20}]},
    ]
    kb_m = {"outline": {"bbox": {"minX": 0, "minY": 0, "maxX": 1000, "maxY": 1000},
                        "points": [[0, 0], [0, 1000], [1000, 1000], [1000, 0]]},
            "rules": {"clearanceMil": 6, "trackWidthMil": 10}, "components": comps_m}
    mboard = LayoutBoard(kb_m)
    mlo = {"mstWeight": 1.0, "crossingPenalty": 300.0, "rotationByRef": {"H1": [0, 180]},
           "saStartTemp": 2000, "saEndTemp": 0.5, "swapMoveRate": 0.1, "focusBias": 0.1,
           "gridSnapMil": 10, "minGapMil": 10, "boardMarginMil": 10}
    mspec = {"constraints": [], "layoutOptions": mlo}
    mprob = LayoutProblem(mboard, mspec, movable_refs=["H1"])

    # 初始 H1 强制为交叉角（两角中交叉多者），优化器应自行翻转到少交叉角
    a0, a180 = dict(mboard.initial_angles), dict(mboard.initial_angles)
    a180["H1"] = 180.0
    p_init = dict(mboard.initial_centers)
    c0 = mprob.mst_cross_metrics(p_init, a0)
    c180 = mprob.mst_cross_metrics(p_init, a180)
    bad_a = 180.0 if c180[1] > c0[1] else 0.0
    mboard.initial_angles["H1"] = bad_a
    opt_m = optimize(mprob, iterations=8000, seed=11, angles_start={"H1": bad_a}, return_angles=True)
    mp, ma, mst_stats = opt_m
    cm_init = mprob.mst_cross_metrics(mboard.initial_centers, {**mboard.initial_angles, "H1": bad_a})
    cm_opt = mprob.mst_cross_metrics(mp, ma)
    results.append(check("mst_crossing_penalty_drives_rotation_flip",
                         cm_opt[1] < cm_init[1] and abs(ma["H1"] - (0.0 if bad_a == 180.0 else 180.0)) < 1e-6,
                         {"init": (bad_a, cm_init), "opt": (ma["H1"], cm_opt)}))
    results.append(check("grid_snap_preserves_hard_feasibility",
                         abs(mp["H1"][0] % 10.0) < 1e-6 and abs(mp["H1"][1] % 10.0) < 1e-6
                         and not mprob.hard_violations(mp, angles=ma), mp))

    # 增量 RatsnestTracker 与全量 soft_cost 交叉/MST 部分严格一致（含多次未 commit 的提案）
    lo_tr = {"mstWeight": 1.7, "crossingPenalty": 230.0}
    p_tr = LayoutProblem(mboard, {"constraints": [], "layoutOptions": lo_tr}, movable_refs=["H1", "J1", "J2"])
    cur_p = dict(mboard.initial_centers)
    cur_a = dict(mboard.initial_angles)
    tr = RatsnestTracker(p_tr, cur_p, cur_a)
    rng_t = __import__("random").Random(123)
    consistent = True
    max_err = 0.0
    for step in range(120):
        refs = ["H1"] if step % 3 else ["H1", "J1"]
        cp = {r: list(v) for r, v in cur_p.items()}
        ca = dict(cur_a)
        for r in refs:
            cp[r] = [cp[r][0] + rng_t.uniform(-150, 150), cp[r][1] + rng_t.uniform(-150, 150)]
        d_inc = tr.propose_delta(cp, ca, refs)
        full_new = p_tr.soft_cost(cp, ca) - p_tr.soft_cost(cp, ca, include_wire=False)
        cur_wire_full = p_tr.soft_cost(cur_p, cur_a) - p_tr.soft_cost(cur_p, cur_a, include_wire=False)
        err = abs((tr.current_cost() + d_inc) - full_new)
        max_err = max(max_err, err)
        if err > 1e-6 or abs(full_new - (cur_wire_full + 0.0) - (tr.current_cost() - tr.current_cost())) > 1e12:
            consistent = False
        if step % 2 == 0:
            tr.commit()
            cur_p, cur_a = cp, ca
        if step % 2 == 1:
            # 丢弃上一次未 commit 的提案后，current_cost 必须仍是上次 commit 的值
            exp_cur = p_tr.soft_cost(cur_p, cur_a) - p_tr.soft_cost(cur_p, cur_a, include_wire=False)
            if abs(tr.current_cost() - exp_cur) > 1e-6:
                consistent = False
    results.append(check("ratsnest_tracker_incremental_exact_with_rollback", consistent and max_err < 1e-6, max_err))

    bad_case("layoutOptions_swapMoveRate_above_half_rejected", lambda s: s.setdefault("layoutOptions", {}).update({"swapMoveRate": 0.9}))
    bad_case("layoutOptions_saEndTemp_gt_start_rejected", lambda s: s.setdefault("layoutOptions", {}).update({"saStartTemp": 10, "saEndTemp": 50}))
    bad_case("layoutOptions_negative_crossingPenalty_rejected", lambda s: s.setdefault("layoutOptions", {}).update({"crossingPenalty": -1}))
    s_good_lo = copy.deepcopy(spec)
    s_good_lo.setdefault("layoutOptions", {}).update({"mstWeight": 1.0, "crossingPenalty": 200, "saStartTemp": 3000, "saEndTemp": 1, "swapMoveRate": 0.15, "focusBias": 0.2, "gridSnapMil": 10})
    results.append(check("layoutOptions_mst_crossing_valid_accepted", validate(s_good_lo)["ok"]))

    # --- 本轮新增能力自检：ic_refs / SoftCostTracker / padLevelMst / 原点网格 / 暖启动保持 / 新参数校验 ---
    from layout_core import SoftCostTracker
    from layout_opt import origin_grid_polish

    mb_dec = mini_board([(150, 0), (300, 200)])
    mb_dec["components"].append({
        "designator": "U8", "primitiveId": "pid_U8", "layer": 1, "rotation": 0, "x": 500, "y": 0,
        "bbox": {"minX": 470, "minY": -20, "maxX": 530, "maxY": 60},
        "pads": [
            {"padNumber": "1", "net": "5V", "x": 500, "y": 0, "width": 20, "height": 20},
            {"padNumber": "2", "net": "GND", "x": 500, "y": 40, "width": 20, "height": 20},
        ],
    })
    b_dec = LayoutBoard(mb_dec, locked_refs=["U8"])
    pos_c1_near_u8 = {r: list(v) for r, v in b_dec.initial_centers.items()}
    pos_c1_near_u8["C1"] = [420.0, 10.0]  # 把 C1 移到 U8(500,0) 附近，验证最近 IC 动态切换
    d_near_u8 = pad_distance(b_dec, "C1", ["U9", "U8"], "5V", pos_c1_near_u8)
    d_u8_only = pad_distance(b_dec, "C1", "U8", "5V", pos_c1_near_u8)
    d_u9_only = pad_distance(b_dec, "C1", "U9", "5V", pos_c1_near_u8)
    results.append(check("ic_refs_picks_nearest_among_multiple_ics",
                         abs(d_near_u8 - d_u8_only) < 1e-6 and d_u8_only < d_u9_only and d_u8_only < 100,
                         f"nearest={d_near_u8} U8={d_u8_only} U9={d_u9_only}"))

    spec_dec = {
        "schemaVersion": 1, "project": "t-decs", "layoutOptions": {
            "movableRefs": ["C1", "C2"], "minGapMil": 10, "boardMarginMil": 10,
            "rotationAngles": [0, 90, 180, 270], "fixedRotationRefs": ["U8"], "displacementWeight": 0.1,
        },
        "constraints": [
            {"id": "D1", "priority": "P1", "enforce_layer": "B",
             "layout": {"type": "decoupling_distance", "cap_refs": ["C1"], "ic_ref": "U9", "ic_refs": ["U9", "U8"],
                        "power_net": "5V", "max_distance_mil": 200, "weight": 10, "measure": "pad"}},
            {"id": "D2", "priority": "P1", "enforce_layer": "B",
             "layout": {"type": "min_spacing", "refs": ["C1", "C2"], "min_gap_mil": 40, "weight": 3}},
            {"id": "D3", "priority": "P1", "enforce_layer": "B",
             "layout": {"type": "proximity_distance", "refs": ["C2"], "target_ref": "U9", "net": "5V",
                        "max_distance_mil": 250, "weight": 5}},
        ],
    }

    # ic_refs 在合法 schema 约束上的正/负校验（借用已验证通过的 esp32 案例去耦约束做模板）
    esp_spec = json.loads((ROOT / "cases/case_esp32_fullboard/constraints.json").read_text(encoding="utf-8"))
    tpl_dec = next(copy.deepcopy(c) for c in esp_spec["constraints"] if c.get("layout", {}).get("type") == "decoupling_distance")
    s_ic_good = copy.deepcopy(esp_spec)
    dec_ok = copy.deepcopy(tpl_dec)
    dec_ok["layout"]["ic_refs"] = [dec_ok["layout"]["ic_ref"]]
    s_ic_good["constraints"] = [dec_ok]
    v_ic_good = validate(s_ic_good)
    results.append(check("decoupling_ic_refs_valid_accepted", v_ic_good["ok"], v_ic_good.get("errors")))

    # SoftCostTracker 增量与全量一致 + 未提交回滚
    import random as _rnd
    rng_s = _rnd.Random(99)
    pos0 = {"U9": [50, 50], "U8": [500, 50], "C1": [160, 50], "C2": [280, 200]}
    ang0 = {r: 0.0 for r in pos0}
    strk = SoftCostTracker(p_dec2 := LayoutProblem(b_dec, spec_dec), pos0, ang0)
    s_ok = True
    cur_p, cur_a = pos0, dict(ang0)
    for step in range(80):
        refs = ["C1"] if step % 2 == 0 else ["C2", "U8"]
        cp = {r: list(v) for r, v in cur_p.items()}
        ca = dict(cur_a)
        for r in refs:
            cp[r] = [cp[r][0] + rng_s.uniform(-90, 90), cp[r][1] + rng_s.uniform(-90, 90)]
        ca[refs[0]] = float(rng_s.choice([0, 90, 180, 270]))
        got = strk.propose_cost(cp, ca, refs)
        exp = p_dec2.soft_cost(cp, ca, include_wire=False)
        if abs(got - exp) > 1e-5:
            s_ok = False
        if step % 3 != 1:
            strk.commit()
            strk.commit()  # 幂等
            cur_p, cur_a = cp, ca
        if abs(strk.current_cost() - p_dec2.soft_cost(cur_p, cur_a, include_wire=False)) > 1e-5:
            s_ok = False
    results.append(check("soft_cost_tracker_incremental_exact_with_rollback", s_ok))

    # padLevelMst：mst 节点按独立焊盘计，排除指定电源网
    spec_pm = copy.deepcopy(spec_dec)
    spec_pm["layoutOptions"]["padLevelMst"] = True
    spec_pm["layoutOptions"]["excludeNetsFromWirelength"] = ["GND"]
    spec_pm["layoutOptions"]["mstWeight"] = 1.0
    raw_pm = mini_board([(100, 100), (320, 300)])
    p_pm = LayoutProblem(LayoutBoard(raw_pm), spec_pm)
    n_expected_pads = sum(1 for c in raw_pm["components"] for pd in c["pads"] if pd["net"] != "GND")
    n_pm_nodes = sum(len(pts) for _, _, pts in p_pm.mst_nets)
    results.append(check("pad_level_mst_uses_individual_pad_nodes",
                         getattr(p_pm, "pad_level_mst", False) and n_pm_nodes == n_expected_pads,
                         f"nodes={n_pm_nodes} expected={n_expected_pads}"))

    # origin_grid_polish：原点吸附到 5mil 网格且硬约束零违反
    raw_g = mini_board([(137.3, 42.1), (312.7, 281.9)], ic_xy=(23.7, 55.2))
    raw_g["components"].append(mb_dec["components"][-1])  # U8
    b_g = LayoutBoard(raw_g)
    p_g = LayoutProblem(b_g, spec_dec)
    gpos = {r: ([v[0] + 1.23, v[1] - 2.37] if r in p_g.movable_refs else list(v)) for r, v in b_g.initial_centers.items()}
    gang = {r: b_g.initial_angles.get(r, 0.0) for r in gpos}
    gpos2, gang2, _ = origin_grid_polish(p_g, gpos, gang, grid=5.0, passes=4)
    off_grid_bad = 0
    for r, c in b_g.comps.items():
        if r not in p_g.movable_refs:
            continue
        a = gang2.get(r, 0.0)
        off = c.rot_off(c.ox0 - c.cx0, c.oy0 - c.cy0, a)
        ox = gpos2[r][0] + off[0]
        oy = gpos2[r][1] + off[1]
        if abs(ox - round(ox / 5.0) * 5.0) > 1e-3 or abs(oy - round(oy / 5.0) * 5.0) > 1e-3:
            off_grid_bad += 1
    hv_g = p_g.hard_violations(gpos2, angles=gang2)
    results.append(check("origin_grid_polish_grid_aligned_and_hard_legal",
                         off_grid_bad == 0 and not hv_g, f"off_grid_bad={off_grid_bad} hv={hv_g}"))

    # legalize(..., allow_topology_init=False) 不被 topologyInit 重撒替换
    spec_ti = copy.deepcopy(spec_dec)
    spec_ti["layoutOptions"]["topologyInit"] = True
    p_ti = LayoutProblem(b_dec, spec_ti)
    warm_p = {r: list(v) for r, v in b_dec.initial_centers.items()}
    warm_p.update({"C1": [170.0, 60.0], "C2": [300.0, 210.0]})  # 固定件保持 initial_centers，仅微动可动件
    warm_a = {r: 0.0 for r in warm_p}
    leg_w, ok_w = legalize(p_ti, warm_p, _rnd.Random(5), angles=dict(warm_a), allow_topology_init=False)
    max_shift = max(abs(leg_w[r][0] - warm_p[r][0]) + abs(leg_w[r][1] - warm_p[r][1]) for r in warm_p)
    results.append(check("legalize_warm_start_preserves_input_positions",
                         ok_w and max_shift < 80 and not p_ti.hard_violations(leg_w, angles=warm_a),
                         f"ok={ok_w} max_shift={max_shift}"))

    # layoutOptions 新参数正/负校验 + ic_refs 负例
    bad_case("layoutOptions_pushMoveRate_above_half_rejected", lambda s: s.setdefault("layoutOptions", {}).update({"pushMoveRate": 0.6}))
    bad_case("layoutOptions_pushMaxBlockers_zero_or_bool_rejected", lambda s: s.setdefault("layoutOptions", {}).update({"pushMaxBlockers": True}))
    bad_case("layoutOptions_topologyInit_non_bool_rejected", lambda s: s.setdefault("layoutOptions", {}).update({"topologyInit": "yes"}))
    bad_case("layoutOptions_padLevelMst_non_bool_rejected", lambda s: s.setdefault("layoutOptions", {}).update({"padLevelMst": 1}))
    bad_case("layoutOptions_originGridSnap_non_bool_rejected", lambda s: s.setdefault("layoutOptions", {}).update({"originGridSnap": 0}))
    s_ic_bad = copy.deepcopy(esp_spec)
    dec_bad = copy.deepcopy(tpl_dec)
    dec_bad["layout"]["ic_refs"] = "U1"
    s_ic_bad["constraints"] = [dec_bad]
    results.append(check("decoupling_ic_refs_bad_type_rejected", not validate(s_ic_bad)["ok"]))

    # 一致性回归：move_is_legal 返回 True 的候选不得引入 outside_outline / bbox_bounds / angle 硬违规
    raw_c = mini_board([(100, 100), (320, 300)], ic_xy=(50.0, 60.0))
    # 多边形板框为 0..800，outline_bbox 外扩 5 mil 为 -5..805，模拟 Type-C 外凸 40 mil 跨过 -5 线
    raw_c["outline"] = {"bbox": {"minX": -5, "minY": -5, "maxX": 805, "maxY": 805},
                        "points": [[0, 0], [0, 800], [800, 800], [800, 0]]}
    b_c = LayoutBoard(raw_c)
    spec_c = {
        "schemaVersion": 1, "project": "t-cons", "layoutOptions": {
            "movableRefs": ["C1", "C2"], "minGapMil": 10, "boardMarginMil": 5,
            "rotationAngles": [0, 90, 180, 270], "fixedRotationRefs": ["U9"], "displacementWeight": 0.1,
        },
        "constraints": [
            {"id": "E1", "priority": "P1", "enforce_layer": "B",
             "layout": {"type": "board_edge", "refs": ["C1"], "edge": "bottom",
                        "min_distance_mil": -40, "max_distance_mil": 600, "hard": True, "weight": 1}},
        ],
    }
    p_c = LayoutProblem(b_c, spec_c)
    c_legal = True
    for py in (-46.0, -44.0, -4.0, -1.5, 2.0, 40.0):
        base_p = {r: list(v) for r, v in b_c.initial_centers.items()}
        for cx in (100.0, 300.0):
            if p_c.move_is_legal(base_p, "C1", [cx, py], angle=0, angles={r: 0.0 for r in base_p}):
                tp = {r: list(v) for r, v in base_p.items()}
                tp["C1"] = [cx, py]
                for v in p_c.hard_violations(tp, angles={r: 0.0 for r in base_p}):
                    if v.startswith(("outside_outline:", "bbox_bounds", "angle_not_allowed")):
                        c_legal = False
    # 明确超出 -40 外凸窗口的点必须不合法
    if p_c.move_is_legal({r: list(v) for r, v in b_c.initial_centers.items()}, "C1", [300.0, -60.0], angle=0, angles={r: 0.0 for r in b_c.initial_centers}):
        c_legal = False
    results.append(check("move_is_legal_consistent_with_outline_hard_violations", c_legal))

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
