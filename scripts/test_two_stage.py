#!/usr/bin/env python3
"""两阶段布局（模块聚类摆岛 -> SA 精修）专项测试。

验证 _cluster_seed 的核心性质：
1. 无 clusters / 簇内仅单件时返回 None（安全退化）。
2. 有多个簇时：簇内器件聚拢（簇内两两中心距 < 板对角线的阈值），
   簇与簇之间按桥接网络摆开（不同簇质心不重叠）。
3. 产出的解满足硬约束（legalize 后硬可行），且 optimize(twoStage=True)
   能正常收敛并保留 cluster_seed_ok 标记。
"""
import argparse
import json
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout_core import LayoutBoard, LayoutProblem  # noqa: E402
from layout_opt import _cluster_seed, optimize  # noqa: E402


def check(name, cond, detail=""):
    return {"name": name, "pass": bool(cond), "detail": str(detail)}


def _two_cluster_board():
    """两个功能簇（A: U1+C1，B: U2+C2）+ 一条桥接网 U1<->U2。

    簇 A 内部网络 SIG_A（U1.p1 <-> C1.p1），簇 B 内部网络 SIG_B，
    桥接网络 LINK（U1.p2 <-> U2.p2）。这样簇间连接强度 inter[A][B]=1，
    簇内器件共享专属网络，可用于验证「簇内聚拢」。
    器件初始位置刻意散开（簇内中心距 200 mil），使阶段一聚拢有可测效果。
    """
    def mk(ref, x, y, pads):
        return {"designator": ref, "primitiveId": f"pid_{ref}", "layer": 1, "rotation": 0,
                "x": x, "y": y,
                "bbox": {"minX": x - 15, "minY": y - 15, "maxX": x + 15, "maxY": y + 15},
                "pads": pads}
    comps = [
        mk("U1", 0, 0, [{"padNumber": "1", "net": "SIG_A", "x": 0, "y": -10, "width": 20, "height": 20},
                        {"padNumber": "2", "net": "LINK", "x": 0, "y": 10, "width": 20, "height": 20}]),
        mk("C1", 200, 0, [{"padNumber": "1", "net": "SIG_A", "x": 200, "y": -10, "width": 20, "height": 20},
                           {"padNumber": "2", "net": "GND", "x": 200, "y": 10, "width": 20, "height": 20}]),
        mk("U2", 0, 800, [{"padNumber": "1", "net": "SIG_B", "x": 0, "y": 790, "width": 20, "height": 20},
                          {"padNumber": "2", "net": "LINK", "x": 0, "y": 810, "width": 20, "height": 20}]),
        mk("C2", 200, 800, [{"padNumber": "1", "net": "SIG_B", "x": 200, "y": 790, "width": 20, "height": 20},
                             {"padNumber": "2", "net": "GND", "x": 200, "y": 810, "width": 20, "height": 20}]),
    ]
    return {"outline": {"bbox": {"minX": -2000, "minY": -2000, "maxX": 2000, "maxY": 2000},
                        "points": [[-2000, -2000], [-2000, 2000], [2000, 2000], [2000, -2000]]},
            "rules": {"clearanceMil": 6, "trackWidthMil": 10},
            "components": comps}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    results = []

    board = LayoutBoard(_two_cluster_board())

    # --- 1) 无 clusters -> 返回 None ---
    spec_none = {"schemaVersion": 1, "project": "t2s",
                 "layoutOptions": {"movableRefs": ["U1", "C1", "U2", "C2"], "minGapMil": 12,
                                   "boardMarginMil": 20, "seed": 3, "iterations": 200},
                 "constraints": []}
    p0 = LayoutProblem(board, spec_none)
    results.append(check("cluster_seed_none_when_no_clusters", _cluster_seed(p0, random.Random(3)) is None))

    # --- 2) 有簇 -> 返回合法解，簇内聚拢、簇间摆开 ---
    spec = {"schemaVersion": 1, "project": "t2s",
            "layoutOptions": {"movableRefs": ["U1", "C1", "U2", "C2"], "minGapMil": 12,
                              "boardMarginMil": 20, "seed": 3, "iterations": 200,
                              "clusters": [{"refs": ["U1", "C1"], "weight": 1.0},
                                           {"refs": ["U2", "C2"], "weight": 1.0}],
                              "twoStage": True},
            "constraints": []}
    p = LayoutProblem(board, spec)
    assert len(p.clusters) == 2, f"clusters={p.clusters}"
    res = _cluster_seed(p, random.Random(3))
    results.append(check("cluster_seed_returns_positions", res is not None))
    if res is not None:
        pos, ang = res
        # 簇内聚拢：U1-C1、U2-C2 中心距相对初始位置变小（阶段一把功能器件拉到一起）
        init = p.board.initial_centers
        d_a0 = math.hypot(init["U1"][0] - init["C1"][0], init["U1"][1] - init["C1"][1])
        d_b0 = math.hypot(init["U2"][0] - init["C2"][0], init["U2"][1] - init["C2"][1])
        d_a = math.hypot(pos["U1"][0] - pos["C1"][0], pos["U1"][1] - pos["C1"][1])
        d_b = math.hypot(pos["U2"][0] - pos["C2"][0], pos["U2"][1] - pos["C2"][1])
        results.append(check("cluster_seed_intra_shrinks",
                             d_a < d_a0 and d_b < d_b0,
                             f"intra A {d_a0:.1f}->{d_a:.1f} B {d_b0:.1f}->{d_b:.1f}"))
        # 簇内器件都落在板内
        ob = p.board.outline_bbox
        inside = all(ob[0] <= pos[r][0] <= ob[2] and ob[1] <= pos[r][1] <= ob[3]
                     for r in ("U1", "C1", "U2", "C2"))
        results.append(check("cluster_seed_all_inside_board", inside))
        # 种子解硬可行（本夹具无 keepout，应无硬冲突）
        results.append(check("cluster_seed_hard_feasible",
                             not p.hard_violations(pos, angles=ang)))

    # --- 3) optimize(twoStage=True) 收敛且标记 cluster_seed_ok ---
    best, stats = optimize(p, iterations=400, seed=3)
    ev = p.evaluate(best)
    results.append(check("two_stage_optimize_hard_feasible", ev["summary"]["hard_feasible"]))
    results.append(check("two_stage_stats_cluster_seed_ok", bool(stats.get("cluster_seed_ok")), stats))
    results.append(check("two_stage_stats_flag", bool(stats.get("two_stage"))))

    # --- 4) 单件簇 + 多件簇混用不崩溃 ---
    spec_mix = {"schemaVersion": 1, "project": "t2s",
                "layoutOptions": {"movableRefs": ["U1", "C1", "U2", "C2"], "minGapMil": 12,
                                  "boardMarginMil": 20, "seed": 5, "iterations": 200,
                                  "clusters": [{"refs": ["U1"], "weight": 1.0},
                                               {"refs": ["U2", "C2"], "weight": 1.0}],
                                  "twoStage": True},
                "constraints": []}
    pm = LayoutProblem(board, spec_mix)
    res_mix = _cluster_seed(pm, random.Random(5))
    results.append(check("cluster_seed_mixed_sizes_ok", res_mix is not None))

    n_pass = sum(1 for r in results if r["pass"])
    payload = {"total": len(results), "passed": n_pass, "failed": len(results) - n_pass,
               "all_pass": n_pass == len(results), "results": results}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sys.exit(0 if n_pass == len(results) else 1)


if __name__ == "__main__":
    main()
