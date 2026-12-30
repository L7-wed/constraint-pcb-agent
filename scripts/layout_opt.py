#!/usr/bin/env python3
"""约束驱动自动布局最小验证：离线硬约束合法化 + 软约束局部搜索优化器（纯标准库）。

输入：pcb dump 板快照 JSON + 通过 validate_spec 硬门禁的 layout 规范表。
输出：placement.json（兼容 apply_layout.py）、placement.svg、constraint-report.json。

硬约束：
- 锁定器件（EDA locked 或 layoutOptions.lockedRefs）与 movableRefs 之外的非子集器件绝不移动；
- 可动件 bbox 完全位于板框内（显式负边距微凸出除外）并保留 boardMarginMil；
- 同层器件 bbox 间距 ≥ minGapMil（及 min_spacing 约束指定的更大间距）；
- hard=true 的 board_edge / decoupling_distance / loop_perimeter / proximity_distance / keepout_zone 约束必须满足；
- 支持 90° 整数倍旋转（rotationAngles / rotationByRef / fixedRotationRefs）与多种线长/交叉软目标。

软目标：去耦距离（支持 ic_refs 多目标取最近，对齐官方最近 IC 电源脚口径）、回路周长、proximity_distance、
非硬 board_edge / min_spacing，以及可选 HPWL、MST 飞线总长与异网飞线交叉惩罚。
"""
import argparse
import json
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout_core import (LayoutBoard, LayoutProblem, bbox_gap, render_svg,  # noqa: E402
                         sha256_file, pad_distance, keepout_rect, keepout_targets,
                         RatsnestTracker, SoftCostTracker, constraint_hard, expand_refs, lc_ic_refs)
from validate_spec import validate  # noqa: E402


def _allowed_ok(problem: LayoutProblem, ref: str, ang: float) -> bool:
    return any(abs((ang - al) % 360.0) < 1e-5 or abs((ang - al) % 360.0 - 360.0) < 1e-5
               for al in (problem.allowed_angles.get(ref) or []))


def _build_target_maps(problem: LayoutProblem):
    cap_target, prox_target = {}, {}
    for it in problem.constraints:
        lc = it["layout"]
        if it.get("enforce_layer") != "B":
            continue
        if lc["type"] in ("decoupling_distance", "loop_perimeter") and not lc.get("hard", False):
            ics = lc_ic_refs(lc)
            for cap in lc["cap_refs"]:
                if cap in problem.movable_refs:
                    cap_target.setdefault(cap, []).append((ics, lc["power_net"]))
        elif lc["type"] == "proximity_distance" and not lc.get("hard", False):
            for pr in lc["refs"]:
                if pr in problem.movable_refs:
                    prox_target.setdefault(pr, []).append((lc["target_ref"], lc["net"]))
    return cap_target, prox_target


def _constructive_place(problem: LayoutProblem, rng: random.Random, angles: dict | None = None,
                        max_restarts: int = 8):
    """拓扑引导构造式落位：硬 board_edge 锚点与大器件优先，其余靠近已落位网络邻居/软约束目标焊盘。"""
    mov = problem.movable_refs
    cap_target, prox_target = _build_target_maps(problem)
    hard_edge_refs = set()
    for it in problem.constraints:
        lc = it.get("layout") or {}
        if lc.get("type") == "board_edge" and constraint_hard(it):
            for r in expand_refs(problem.board, lc.get("refs") or []):
                if r in mov:
                    hard_edge_refs.add(r)

    ref_nets = {}
    net_refs = {}
    for net, _, pts in problem.hpwl_nets:
        if len(pts) > 8:
            continue
        refs = sorted(set(p[0] for p in pts))
        net_refs[net] = refs
        for r in refs:
            if r in mov:
                ref_nets.setdefault(r, []).append(net)

    def _area(r):
        s = [problem.board.comps[r].size_at(a) for a in (problem.allowed_angles[r] or [problem.board.comps[r].rotation])]
        return max(w * h for w, h in s)

    for _restart in range(max_restarts):
        trial = {r: list(problem.board.initial_centers[r]) for r in problem.board.comps}
        tang = dict(angles) if angles is not None else dict(problem.board.initial_angles)
        for idx, r in enumerate(mov):
            trial[r] = [float(problem.board.outline_bbox[2] + 1000000 + idx * 200000), -1000000.0]
            allowed = problem.allowed_angles.get(r) or []
            if allowed and not _allowed_ok(problem, r, tang.get(r, problem.board.comps[r].rotation)):
                tang[r] = allowed[0]
        order = sorted(mov, key=lambda r: (0 if r in hard_edge_refs else 1,
                                           -_area(r) * rng.uniform(0.85, 1.15)))
        placed = set()
        placed_net_refs = {}
        failed = False
        for r in order:
            rc = problem.board.comps[r]
            raw_net_pad = {p["net"]: p for p in rc.pads if p["net"]}
            legal_cands = []
            for _attempt in range(900):
                ca = rng.choice(problem.allowed_angles[r]) if problem.allowed_angles[r] else tang.get(r)
                cb = problem.box_bounds(r, ca)
                if cb is None:
                    continue
                sx0, sy0, sx1, sy1 = cb
                u = rng.random()
                cand = None
                # 1) 优先靠近未落位软约束的已落位目标焊盘（如 F1001->USB、LDO->F1001）
                if u < 0.45:
                    t_pads = []
                    if r in prox_target:
                        for tref, pnet in prox_target[r]:
                            if tref in placed:
                                t_pads.append((problem.board.comps[tref].pads_at(trial[tref], pnet, tang.get(tref)), pnet))
                    if r in cap_target:
                        for ics, pnet in cap_target[r]:
                            for ir in ics:
                                if ir in placed:
                                    t_pads.append((problem.board.comps[ir].pads_at(trial[ir], pnet, tang.get(ir)), pnet))
                    if t_pads:
                        tp_list, pnet = t_pads[rng.randrange(len(t_pads))]
                        if tp_list and pnet in raw_net_pad:
                            tp = tp_list[rng.randrange(len(tp_list))]
                            pd = raw_net_pad[pnet]
                            ox, oy = rc.rot_off(pd["dx"], pd["dy"], (ca - rc.rotation) % 360.0)
                            cand = [tp[0] - ox + rng.gauss(0, 90.0), tp[1] - oy + rng.gauss(0, 90.0)]
                # 2) 靠近已落位网络邻居焊盘
                if cand is None and u < 0.85 and ref_nets.get(r):
                    nets_ok = [n for n in ref_nets[r] if placed_net_refs.get(n) and n in raw_net_pad]
                    if nets_ok:
                        net = nets_ok[rng.randrange(len(nets_ok))]
                        prs = placed_net_refs[net]
                        tref = prs[rng.randrange(len(prs))]
                        tp_list = problem.board.comps[tref].pads_at(trial[tref], net, tang.get(tref))
                        if tp_list:
                            tp = tp_list[rng.randrange(len(tp_list))]
                            pd = raw_net_pad[net]
                            ox, oy = rc.rot_off(pd["dx"], pd["dy"], (ca - rc.rotation) % 360.0)
                            cand = [tp[0] - ox + rng.gauss(0, 150.0), tp[1] - oy + rng.gauss(0, 150.0)]
                # 3) 均匀兜底（硬边锚点沿边收缩到中段 80%）
                if cand is None:
                    x0, x1, y0, y1 = sx0, sx1, sy0, sy1
                    if r in hard_edge_refs:
                        if (sy1 - sy0) < (sx1 - sx0):
                            span = sy1 - sy0
                            y0, y1 = sy0 + 0.1 * span, sy1 - 0.1 * span
                        else:
                            span = sx1 - sx0
                            x0, x1 = sx0 + 0.1 * span, sx1 - 0.1 * span
                    cand = [rng.uniform(x0, x1), rng.uniform(y0, y1)]
                if not problem.move_is_legal(trial, r, cand, angle=ca, angles=tang):
                    continue
                # 候选评分：到已落位同网络邻居中心的距离 + 软目标焊盘距离
                sc = 0.0
                for n in ref_nets.get(r, ()):
                    for pr in placed_net_refs.get(n, ()):
                        sc += math.hypot(cand[0] - trial[pr][0], cand[1] - trial[pr][1])
                for tref, pnet in prox_target.get(r, ()):
                    if tref in placed:
                        tp_list = problem.board.comps[tref].pads_at(trial[tref], pnet, tang.get(tref))
                        op = rc.pads_at(cand, pnet, ca)
                        if tp_list and op:
                            sc += 2.0 * min(math.hypot(a[0] - b[0], a[1] - b[1]) for a in op for b in tp_list)
                for ics, pnet in cap_target.get(r, ()):
                    op = rc.pads_at(cand, pnet, ca)
                    for ir in ics:
                        if ir in placed and op:
                            ip = problem.board.comps[ir].pads_at(trial[ir], pnet, tang.get(ir))
                            if ip:
                                sc += 1.5 * min(math.hypot(a[0] - b[0], a[1] - b[1]) for a in op for b in ip)
                legal_cands.append((sc, cand, ca))
                if len(legal_cands) >= 12:
                    break
            if not legal_cands:
                failed = True
                break
            legal_cands.sort(key=lambda x: x[0])
            _, bc, ba = legal_cands[rng.randrange(min(3, len(legal_cands)))]
            trial[r], tang[r] = list(bc), ba
            placed.add(r)
            for n in ref_nets.get(r, ()):
                placed_net_refs.setdefault(n, []).append(r)
        if not failed and not problem.hard_violations(trial, angles=tang):
            return trial, tang, True
    return {r: list(problem.board.initial_centers[r]) for r in problem.board.comps}, dict(problem.board.initial_angles), False


def _cluster_seed(problem: LayoutProblem, rng: random.Random, angles: dict | None = None):
    """两阶段布局·阶段一：模块聚类聚拢种子。

    关键设计：不重新发明全局摆放（板内有 keepout/机械槽/硬 board_edge 锚点，
    纯构造式摆岛极易出板或卡死），而是把每个簇内器件从原位向簇质心轻拉聚拢，
    簇质心取簇内器件 initial_centers 的均值（天然在板内、反映真实功能分布）。

    产出 (positions, angles) 交给 SA 阶段二精修：SA 从一个「功能簇已聚拢」的
    起点出发，无需再花大量退火步把散乱的去耦电容/贴身对重新拉到 IC 旁，从而
    更早收敛到「簇内紧密、簇间线长短」的低交叉局部最优。

    无 clusters 或簇内仅单件时退化为 None（调用方回落到旧初始化）。
    """
    clusters = problem.clusters
    if not clusters:
        return None
    mov = set(problem.movable_refs)

    # 1) 簇成员（只保留可动件）
    members: list[list[str]] = []
    for refs, _ in clusters:
        m = [r for r in refs if r in mov]
        if len(m) >= 2:
            members.append(m)
    if not members:
        return None

    # 2) 簇质心 = 簇内可动件初始中心均值；无簇的可动件保持原位
    pos = {r: list(problem.board.initial_centers[r]) for r in problem.board.comps}
    tang = dict(angles) if angles is not None else dict(problem.board.initial_angles)
    pull = 0.5  # 向簇质心聚拢比例（0=不动，1=完全贴质心）

    # 3) 簇内聚拢：把每个簇内器件向质心轻拉，仅当落点合法时采纳
    for m in members:
        cx = sum(pos[r][0] for r in m) / len(m)
        cy = sum(pos[r][1] for r in m) / len(m)
        for r in m:
            nx = pos[r][0] + pull * (cx - pos[r][0])
            ny = pos[r][1] + pull * (cy - pos[r][1])
            # 保证角度合法
            allowed = problem.allowed_angles.get(r) or []
            cur_a = tang.get(r, problem.board.comps[r].rotation)
            if allowed and not _allowed_ok(problem, r, cur_a):
                tang[r] = allowed[0]
            cand = [nx, ny]
            # 投影回可行盒，并做合法性检查；不合法则放弃拉近（保持原位）
            cb = problem.box_bounds(r, tang.get(r))
            if cb is not None:
                cand[0] = min(max(cand[0], cb[0]), cb[2])
                cand[1] = min(max(cand[1], cb[1]), cb[3])
            if problem.move_is_legal(pos, r, cand, angle=tang.get(r), angles=tang):
                pos[r] = cand

    return pos, tang


def legalize(problem: LayoutProblem, pos: dict, rng: random.Random, max_passes: int = 120,
             angles: dict | None = None, allow_topology_init: bool = True) -> tuple[dict, bool]:
    """硬约束合法化：拓扑构造优先（可选）→ 投影可行盒 + 最小穿透轴推开 → 构造式重撒兜底。"""
    lo = problem.spec.get("layoutOptions", {}) if isinstance(getattr(problem, "spec", None), dict) else {}
    if lo.get("topologyInit") and allow_topology_init:
        cp, ca, okc = _constructive_place(problem, rng, angles=angles, max_restarts=8)
        if okc:
            if angles is not None:
                angles.update(ca)
            return cp, True

    p = {r: [v[0], v[1]] for r, v in pos.items()}
    ang = dict(angles) if angles is not None else dict(problem.board.initial_angles)
    mov = problem.movable_refs
    for r in mov:
        allowed = problem.allowed_angles.get(r) or []
        cur_a = ang.get(r, problem.board.comps[r].rotation) % 360.0
        if allowed and not any(abs((cur_a - a) % 360.0) < 1e-5 or abs((cur_a - a) % 360.0 - 360.0) < 1e-5 for a in allowed):
            ang[r] = min(allowed, key=lambda a: min(abs(a - cur_a), 360.0 - abs(a - cur_a)))
        cb = problem.box_bounds(r, ang.get(r))
        if cb is None:
            cb = problem._interior_bounds_for(r, ang.get(r))
        p[r][0] = min(max(p[r][0], cb[0]), cb[2])
        p[r][1] = min(max(p[r][1], cb[1]), cb[3])

    def conflicts(r):
        out = []
        c = problem.board.comps[r]
        nb = c.bbox_at(p[r], ang.get(r))
        for o, oc in problem.board.comps.items():
            if o == r or oc.layer != c.layer:
                continue
            ob = oc.bbox_at(p[o], ang.get(o))
            if bbox_gap(nb, ob) < problem.gap_req(r, o) - 1e-6:
                out.append(o)
        return out

    for _ in range(max_passes):
        bad = False
        for kl in problem.hard_keepouts:
            rect = keepout_rect(problem.board, kl, p, ang)
            for r in keepout_targets(problem.board, kl):
                if r not in mov:
                    continue
                tb = problem.board.comps[r].bbox_at(p[r], ang.get(r))
                if bbox_gap(rect, tb) < -0.01:
                    placed = False
                    for _try in range(600):
                        cb = problem.box_bounds(r, ang.get(r)) or problem._interior_bounds_for(r, ang.get(r))
                        cand = [rng.uniform(cb[0], cb[2]), rng.uniform(cb[1], cb[3])]
                        ca = rng.choice(problem.allowed_angles[r]) if problem.allowed_angles[r] else ang.get(r)
                        cb2 = problem.box_bounds(r, ca)
                        if cb2 is not None:
                            cand[0] = min(max(cand[0], cb2[0]), cb2[2])
                            cand[1] = min(max(cand[1], cb2[1]), cb2[3])
                        if problem.move_is_legal(p, r, cand, angle=ca, angles=ang):
                            p[r] = cand
                            ang[r] = ca
                            placed = True
                            break
                    if not placed:
                        bad = True
        for r in mov:
            others = conflicts(r)
            if not others:
                continue
            bad = True
            c = problem.board.comps[r]
            w_r, h_r = c.size_at(ang.get(r))
            dx_sum, dy_sum = 0.0, 0.0
            for o in others:
                oc = problem.board.comps[o]
                w_o, h_o = oc.size_at(ang.get(o))
                req = problem.gap_req(r, o)
                dx = p[r][0] - p[o][0]
                dy = p[r][1] - p[o][1]
                need_x = (w_r + w_o) / 2 + req - abs(dx)
                need_y = (h_r + h_o) / 2 + req - abs(dy)
                if need_x <= 0 or need_y <= 0:
                    continue
                if need_x <= need_y:
                    sgn = 1.0 if dx > 0 else (-1.0 if dx < 0 else (1.0 if r < o else -1.0))
                    dx_sum += sgn * (need_x + 0.5)
                else:
                    sgn = 1.0 if dy > 0 else (-1.0 if dy < 0 else (1.0 if r < o else -1.0))
                    dy_sum += sgn * (need_y + 0.5)
            cb = problem.box_bounds(r, ang.get(r))
            if cb is None:
                cb = problem._interior_bounds_for(r, ang.get(r))
            p[r][0] = min(max(p[r][0] + dx_sum, cb[0]), cb[2])
            p[r][1] = min(max(p[r][1] + dy_sum, cb[1]), cb[3])
        if not bad:
            if angles is not None:
                angles.update(ang)
            return p, not problem.hard_violations(p, angles=ang)

    hard_edge_refs = set()
    for it in problem.constraints:
        lc = it.get("layout") or {}
        if lc.get("type") == "board_edge" and constraint_hard(it):
            for r in expand_refs(problem.board, lc.get("refs") or []):
                if r in mov:
                    hard_edge_refs.add(r)

    def _area(r):
        return max(problem.board.comps[r].size_at(a)[0] * problem.board.comps[r].size_at(a)[1]
                   for a in (problem.allowed_angles[r] or [problem.board.comps[r].rotation]))

    order = sorted(mov, key=lambda r: (0 if r in hard_edge_refs else 1, -_area(r)))
    for _restart in range(24):
        trial = {r: [v[0], v[1]] for r, v in p.items()}
        tang = dict(ang)
        for idx, r in enumerate(order):
            trial[r] = [float(problem.board.outline_bbox[2] + 1000000 + idx * 200000), -1000000.0]
        placed_ok = True
        for r in order:
            legal_cands = []
            for _attempt in range(1500):
                ca = rng.choice(problem.allowed_angles[r]) if problem.allowed_angles[r] else tang.get(r)
                cb = problem.box_bounds(r, ca)
                if cb is None:
                    continue
                sx0, sy0, sx1, sy1 = cb
                if r in hard_edge_refs:
                    if (sy1 - sy0) < (sx1 - sx0):
                        span = sy1 - sy0
                        sy0, sy1 = sy0 + 0.1 * span, sy1 - 0.1 * span
                    else:
                        span = sx1 - sx0
                        sx0, sx1 = sx0 + 0.1 * span, sx1 - 0.1 * span
                cand = [rng.uniform(sx0, sx1), rng.uniform(sy0, sy1)]
                if problem.move_is_legal(trial, r, cand, angle=ca, angles=tang):
                    legal_cands.append((cand, ca))
                    if len(legal_cands) >= 8:
                        break
            if legal_cands:
                best_c, best_a = legal_cands[rng.randrange(len(legal_cands))]
            else:
                placed_ok = False
                break
            trial[r], tang[r] = best_c, best_a
        if placed_ok and not problem.hard_violations(trial, angles=tang):
            if angles is not None:
                angles.update(tang)
            return trial, True
    return p, False


def optimize(problem: LayoutProblem, iterations: int | None = None, seed: int | None = None,
             angles_start: dict | None = None, return_angles: bool = False,
             positions_start: dict | None = None):
    """模拟退火 + 增量 MST/交叉与非线软约束跟踪 + 推挤式成组移动 + 多尺度贪心/互换/网格精修。

    layoutOptions 可选参数（缺省保持旧行为）：
    - mstWeight / crossingPenalty：非排除网络 MST 飞线长权重与异网交叉惩罚（默认 0）
    - saStartTemp / saEndTemp：退火起止温度（默认 400 / 0.5）
    - swapMoveRate：同层可动件两两互换中心位置提案概率（默认 0）
    - pushMoveRate / pushMaxBlockers：推挤式成组移动提案概率与最大连带移动件数（默认 0 / 10）
    - topologyInit：初始合法化优先拓扑引导构造落位（默认 false）
    - focusBias：软目标器件池采样偏置概率（默认 0.55）
    - gridSnapMil：末端网格吸附步长 mil（默认 0 不吸附；仅在不破坏硬约束时采纳）
    默认返回 (positions, stats)；return_angles=True 返回 (positions, angles, stats)。
    """
    import time
    t_start = time.time()
    lo = problem.spec.get("layoutOptions", {}) if isinstance(getattr(problem, "spec", None), dict) else {}
    sa_t0 = float(getattr(problem, "sa_t0", lo.get("saStartTemp", 400.0)) or 400.0)
    sa_tend = float(getattr(problem, "sa_tend", lo.get("saEndTemp", 0.5)) or 0.5)
    swap_rate = float(getattr(problem, "swap_rate", lo.get("swapMoveRate", 0.0)) or 0.0)
    focus_bias = float(getattr(problem, "focus_bias", lo.get("focusBias", 0.55)) or 0.0)
    grid_snap = float(getattr(problem, "grid_snap", lo.get("gridSnapMil", 0.0)) or 0.0)
    neighbor_jump = float(getattr(problem, "neighbor_jump_rate", lo.get("neighborJumpRate", 0.0)) or 0.0)
    push_rate = float(lo.get("pushMoveRate", 0.0) or 0.0)
    push_max = int(lo.get("pushMaxBlockers", 10) or 10)
    # 两阶段布局开关：layoutOptions.twoStage=true 时先聚类摆岛再 SA 精修
    two_stage = bool(getattr(problem, "two_stage", lo.get("twoStage", False)))

    rng = random.Random(problem.seed if seed is None else seed)
    n_iter = iterations or problem.iterations
    cluster_seed_ok = False
    if two_stage and not positions_start and not angles_start:
        seed_res = _cluster_seed(problem, rng)
        if seed_res is not None:
            positions_start = seed_res[0]
            angles_start = seed_res[1]
            cluster_seed_ok = True
    init = {r: [v[0], v[1]] for r, v in problem.board.initial_centers.items()}
    if positions_start:
        for r, v in positions_start.items():
            if r in init:
                init[r] = [float(v[0]), float(v[1])]
    ang = dict(problem.board.initial_angles)
    if angles_start:
        ang.update(angles_start)
    pos, ok = legalize(problem, init, rng, angles=ang, allow_topology_init=not positions_start)
    if not ok:
        raise RuntimeError("硬约束合法化失败，无法生成满足硬约束的初始可行解")
    for r in problem.board.comps:
        if r in problem.immovable_refs or not problem.move_is_legal(pos, r, pos[r], angle=ang.get(r), angles=ang):
            ang[r] = problem.board.initial_angles[r]

    cap_target, prox_target = _build_target_maps(problem)

    tracker = RatsnestTracker(problem, pos, ang)
    use_inc = tracker.enabled
    soft_tr = SoftCostTracker(problem, pos, ang)
    cur_cost = soft_tr.current_cost() + tracker.current_cost()
    if not use_inc:
        cur_cost = problem.soft_cost(pos, ang)
    best_pos = {r: [v[0], v[1]] for r, v in pos.items()}
    best_ang = dict(ang)
    best_cost = cur_cost
    accepted, improved, angle_accepted, swap_accepted, push_accepted = 0, 0, 0, 0, 0
    adaptive_focus = bool(getattr(problem, "adaptive_focus", lo.get("adaptiveFocus", False)))
    bad_focus_refs: list[str] = []

    def refresh_bad_refs(pos_cur, ang_cur):
        if not adaptive_focus:
            return []
        ev_b = problem.evaluate(pos_cur, angles=ang_cur)
        out = set()
        lc_by_id = {it["id"]: it["layout"] for it in problem.constraints if it.get("kind") == "layout"}
        for r in ev_b["constraints"]:
            if r.get("enforce_layer") != "B" or r.get("satisfied"):
                continue
            lc = lc_by_id.get(r["id"], {})
            for cr in (lc.get("refs") or []):
                if cr in problem.movable_refs:
                    out.add(cr)
            for cr in (lc.get("cap_refs") or []):
                if cr in problem.movable_refs:
                    out.add(cr)
        return sorted(out)

    T0, Tend = sa_t0, sa_tend
    active_pool = sorted(set(cap_target) | set(prox_target)) or problem.movable_refs
    same_layer_pairs = []
    if swap_rate > 0:
        mv = problem.movable_refs
        for i, r1 in enumerate(mv):
            for r2 in mv[i + 1:]:
                if problem.board.comps[r1].layer == problem.board.comps[r2].layer:
                    same_layer_pairs.append((r1, r2))

    # 推挤保护集：不可动件与带硬 board_edge 的机械锚点（避免推挤把连接器推离板边）
    push_protected = set(problem.immovable_refs)
    for it in problem.constraints:
        lc = it.get("layout") or {}
        if lc.get("type") == "board_edge" and constraint_hard(it):
            for r in expand_refs(problem.board, lc.get("refs") or []):
                push_protected.add(r)

    def eval_candidate(cand_pos, cand_ang, refs):
        sc = soft_tr.propose_cost(cand_pos, cand_ang, refs)
        if use_inc:
            dw = tracker.propose_delta(cand_pos, cand_ang, refs)
            return sc + tracker.current_cost() + dw, sc
        return problem.soft_cost(cand_pos, cand_ang), sc

    def commit_candidate(cand_pos, cand_ang, nc_cost):
        nonlocal pos, ang, cur_cost
        if use_inc:
            tracker.commit()
        soft_tr.commit()
        pos, ang = cand_pos, cand_ang
        cur_cost = nc_cost

    def record_best():
        nonlocal best_cost, best_pos, best_ang, improved
        if cur_cost < best_cost - 1e-9:
            best_cost = cur_cost
            best_pos = {r: [v[0], v[1]] for r, v in pos.items()}
            best_ang = dict(ang)
            improved += 1

    def push_proposal(ref, nc, new_a):
        cb = problem.box_bounds(ref, new_a)
        if cb is None or not (cb[0] - 1e-6 <= nc[0] <= cb[2] + 1e-6 and cb[1] - 1e-6 <= nc[1] <= cb[3] + 1e-6):
            return None
        tpos = {r: list(v) for r, v in pos.items()}
        tang = dict(ang)
        tpos[ref] = [nc[0], nc[1]]
        tang[ref] = new_a
        rc = problem.board.comps[ref]
        rb0 = rc.bbox_at(tpos[ref], new_a)
        for pr in push_protected:
            if problem.board.comps[pr].layer == rc.layer:
                pb = problem.board.comps[pr].bbox_at(tpos[pr], tang.get(pr))
                if bbox_gap(rb0, pb) < problem.gap_req(ref, pr) - 1e-6:
                    return None
        pinned = push_protected | {ref}
        mv = problem.movable_refs
        for _pass in range(30):
            bboxes = {r: problem.board.comps[r].bbox_at(tpos[r], tang.get(r)) for r in mv}
            overlaps = []
            for i, r1 in enumerate(mv):
                for r2 in mv[i + 1:]:
                    if problem.board.comps[r1].layer != problem.board.comps[r2].layer:
                        continue
                    if bbox_gap(bboxes[r1], bboxes[r2]) < problem.gap_req(r1, r2) - 1e-6:
                        overlaps.append((r1, r2))
            if not overlaps:
                break
            push_vec = {r: [0.0, 0.0] for r in mv if r not in pinned}
            for r1, r2 in overlaps:
                if r1 not in pinned and r2 in pinned:
                    pairs = ((r1, r2),)
                elif r2 not in pinned and r1 in pinned:
                    pairs = ((r2, r1),)
                elif r1 not in pinned and r2 not in pinned:
                    pairs = ((r1, r2), (r2, r1))
                else:
                    return None
                for dst, src in pairs:
                    w_d, h_d = problem.board.comps[dst].size_at(tang.get(dst))
                    w_s, h_s = problem.board.comps[src].size_at(tang.get(src))
                    dx = tpos[dst][0] - tpos[src][0]
                    dy = tpos[dst][1] - tpos[src][1]
                    req = problem.gap_req(dst, src)
                    need_x = (w_d + w_s) / 2 + req + 3.0 - abs(dx)
                    need_y = (h_d + h_s) / 2 + req + 3.0 - abs(dy)
                    if need_x <= 0 or need_y <= 0:
                        continue
                    if need_x < need_y:
                        sgn = 1.0 if dx > 0 else (-1.0 if dx < 0 else (1.0 if dst < src else -1.0))
                        push_vec[dst][0] += sgn * need_x
                    else:
                        sgn = 1.0 if dy > 0 else (-1.0 if dy < 0 else (1.0 if dst < src else -1.0))
                        push_vec[dst][1] += sgn * need_y
            applied = False
            for r, (px, py) in push_vec.items():
                if abs(px) < 1e-9 and abs(py) < 1e-9:
                    continue
                cb_r = problem.box_bounds(r, tang.get(r)) or problem._interior_bounds_for(r, tang.get(r))
                nx = min(max(tpos[r][0] + px, cb_r[0]), cb_r[2])
                ny = min(max(tpos[r][1] + py, cb_r[1]), cb_r[3])
                tpos[r] = [nx, ny]
                applied = True
            if not applied:
                return None
        chg = [r for r in mv if tpos[r] != pos[r] or tang.get(r) != ang.get(r)]
        if ref not in chg or len(chg) > push_max:
            return None
        if problem.hard_violations(tpos, angles=tang):
            return None
        return tpos, tang, chg

    for it in range(n_iter):
        frac = it / max(1, n_iter - 1)
        temp = T0 * ((Tend / T0) ** frac)
        if adaptive_focus and it % 250 == 0:
            bad_focus_refs = refresh_bad_refs(pos, ang)

        # 推挤式成组移动提案：目标件跳到目标附近，连带推开非锚点阻挡邻居
        if push_rate > 0 and rng.random() < push_rate:
            if adaptive_focus and bad_focus_refs and rng.random() < 0.55:
                ref = bad_focus_refs[rng.randrange(len(bad_focus_refs))]
            elif (cap_target or prox_target) and rng.random() < 0.75:
                ref = active_pool[rng.randrange(len(active_pool))]
            else:
                ref = rng.choice(problem.movable_refs)
            cur_a = ang[ref]
            new_a = cur_a
            if len(problem.allowed_angles[ref]) > 1 and rng.random() < 0.5:
                new_a = rng.choice(problem.allowed_angles[ref])
            rc = problem.board.comps[ref]
            t_pads, t_net = [], None
            for tref, pnet in prox_target.get(ref, ()):
                tp = problem.board.comps[tref].pads_at(pos[tref], pnet, ang.get(tref))
                op = rc.pads_at(pos[ref], pnet, cur_a)
                if tp and op:
                    t_pads.append((tp, op, pnet))
            for ics, pnet in cap_target.get(ref, ()):
                ir = ics[rng.randrange(len(ics))]
                tp = problem.board.comps[ir].pads_at(pos[ir], pnet, ang.get(ir))
                op = rc.pads_at(pos[ref], pnet, cur_a)
                if tp and op:
                    t_pads.append((tp, op, pnet))
            if t_pads and rng.random() < 0.85:
                tp, op, _pn = t_pads[rng.randrange(len(t_pads))]
                # 用 new_a 重算自身焊盘偏移
                pd0 = [p for p in rc.pads if p["net"] == _pn][0]
                ox, oy = rc.rot_off(pd0["dx"], pd0["dy"], (new_a - rc.rotation) % 360.0)
                anchor = tp[rng.randrange(len(tp))]
                sig = (90.0, 45.0, 25.0, 160.0)[it % 4]
                nc = [anchor[0] - ox + rng.gauss(0, sig), anchor[1] - oy + rng.gauss(0, sig)]
            else:
                sig = 120.0 * (1.0 - 0.5 * frac)
                nc = [pos[ref][0] + rng.gauss(0, sig), pos[ref][1] + rng.gauss(0, sig)]
            prop = push_proposal(ref, nc, new_a)
            if prop is None:
                continue
            cand_pos, cand_ang, chg_refs = prop
            nc_cost, _ = eval_candidate(cand_pos, cand_ang, chg_refs)
            delta = nc_cost - cur_cost
            if delta <= 0 or rng.random() < math.exp(-delta / max(temp, 1e-9)):
                commit_candidate(cand_pos, cand_ang, nc_cost)
                accepted += 1
                push_accepted += 1
                if abs(new_a - cur_a) > 1e-6:
                    angle_accepted += 1
                record_best()
            continue

        # 位置互换提案（直接交换两可动件中心，跨障碍由 move_is_legal 逐步校验）
        if same_layer_pairs and rng.random() < swap_rate:
            r1, r2 = rng.choice(same_layer_pairs)
            n1, n2 = [pos[r2][0], pos[r2][1]], [pos[r1][0], pos[r1][1]]
            if not problem.move_is_legal(pos, r1, n1, angle=ang[r1], angles=ang):
                continue
            mid = dict(pos)
            mid[r1] = n1
            if not problem.move_is_legal(mid, r2, n2, angle=ang[r2], angles=ang):
                continue
            cand_pos = dict(pos)
            cand_pos[r1], cand_pos[r2] = n1, n2
            cand_ang = dict(ang)
            nc_cost, _ = eval_candidate(cand_pos, cand_ang, [r1, r2])
            delta = nc_cost - cur_cost
            if delta <= 0 or rng.random() < math.exp(-delta / max(temp, 1e-9)):
                commit_candidate(cand_pos, cand_ang, nc_cost)
                accepted += 1
                swap_accepted += 1
                record_best()
            continue

        if adaptive_focus and bad_focus_refs and rng.random() < max(focus_bias, 0.55):
            ref = bad_focus_refs[rng.randrange(len(bad_focus_refs))]
        else:
            ref = rng.choice(active_pool if ((cap_target or prox_target) and rng.random() < focus_bias) else problem.movable_refs)
        cur_a = ang[ref]
        new_a = cur_a
        if len(problem.allowed_angles[ref]) > 1 and rng.random() < 0.12:
            new_a = rng.choice([a for a in problem.allowed_angles[ref] if abs(a - cur_a) > 1e-6] or [cur_a])

        if neighbor_jump > 0 and ref in problem.net_neighbors and rng.random() < neighbor_jump:
            tref, nnet = problem.net_neighbors[ref][rng.randrange(len(problem.net_neighbors[ref]))]
            tp_list = problem.board.comps[tref].pads_at(pos[tref], nnet, ang.get(tref))
            raw_n = [pd for pd in problem.board.comps[ref].pads if pd["net"] == nnet]
            if tp_list and raw_n:
                pd0 = raw_n[rng.randrange(len(raw_n))]
                off_x, off_y = problem.board.comps[ref].rot_off(pd0["dx"], pd0["dy"], (new_a - problem.board.comps[ref].rotation) % 360.0)
                tp = tp_list[rng.randrange(len(tp_list))]
                sigma_n = 90.0 * (1 - frac) + 15.0
                nc = [tp[0] - off_x + rng.gauss(0, sigma_n), tp[1] - off_y + rng.gauss(0, sigma_n)]
            else:
                nc = [pos[ref][0] + rng.gauss(0, 200.0), pos[ref][1] + rng.gauss(0, 200.0)]
        elif ref in cap_target and rng.random() < 0.3:
            ics, pnet = cap_target[ref][rng.randrange(len(cap_target[ref]))]
            ir = ics[rng.randrange(len(ics))]
            ip = problem.board.comps[ir].pads_at(pos[ir], pnet, ang.get(ir))
            pc = problem.board.comps[ref]
            raw = [p for p in pc.pads if p["net"] == pnet]
            if ip and raw:
                p0 = raw[0]
                off_x, off_y = pc.rot_off(p0["dx"], p0["dy"], (new_a - pc.rotation) % 360.0)
                target_pin = min(ip, key=lambda q: math.hypot(q[0] - (pos[ref][0] + off_x), q[1] - (pos[ref][1] + off_y)))
                sigma = 90.0 * (1 - frac) + 12.0
                nc = [target_pin[0] - off_x + rng.gauss(0, sigma), target_pin[1] - off_y + rng.gauss(0, sigma)]
            else:
                sigma = 300.0 * (1 - frac) + 10.0
                nc = [pos[ref][0] + rng.gauss(0, sigma), pos[ref][1] + rng.gauss(0, sigma)]
        elif ref in prox_target and rng.random() < (0.6 if (adaptive_focus and ref in bad_focus_refs) else 0.35):
            tref, pnet = prox_target[ref][rng.randrange(len(prox_target[ref]))]
            tp = problem.board.comps[tref].pads_at(pos[tref], pnet, ang.get(tref))
            sigma = 160.0 * (1 - frac) + 18.0
            anchor = tp[rng.randrange(len(tp))] if tp else pos[tref]
            nc = [anchor[0] + rng.gauss(0, sigma), anchor[1] + rng.gauss(0, sigma)]
        else:
            u = rng.random()
            sigma = (300.0 if u < 0.25 else (65.0 if u < 0.62 else 8.0)) * (1.0 - 0.6 * frac)
            if abs(new_a - cur_a) > 1e-6:
                sigma = max(sigma, 40.0)
            nc = [pos[ref][0] + rng.gauss(0, sigma), pos[ref][1] + rng.gauss(0, sigma)]

        if not problem.move_is_legal(pos, ref, nc, angle=new_a, angles=ang):
            continue
        cand_pos = dict(pos)
        cand_pos[ref] = nc
        cand_ang = dict(ang)
        cand_ang[ref] = new_a
        nc_cost, _ = eval_candidate(cand_pos, cand_ang, [ref])
        delta = nc_cost - cur_cost
        if delta <= 0 or rng.random() < math.exp(-delta / max(temp, 1e-9)):
            commit_candidate(cand_pos, cand_ang, nc_cost)
            accepted += 1
            if abs(new_a - cur_a) > 1e-6:
                angle_accepted += 1
            record_best()

    # 贪心细调：重建增量跟踪器到最优状态
    pos = {r: [v[0], v[1]] for r, v in best_pos.items()}
    ang = dict(best_ang)
    tracker = RatsnestTracker(problem, pos, ang)
    use_inc = tracker.enabled
    soft_tr = SoftCostTracker(problem, pos, ang)
    cur_cost = soft_tr.current_cost() + tracker.current_cost() if use_inc else problem.soft_cost(pos, ang)
    best_cost = cur_cost

    def try_one(rp, ra, refs):
        nonlocal best_cost
        tc, _ = eval_candidate(rp, ra, refs)
        if tc < best_cost - 1e-6:
            if use_inc:
                tracker.commit()
            soft_tr.commit()
            best_cost = tc
            return True
        return False

    for sigma in (20.0, 5.0, 1.0):
        for _ in range(300):
            improved_local = False
            for ref in problem.movable_refs:
                if len(problem.allowed_angles[ref]) > 1:
                    for ca in problem.allowed_angles[ref]:
                        if abs(ca - ang[ref]) < 1e-6:
                            continue
                        if problem.move_is_legal(pos, ref, pos[ref], angle=ca, angles=ang):
                            trial_a = dict(ang)
                            trial_a[ref] = ca
                            if try_one(pos, trial_a, [ref]):
                                ang = trial_a
                                improved_local = True
                for dx, dy in ((sigma, 0), (-sigma, 0), (0, sigma), (0, -sigma)):
                    nc = [pos[ref][0] + dx, pos[ref][1] + dy]
                    if not problem.move_is_legal(pos, ref, nc, angle=ang[ref], angles=ang):
                        continue
                    trial = dict(pos)
                    trial[ref] = nc
                    if try_one(trial, ang, [ref]):
                        pos = trial
                        improved_local = True
            if not improved_local:
                break

    # 成对位置交换贪心精修
    greedy_swap_passes = int(getattr(problem, "greedy_swap_passes", lo.get("greedySwapPasses", 0)) or 0)
    if greedy_swap_passes > 0:
        tracker = RatsnestTracker(problem, pos, ang)
        use_inc = tracker.enabled
        soft_tr = SoftCostTracker(problem, pos, ang)
        best_cost = soft_tr.current_cost() + tracker.current_cost() if use_inc else problem.soft_cost(pos, ang)
        for _pass in range(greedy_swap_passes):
            improved_swap = False
            mv = problem.movable_refs
            for i, r1 in enumerate(mv):
                for r2 in mv[i + 1:]:
                    if problem.board.comps[r1].layer != problem.board.comps[r2].layer:
                        continue
                    w1, h1 = problem.board.comps[r1].size_at(ang[r1])
                    w2, h2 = problem.board.comps[r2].size_at(ang[r2])
                    a1, a2 = w1 * h1, w2 * h2
                    if max(a1, a2) > 2.5 * min(a1, a2):
                        continue
                    n1, n2 = [pos[r2][0], pos[r2][1]], [pos[r1][0], pos[r1][1]]
                    if not problem.move_is_legal(pos, r1, n1, angle=ang[r1], angles=ang):
                        continue
                    mid = dict(pos)
                    mid[r1] = n1
                    if not problem.move_is_legal(mid, r2, n2, angle=ang[r2], angles=ang):
                        continue
                    trial = dict(pos)
                    trial[r1], trial[r2] = n1, n2
                    tc, _ = eval_candidate(trial, ang, [r1, r2])
                    if tc < best_cost - 1e-6:
                        if use_inc:
                            tracker.commit()
                        soft_tr.commit()
                        pos, best_cost = trial, tc
                        improved_swap = True
            if not improved_swap:
                break

    # 末端网格吸附：originGridSnap 时按器件原点对齐并做网格约束坐标下降（保护去耦/交叉代价）
    if grid_snap > 0 and bool(lo.get("originGridSnap", False)):
        pos, ang, g_cost = origin_grid_polish(problem, pos, ang, grid=grid_snap)
    # 兼容原行为：originGridSnap=False 时沿用 bbox 中心网格吸附
    elif grid_snap > 0:
        snapped = {r: [v[0], v[1]] for r, v in pos.items()}
        for _pass in range(2):
            moved_grid = 0
            for ref in sorted(problem.movable_refs, key=lambda r: rng.random()):
                c = problem.board.comps[ref]
                rel_x, rel_y = c.rot_off(c.ox0 - c.cx0, c.oy0 - c.cy0, (ang[ref] - c.rotation) % 360.0)
                cur_ox, cur_oy = snapped[ref][0] + rel_x, snapped[ref][1] + rel_y
                gx0 = round(cur_ox / grid_snap) * grid_snap
                gy0 = round(cur_oy / grid_snap) * grid_snap
                best_p = snapped[ref]
                best_grid_cost = best_cost
                best_key = None
                cand_pts = [((gx0 + kx * grid_snap) - rel_x, (gy0 + ky * grid_snap) - rel_y)
                            for kx in (-1, 0, 1) for ky in (-1, 0, 1)]
                cand_pts.sort(key=lambda p: math.hypot(p[0] - snapped[ref][0], p[1] - snapped[ref][1]))
                for cx, cy in cand_pts:
                    if problem.move_is_legal(snapped, ref, [cx, cy], angle=ang[ref], angles=ang):
                        trial = dict(snapped)
                        trial[ref] = [cx, cy]
                        tc, _ = eval_candidate(trial, ang, [ref])
                        if tc <= best_cost + grid_snap * 2.0:
                            key = (round(tc, 6), math.hypot(cx - snapped[ref][0], cy - snapped[ref][1]))
                            if best_key is None or key < best_key:
                                best_key, best_p, best_grid_cost = key, [round(cx, 4), round(cy, 4)], tc
                if best_key is not None and (abs(best_p[0] - snapped[ref][0]) > 1e-6 or abs(best_p[1] - snapped[ref][1]) > 1e-6):
                    snapped[ref] = best_p
                    if use_inc:
                        tracker.commit()
                    soft_tr.commit()
                    best_cost = best_grid_cost
                    moved_grid += 1
            if moved_grid == 0:
                break
        if not problem.hard_violations(snapped, angles=ang):
            pos = snapped

    best_pos, best_ang = pos, ang
    final_cost = problem.soft_cost(best_pos, best_ang)
    stats = {"iterations": n_iter, "seed": problem.seed if seed is None else seed,
             "accepted_moves": accepted, "angle_accepted_moves": angle_accepted,
             "swap_accepted_moves": swap_accepted, "push_accepted_moves": push_accepted,
             "best_improvements": improved,
             "runtime_sec": round(time.time() - t_start, 3),
             "final_soft_cost": round(final_cost, 4),
             "two_stage": bool(two_stage), "cluster_seed_ok": bool(cluster_seed_ok)}
    if return_angles:
        return best_pos, best_ang, stats
    return best_pos, stats


def origin_grid_polish(problem: LayoutProblem, positions: dict, angles: dict, grid: float = 5.0,
                       passes: int = 6):
    """先就近把器件原点吸附到 grid 整数倍，再在该网格上按严格软代价下降做坐标/旋转精修。

    坐标均为 bbox 中心；通过 Comp.ox0/oy0 的旋转偏移换算，使 EDA 内锚点 origin 落在网格上。
    返回 (positions, angles, final_full_soft_cost)，保证硬约束完全满足。
    """
    pos = {r: list(v) for r, v in positions.items()}
    ang = dict(angles)
    tracker = RatsnestTracker(problem, pos, ang)
    use_inc = tracker.enabled
    soft = SoftCostTracker(problem, pos, ang)

    def origin_rel(ref):
        c = problem.board.comps[ref]
        return c.rot_off(c.ox0 - c.cx0, c.oy0 - c.cy0, (ang[ref] - c.rotation) % 360.0)

    def eval_c(cand_pos, cand_ang, refs):
        sc = soft.propose_cost(cand_pos, cand_ang, refs)
        if use_inc:
            dw = tracker.propose_delta(cand_pos, cand_ang, refs)
            return sc + tracker.current_cost() + dw, sc
        return problem.soft_cost(cand_pos, cand_ang), sc

    def commit(cand_pos, cand_ang, tc):
        nonlocal pos, ang
        if use_inc:
            tracker.commit()
        soft.commit()
        pos, ang = cand_pos, cand_ang

    rng = random.Random(12345)
    # 阶段 1：最小位移就近吸附到原点网格
    for _ in range(3):
        moved = 0
        for ref in sorted(problem.movable_refs, key=lambda r: rng.random()):
            rx, ry = origin_rel(ref)
            ox, oy = pos[ref][0] + rx, pos[ref][1] + ry
            gx0, gy0 = round(ox / grid) * grid, round(oy / grid) * grid
            cand = []
            for kx in (-1, 0, 1):
                for ky in (-1, 0, 1):
                    cx, cy = round((gx0 + kx * grid) - rx, 4), round((gy0 + ky * grid) - ry, 4)
                    if problem.move_is_legal(pos, ref, [cx, cy], angle=ang[ref], angles=ang):
                        cand.append((math.hypot(cx - pos[ref][0], cy - pos[ref][1]), [cx, cy]))
            if cand:
                cand.sort(key=lambda x: x[0])
                pt = cand[0][1]
                if abs(pt[0] - pos[ref][0]) > 1e-6 or abs(pt[1] - pos[ref][1]) > 1e-6:
                    trial = dict(pos)
                    trial[ref] = pt
                    eval_c(trial, ang, [ref])
                    commit(trial, ang, 0)
                    moved += 1
        if moved == 0:
            break

    # 阶段 2：网格约束贪心精修（只移动到另一个合法原点网格点且严格降低总代价）
    tracker = RatsnestTracker(problem, pos, ang)
    use_inc = tracker.enabled
    soft = SoftCostTracker(problem, pos, ang)
    cur_cost = soft.current_cost() + (tracker.current_cost() if use_inc else 0.0)
    if not use_inc:
        cur_cost = problem.soft_cost(pos, ang)

    for _pass in range(passes):
        improved = False
        for ref in sorted(problem.movable_refs):
            # 角度调整：保持原点位置不变（新角度下原点到 bbox 中心偏移改变），且原点网格不破坏
            for ca in problem.allowed_angles[ref]:
                if abs(ca - ang[ref]) < 1e-6:
                    continue
                c = problem.board.comps[ref]
                ox_now, oy_now = pos[ref][0] + c.rot_off(c.ox0 - c.cx0, c.oy0 - c.cy0, (ang[ref] - c.rotation) % 360.0)[0], \
                                 pos[ref][1] + c.rot_off(c.ox0 - c.cx0, c.oy0 - c.cy0, (ang[ref] - c.rotation) % 360.0)[1]
                nrx, nry = c.rot_off(c.ox0 - c.cx0, c.oy0 - c.cy0, (ca - c.rotation) % 360.0)
                nc = [round(ox_now - nrx, 4), round(oy_now - nry, 4)]
                if problem.move_is_legal(pos, ref, nc, angle=ca, angles=ang):
                    trial = dict(pos)
                    trial_a = dict(ang)
                    trial[ref], trial_a[ref] = nc, ca
                    tc, _ = eval_c(trial, trial_a, [ref])
                    if tc < cur_cost - 1e-6:
                        commit(trial, trial_a, tc)
                        cur_cost = tc
                        improved = True
            # 沿网格平移 ±1 格（原点空间 dx/dy 为 grid 的整数倍）
            rx, ry = origin_rel(ref)
            for dx, dy in ((grid, 0), (-grid, 0), (0, grid), (0, -grid)):
                nc = [round(pos[ref][0] + dx, 4), round(pos[ref][1] + dy, 4)]
                if not problem.move_is_legal(pos, ref, nc, angle=ang[ref], angles=ang):
                    continue
                trial = dict(pos)
                trial[ref] = nc
                tc, _ = eval_c(trial, ang, [ref])
                if tc < cur_cost - 1e-6:
                    commit(trial, ang, tc)
                    cur_cost = tc
                    improved = True
        if not improved:
            break
    return pos, ang, problem.soft_cost(pos, ang)


def build_placement(problem: LayoutProblem, positions: dict, spec_path: str, out_dir: Path,
                    stem: str = "placement", iterations: int | None = None, seed: int | None = None,
                    angles: dict | None = None) -> dict:
    init_pos = {r: [v[0], v[1]] for r, v in problem.board.initial_centers.items()}
    eff_ang = {r: problem.board.initial_angles[r] for r in problem.board.comps}
    if angles:
        eff_ang.update(angles)
    before = problem.evaluate(init_pos, angles=problem.board.initial_angles, include_wiring=True)
    rep = problem.evaluate(positions, angles=eff_ang, include_wiring=True)
    placements = []
    for ref in sorted(problem.board.comps.keys()):
        c = problem.board.comps[ref]
        cx, cy = positions[ref]
        dx, dy = cx - c.cx0, cy - c.cy0
        a_target = eff_ang[ref]
        rot_d = abs((a_target - c.rotation) % 360.0)
        rotated = min(rot_d, 360.0 - rot_d) > 1e-4
        placements.append({
            "designator": ref, "primitiveId": c.primitiveId,
            "x": round(cx, 4), "y": round(cy, 4), "center": [round(cx, 4), round(cy, 4)],
            "rotation": a_target, "initialRotation": c.rotation, "layer": c.layer,
            "movable": ref in problem.movable_refs,
            "locked": ref in problem.locked_refs,
            "moved": math.hypot(dx, dy) > 1e-4 or rotated,
            "rotated": rotated,
            "deltaMil": [round(dx, 4), round(dy, 4)],
        })
    placement = {
        "schemaVersion": 1, "kind": "placement",
        "coordinateSemantics": "bbox_center_translate_and_rotate90",
        "boardSource": problem.board.source, "boardSha256": problem.board.sha256,
        "specSource": spec_path, "specSha256": sha256_file(spec_path) if spec_path else "",
        "movableRefs": problem.movable_refs, "lockedRefs": problem.locked_refs,
        "fixedRefs": [r for r in problem.fixed_refs if r not in problem.locked_refs],
        "placements": placements,
        "initialPositions": {r: [round(v[0], 4), round(v[1], 4)] for r, v in init_pos.items()},
        "finalPositions": {r: [round(v[0], 4), round(v[1], 4)] for r, v in positions.items()},
        "initialAngles": problem.board.initial_angles,
        "finalAngles": eff_ang,
        "summary": rep["summary"],
        "beforeSummary": before["summary"],
        "wiring": rep.get("wiring"),
        "beforeWiring": before.get("wiring"),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    p_path = out_dir / f"{stem}.json"
    p_path.write_text(json.dumps(placement, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    render_svg(problem.board, positions, out_dir / f"{stem}.svg", problem,
               title=f"{problem.spec.get('project', 'layout')} | satisfied {rep['summary']['B_layer_satisfied']}/{rep['summary']['B_layer_constraints']} | rotated {rep['summary']['rotated_movable_count']} (yellow: from initial)",
               prev_positions=init_pos, angles=eff_ang)
    report = {
        "specOk": True, "placementsFile": str(p_path),
        "before": before, "after": rep, "optimizer": stats_global,
        "lockedPositionCheck": all(abs(positions[r][0] - init_pos[r][0]) < 1e-6 and abs(positions[r][1] - init_pos[r][1]) < 1e-6 for r in problem.locked_refs),
        "immovablePositionCheck": all(abs(positions[r][0] - init_pos[r][0]) < 1e-6 and abs(positions[r][1] - init_pos[r][1]) < 1e-6 for r in problem.immovable_refs),
        "immovableRotationCheck": all(abs(eff_ang[r] - problem.board.initial_angles[r]) < 1e-6 for r in problem.immovable_refs),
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
    positions, angles, st = optimize(problem, iterations=args.iterations, seed=args.seed, return_angles=True)
    stats_global = st
    out = build_placement(problem, positions, str(Path(args.spec).resolve()), Path(args.out_dir), stem=args.stem, angles=angles)
    s = out["report"]["after"]["summary"]
    print(json.dumps({"ok": s["hard_feasible"], "optimizer": st, "summary": s,
                      "lockedPositionCheck": out["report"]["lockedPositionCheck"],
                      "immovablePositionCheck": out["report"]["immovablePositionCheck"],
                      "immovableRotationCheck": out["report"]["immovableRotationCheck"],
                      "paths": out["paths"]}, ensure_ascii=False, indent=2))
    sys.exit(0 if s["hard_feasible"] and out["report"]["immovablePositionCheck"] and out["report"]["immovableRotationCheck"] else 1)


if __name__ == "__main__":
    main()
