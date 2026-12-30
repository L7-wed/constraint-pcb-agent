#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交叉/近邻接触/扇出熵/簇引力 目标函数与几何基元测试。

覆盖 layout_core 新增的飞线质量指标：
- _seg_coords / _seg_proper_cross：严格穿越交叉判定（兼容 6 元组线段）
- _seg_min_dist / _seg_near_touch：近邻接触（软交叉）判定
- _fanout_entropy：扇出方向熵
- LayoutProblem._wiring_quality：交叉/近邻/扇出/簇引力诊断输出与随机布局区分度
"""
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from layout_core import (
    LayoutBoard,
    LayoutProblem,
    _fanout_entropy,
    _seg_coords,
    _seg_min_dist,
    _seg_near_touch,
    _seg_proper_cross,
)


def _mini_board():
    """构造一个带四个 2 脚器件的迷你板夹具（用于指标区分度验证）。"""
    def comp(des, x, y, pid):
        return {"designator": des, "primitiveId": pid, "x": x, "y": y, "rotation": 0,
                "bbox": {"minX": x, "minY": y, "maxX": x + 100, "maxY": y + 100},
                "pads": [{"net": "A", "padNumber": "1", "x": x, "y": y, "dx": 0, "dy": 0, "width": 10, "height": 10},
                         {"net": "B", "padNumber": "2", "x": x + 100, "y": y, "dx": 100, "dy": 0, "width": 10, "height": 10}]}
    return {
        "copperLayers": 2,
        "outline": {"bbox": {"minX": 0, "minY": 0, "maxX": 4000, "maxY": 4000}},
        "components": [
            comp("U1", 1000, 1000, "p1"),
            comp("U2", 2000, 1000, "p2"),
            comp("U3", 1000, 2000, "p3"),
            comp("U4", 2000, 2000, "p4"),
        ],
        "rules": {},
    }


def _mini_spec():
    return {
        "schemaVersion": 1,
        "project": "mini",
        "layoutOptions": {
            "minGapMil": 5, "boardMarginMil": 5,
            "mstWeight": 0.4, "crossingPenalty": 300,
            "nearTouchGapMil": 40, "nearTouchPenalty": 40,
            "clusterPullWeight": 1.0, "clusterPullRadiusMil": 300,
            "padLevelMst": True,
            "clusters": [{"refs": ["U1", "U2"], "weight": 1.0}],
        },
        "constraints": [],
    }


def main():
    results = []
    n_pass = n_fail = 0

    def check(name, cond, detail=""):
        nonlocal n_pass, n_fail
        if cond:
            n_pass += 1
        else:
            n_fail += 1
            results.append({"name": name, "ok": False, "detail": detail})

    # 1. 严格穿越交叉
    check("proper_cross_true", _seg_proper_cross((0, 0, 10, 10), (0, 10, 10, 0)) is True)
    check("proper_cross_false_parallel", _seg_proper_cross((0, 0, 10, 0), (5, 3, 5, 8)) is False)
    check("proper_cross_6tuple", _seg_proper_cross((0, 0, 10, 10, "A", "B"), (0, 10, 10, 0)) is True)
    check("seg_coords_6tuple", _seg_coords((0, 0, 10, 10, "A", "B")) == (0, 0, 10, 10))

    # 2. 近邻接触（软交叉）
    check("near_touch_true", _seg_near_touch((0, 0, 10, 0), (5, 3, 5, 8), 5.0) is True)
    check("near_touch_false", _seg_near_touch((0, 0, 10, 0), (5, 3, 5, 8), 2.0) is False)
    check("seg_min_dist", abs(_seg_min_dist((0, 0, 10, 0), (5, 3, 5, 8)) - 3.0) < 1e-9)

    # 3. 扇出熵
    check("fanout_entropy_single_direction_zero", _fanout_entropy([(0, 0, 10, 0, "A", "B")]) == 0.0)
    ent_4 = _fanout_entropy([(0, 0, 10, 0, "A", "B"), (0, 0, 0, 10, "A", "C"),
                             (0, 0, -10, 0, "A", "D"), (0, 0, 0, -10, "A", "E")])
    check("fanout_entropy_multi_direction_positive", ent_4 > 0.0, f"ent={ent_4}")

    # 4. wiring_quality 指标输出
    board = LayoutBoard(_mini_board())
    spec = _mini_spec()
    p = LayoutProblem(board, spec)
    pos = {r: [v[0], v[1]] for r, v in board.initial_centers.items()}
    ang = dict(board.initial_angles)
    w = p._wiring_quality(pos, ang)
    check("wiring_has_mst_len", w.get("mst_len_mil") is not None)
    check("wiring_has_cross_points_list", isinstance(w.get("cross_points"), list))
    check("wiring_has_dense_fanout", isinstance(w.get("dense_fanout_refs"), list))

    # 5. 随机打乱布局应显著增加交叉（指标区分度）
    rng = random.Random(42)
    bb = board.outline_bbox
    rand = dict(pos)
    for r in p.movable_refs:
        rand[r] = [rng.uniform(bb[0] + 100, bb[2] - 100), rng.uniform(bb[1] + 100, bb[3] - 100)]
    wr = p._wiring_quality(rand, ang)
    check("random_increases_crossings", wr["crossings"] > w["crossings"],
          f"author={w['crossings']} random={wr['crossings']}")

    # 6. 簇引力：作者(聚簇)应远小于随机(散开)
    def _clu(pos):
        t = 0.0
        for refs, wt in p.clusters:
            xs = [pos[r][0] for r in refs]; ys = [pos[r][1] for r in refs]
            cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
            for r in refs:
                d = math.hypot(pos[r][0] - cx, pos[r][1] - cy)
                if p.cluster_pull_radius > 0 and d <= p.cluster_pull_radius:
                    continue
                t += wt * (d - p.cluster_pull_radius)
        return t
    check("cluster_pull_discriminates", _clu(rand) > _clu(pos),
          f"author={_clu(pos)} random={_clu(rand)}")

    out = {
        "ok": n_fail == 0,
        "all_pass": n_fail == 0,
        "passed": n_pass,
        "failed": n_fail,
        "total": n_pass + n_fail,
        "failures": results,
    }
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    res = main()
    if args.out:
        import pathlib
        pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False))
    sys.exit(0 if res["all_pass"] else 1)
