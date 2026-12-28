#!/usr/bin/env python3
"""约束驱动自动布局最小验证：离线硬约束合法化 + 软约束局部搜索优化器（纯标准库）。

输入：pcb dump 板快照 JSON + 通过 validate_spec 硬门禁的 layout 规范表。
输出：placement.json（兼容 apply_layout.py）、placement.svg、constraint-report.json。

硬约束：
- 锁定器件（EDA locked 或 layoutOptions.lockedRefs）与 movableRefs 之外的非子集器件绝不移动；
- 可动件 bbox 完全位于板框内且保留 boardMarginMil；
- 同层器件 bbox 间距 ≥ minGapMil（及 min_spacing 约束指定的更大间距）；
- hard=true 的 board_edge / decoupling_distance / loop_perimeter 约束必须满足。

软约束（local search 目标）：去耦距离、回路周长、soft board_edge / min_spacing 的加权代价。
"""
import argparse
import json
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout_core import (LayoutBoard, LayoutProblem, bbox_gap, render_svg,  # noqa: E402
                         sha256_file, pad_distance)
from validate_spec import validate  # noqa: E402


def legalize(problem: LayoutProblem, pos: dict, rng: random.Random, max_passes: int = 120) -> tuple[dict, bool]:
    """硬约束合法化：投影到可行盒 + 沿最小穿透轴推开冲突对；卡死时确定性随机重撒可动件。"""
    p = {r: [v[0], v[1]] for r, v in pos.items()}
    mov = problem.movable_refs
    for r in mov:
        cb = problem.box_bounds(r)
        if cb is None:
            cb = problem.bbox_interior[r]
        p[r][0] = min(max(p[r][0], cb[0]), cb[2])
        p[r][1] = min(max(p[r][1], cb[1]), cb[3])

    def conflicts(r):
        out = []
        c = problem.board.comps[r]
        nb = c.bbox_at(p[r])
        for o, oc in problem.board.comps.items():
            if o == r or oc.layer != c.layer:
                continue
            ob = oc.bbox_at(p[o])
            if bbox_gap(nb, ob) < problem.gap_req(r, o) - 1e-6:
                out.append(o)
        return out

    for _ in range(max_passes):
        bad = False
        for r in mov:
            others = conflicts(r)
            if not others:
                continue
            bad = True
            c = problem.board.comps[r]
            dx_sum, dy_sum = 0.0, 0.0
            for o in others:
                oc = problem.board.comps[o]
                req = problem.gap_req(r, o)
                dx = p[r][0] - p[o][0]
                dy = p[r][1] - p[o][1]
                need_x = (c.w + oc.w) / 2 + req - abs(dx)
                need_y = (c.h + oc.h) / 2 + req - abs(dy)
                if need_x <= 0 or need_y <= 0:
                    continue
                if need_x <= need_y:
                    sgn = 1.0 if dx > 0 else (-1.0 if dx < 0 else (1.0 if r < o else -1.0))
                    dx_sum += sgn * (need_x + 0.5)
                else:
                    sgn = 1.0 if dy > 0 else (-1.0 if dy < 0 else (1.0 if r < o else -1.0))
                    dy_sum += sgn * (need_y + 0.5)
            cb = problem.box_bounds(r)
            if cb is None:
                cb = problem.bbox_interior[r]
            p[r][0] = min(max(p[r][0] + dx_sum, cb[0]), cb[2])
            p[r][1] = min(max(p[r][1] + dy_sum, cb[1]), cb[3])
        if not bad:
            return p, not problem.hard_violations(p)

    # 兜底：对仍冲突的可动件做确定性随机合法位置重撒
    for r in mov:
        cb = problem.box_bounds(r)
        if cb is None:
            return p, False
        for _ in range(500):
            cand = [rng.uniform(cb[0], cb[2]), rng.uniform(cb[1], cb[3])]
            if problem.move_is_legal(p, r, cand):
                p[r] = cand
                break
    return p, not problem.hard_violations(p)


def optimize(problem: LayoutProblem, iterations: int | None = None, seed: int | None = None) -> tuple[dict, dict]:
    rng = random.Random(problem.seed if seed is None else seed)
    n_iter = iterations or problem.iterations
    init = {r: [v[0], v[1]] for r, v in problem.board.initial_centers.items()}
    pos, ok = legalize(problem, init, rng)
    if not ok:
        raise RuntimeError("硬约束合法化失败，无法生成满足硬约束的初始可行解")

    # 预计算可动件关联的软约束方向（用于定向拉拢候选）
    cap_target = {}
    for it in problem.constraints:
        lc = it["layout"]
        if it.get("enforce_layer") == "B" and lc["type"] in ("decoupling_distance", "loop_perimeter") and not lc.get("hard", False):
            for cap in lc["cap_refs"]:
                if cap in problem.movable_refs:
                    cap_target.setdefault(cap, []).append((lc["ic_ref"], lc["power_net"]))

    cur_cost = problem.soft_cost(pos)
    best_pos = {r: [v[0], v[1]] for r, v in pos.items()}
    best_cost = cur_cost
    accepted, improved = 0, 0
    T0, Tend = 400.0, 0.5
    active_pool = sorted(cap_target.keys()) or problem.movable_refs

    for it in range(n_iter):
        frac = it / max(1, n_iter - 1)
        temp = T0 * ((Tend / T0) ** frac)
        cand = {r: [v[0], v[1]] for r, v in pos.items()}
        # 65% 选择去耦相关器件，35% 全体可动件
        ref = rng.choice(active_pool if (cap_target and rng.random() < 0.65) else problem.movable_refs)
        if ref in cap_target and rng.random() < 0.35:
            # 定向拉拢：向目标 IC 电源焊盘附近跳变
            ic_ref, pnet = cap_target[ref][rng.randrange(len(cap_target[ref]))]
            ip = problem.board.comps[ic_ref].pads_at(cand[ic_ref], pnet)
            cp = problem.board.comps[ref].pads_at(cand[ref], pnet)
            if ip and cp:
                target_pin = min(ip, key=lambda q: math.hypot(q[0] - cand[ref][0], q[1] - cand[ref][1]))
                # 目标中心 ≈ 目标焊盘 - 电容电源焊盘相对偏移
                off_x, off_y = cp[0][0] - cand[ref][0], cp[0][1] - cand[ref][1]
                sigma = 120.0 * (1 - frac) + 15.0
                nc = [target_pin[0] - off_x + rng.gauss(0, sigma),
                      target_pin[1] - off_y + rng.gauss(0, sigma)]
            else:
                sigma = 300.0 * (1 - frac) + 10.0
                nc = [cand[ref][0] + rng.gauss(0, sigma), cand[ref][1] + rng.gauss(0, sigma)]
        else:
            # 多尺度扰动：粗 250 / 中 60 / 细 8 mil
            u = rng.random()
            sigma = (250.0 if u < 0.25 else (60.0 if u < 0.65 else 8.0)) * (1.0 - 0.6 * frac)
            nc = [cand[ref][0] + rng.gauss(0, sigma), cand[ref][1] + rng.gauss(0, sigma)]
        if not problem.move_is_legal(pos, ref, nc):
            continue
        old = cand[ref]
        cand[ref] = nc
        nc_cost = problem.soft_cost(cand)
        delta = nc_cost - cur_cost
        if delta <= 0 or rng.random() < math.exp(-delta / max(temp, 1e-9)):
            pos = cand
            cur_cost = nc_cost
            accepted += 1
            if cur_cost < best_cost - 1e-9:
                best_cost = cur_cost
                best_pos = {r: [v[0], v[1]] for r, v in pos.items()}
                improved += 1
        else:
            cand[ref] = old

    # 最后对 best_pos 做一次纯贪心细调（只接受严格更优且合法的移动）
    for sigma in (20.0, 5.0, 1.0):
        for _ in range(400):
            improved_local = False
            for ref in problem.movable_refs:
                for dx, dy in ((sigma, 0), (-sigma, 0), (0, sigma), (0, -sigma)):
                    nc = [best_pos[ref][0] + dx, best_pos[ref][1] + dy]
                    if not problem.move_is_legal(best_pos, ref, nc):
                        continue
                    trial = dict(best_pos)
                    trial[ref] = nc
                    tc = problem.soft_cost(trial)
                    if tc < best_cost - 1e-6:
                        best_pos, best_cost = trial, tc
                        improved_local = True
            if not improved_local:
                break

    stats = {"iterations": n_iter, "seed": problem.seed if seed is None else seed,
             "accepted_moves": accepted, "best_improvements": improved,
             "final_soft_cost": round(best_cost, 4)}
    return best_pos, stats


def build_placement(problem: LayoutProblem, positions: dict, spec_path: str, out_dir: Path,
                    stem: str = "placement", iterations: int | None = None, seed: int | None = None) -> dict:
    init_pos = {r: [v[0], v[1]] for r, v in problem.board.initial_centers.items()}
    before = problem.evaluate(init_pos)
    rep = problem.evaluate(positions)
    placements = []
    for ref in sorted(problem.board.comps.keys()):
        c = problem.board.comps[ref]
        cx, cy = positions[ref]
        dx, dy = cx - c.cx0, cy - c.cy0
        placements.append({
            "designator": ref, "primitiveId": c.primitiveId,
            "x": round(cx, 4), "y": round(cy, 4), "center": [round(cx, 4), round(cy, 4)],
            "rotation": c.rotation, "layer": c.layer,
            "movable": ref in problem.movable_refs,
            "locked": ref in problem.locked_refs,
            "moved": math.hypot(dx, dy) > 1e-4,
            "deltaMil": [round(dx, 4), round(dy, 4)],
        })
    placement = {
        "schemaVersion": 1, "kind": "placement",
        "coordinateSemantics": "bbox_center_translate_only",
        "boardSource": problem.board.source, "boardSha256": problem.board.sha256,
        "specSource": spec_path, "specSha256": sha256_file(spec_path) if spec_path else "",
        "movableRefs": problem.movable_refs, "lockedRefs": problem.locked_refs,
        "fixedRefs": [r for r in problem.fixed_refs if r not in problem.locked_refs],
        "placements": placements,
        "initialPositions": {r: [round(v[0], 4), round(v[1], 4)] for r, v in init_pos.items()},
        "finalPositions": {r: [round(v[0], 4), round(v[1], 4)] for r, v in positions.items()},
        "summary": rep["summary"],
        "beforeSummary": before["summary"],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    p_path = out_dir / f"{stem}.json"
    p_path.write_text(json.dumps(placement, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    render_svg(problem.board, positions, out_dir / f"{stem}.svg", problem,
               title=f"{problem.spec.get('project', 'layout')} | satisfied {rep['summary']['B_layer_satisfied']}/{rep['summary']['B_layer_constraints']} (yellow dashed: from initial)",
               prev_positions=init_pos)
    report = {
        "specOk": True, "placementsFile": str(p_path),
        "before": before, "after": rep, "optimizer": stats_global,
        "lockedPositionCheck": all(abs(positions[r][0] - init_pos[r][0]) < 1e-6 and abs(positions[r][1] - init_pos[r][1]) < 1e-6 for r in problem.locked_refs),
        "immovablePositionCheck": all(abs(positions[r][0] - init_pos[r][0]) < 1e-6 and abs(positions[r][1] - init_pos[r][1]) < 1e-6 for r in problem.immovable_refs),
    }
    r_path = out_dir / f"{stem}-constraint-report.json"
    r_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"placement": placement, "report": report, "paths": {"placement": str(p_path), "report": str(r_path), "svg": str(out_dir / f"{stem}.svg")}}


stats_global: dict = {}


def main():
    global stats_global
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", required=True, help="pcb dump 板快照 JSON")
    ap.add_argument("--spec", required=True, help="含 layout 约束的规范表 JSON")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--stem", default="placement")
    ap.add_argument("--movable", help="覆盖 movableRefs（CSV 位号），仅移动 B4 子集")
    ap.add_argument("--locked-refs", default="", help="额外视为锁定的位号 CSV（EDA 已锁定器件会自动并入）")
    ap.add_argument("--iterations", type=int)
    ap.add_argument("--seed", type=int)
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    vr = validate(spec)
    if not vr["ok"]:
        Path(args.out_dir).mkdir(parents=True, exist_ok=True)
        (Path(args.out_dir) / "gate-rejected.json").write_text(json.dumps(vr, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": False, "reason": "规范表未通过硬门禁", "errors": vr["errors"]}, ensure_ascii=False))
        sys.exit(2)
    board = LayoutBoard(json.loads(Path(args.board).read_text(encoding="utf-8")), source=str(Path(args.board).resolve()))
    movable = args.movable.split(",") if args.movable else None
    extra_locked = [x for x in args.locked_refs.split(",") if x]
    problem = LayoutProblem(board, spec, movable_refs=movable, extra_locked_refs=extra_locked)
    positions, st = optimize(problem, iterations=args.iterations, seed=args.seed)
    stats_global = st
    out = build_placement(problem, positions, str(Path(args.spec).resolve()), Path(args.out_dir), stem=args.stem)
    s = out["report"]["after"]["summary"]
    print(json.dumps({"ok": s["hard_feasible"], "optimizer": st, "summary": s,
                      "lockedPositionCheck": out["report"]["lockedPositionCheck"],
                      "immovablePositionCheck": out["report"]["immovablePositionCheck"],
                      "paths": out["paths"]}, ensure_ascii=False, indent=2))
    sys.exit(0 if s["hard_feasible"] and out["report"]["immovablePositionCheck"] else 1)


if __name__ == "__main__":
    main()
