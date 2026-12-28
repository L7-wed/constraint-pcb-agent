#!/usr/bin/env python3
"""布局约束共享几何核心（纯标准库）。

坐标契约：
- 所有位置均为「器件渲染包围盒（bbox）几何中心」，单位 mil，与
  `easyeda pcb modify --id <pid> --center --x <cx> --y <cy>` 语义一致；
- 最小验证首版仅做平移（不改变 rotation），因此焊盘坐标 = 器件新中心 + 焊盘相对原 bbox 中心的固定偏移；
- 回路周长定义：IC 电源焊盘 → 电容电源焊盘 → 电容地焊盘 → IC 地焊盘 → IC 电源焊盘
  的四段欧氏长度之和（在两端各自匹配网络的焊盘组合中取最小值，代表最小物理环路）；
- 板边距离定义：器件 bbox 指定外侧边到板框 bbox 对应边的向内正距离（越界为负）。
"""
import hashlib
import json
import math
from pathlib import Path

EPS = 1e-6

DEFAULT_HARD = {
    "decoupling_distance": False,
    "loop_perimeter": False,
    "board_edge": True,
    "min_spacing": True,
}


def sha256_file(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def bbox_gap(a: tuple, b: tuple) -> float:
    """两个轴对齐矩形的带符号间距：分离时为欧氏净距，重叠时为负的最小平移分离量。"""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    if dx > 0 or dy > 0:
        return math.hypot(dx, dy)
    ox = min(a[2], b[2]) - max(a[0], b[0])
    oy = min(a[3], b[3]) - max(a[1], b[1])
    return -min(ox, oy)


def point_in_poly(x: float, y: float, poly: list) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


class Comp:
    def __init__(self, c: dict, locked: bool = False):
        bx = c["bbox"]
        self.ref = c["designator"]
        self.primitiveId = c["primitiveId"]
        self.cx0 = (bx["minX"] + bx["maxX"]) / 2
        self.cy0 = (bx["minY"] + bx["maxY"]) / 2
        self.w = bx["maxX"] - bx["minX"]
        self.h = bx["maxY"] - bx["minY"]
        self.rotation = c.get("rotation", 0)
        self.layer = c.get("layer", 1)
        self.locked = bool(locked or c.get("locked", False))
        self.pads = []
        for p in c.get("pads", []):
            self.pads.append({
                "num": str(p.get("padNumber", "")),
                "net": p.get("net") or "",
                "dx": p["x"] - self.cx0,
                "dy": p["y"] - self.cy0,
            })

    def bbox_at(self, center) -> tuple:
        cx, cy = center
        hw, hh = self.w / 2, self.h / 2
        return (cx - hw, cy - hh, cx + hw, cy + hh)

    def pads_at(self, center, net: str) -> list:
        cx, cy = center
        return [(cx + p["dx"], cy + p["dy"]) for p in self.pads if p["net"] == net]


class LayoutBoard:
    def __init__(self, data: dict, source: str = "", sha: str = "", locked_refs=None):
        self.raw = data
        self.source = source
        self.sha256 = sha or (sha256_file(source) if source and Path(source).is_file() else "")
        ob = data["outline"]["bbox"]
        self.outline_bbox = (ob["minX"], ob["minY"], ob["maxX"], ob["maxY"])
        pts = data.get("outline", {}).get("points") or []
        self.outline_poly = [(p[0], p[1]) for p in pts] if len(pts) >= 3 else None
        self.rules = data.get("rules", {})
        locked_set = set(locked_refs or [])
        self.comps = {}
        for c in data.get("components", []):
            comp = Comp(c, locked=(c["designator"] in locked_set))
            self.comps[comp.ref] = comp
        self.initial_centers = {r: [c.cx0, c.cy0] for r, c in self.comps.items()}

    def net_pads(self, ref: str, net: str, center=None) -> list:
        c = self.comps[ref]
        ctr = center if center is not None else self.initial_centers[ref]
        return c.pads_at(ctr, net)


def pad_distance(board: LayoutBoard, cap_ref: str, ic_ref: str, power_net: str,
                 positions: dict, measure: str = "pad") -> float | None:
    cc = positions[cap_ref]
    ic = positions[ic_ref]
    if measure == "center":
        return math.hypot(cc[0] - ic[0], cc[1] - ic[1])
    cp = board.comps[cap_ref].pads_at(cc, power_net)
    ip = board.comps[ic_ref].pads_at(ic, power_net)
    if not cp or not ip:
        return None
    return min(math.hypot(a[0] - b[0], a[1] - b[1]) for a in cp for b in ip)


def loop_perimeter(board: LayoutBoard, ic_ref: str, cap_ref: str, power_net: str,
                   ground_net: str, positions: dict) -> float | None:
    ic_c, cap_c = positions[ic_ref], positions[cap_ref]
    iv = board.comps[ic_ref].pads_at(ic_c, power_net)
    ig = board.comps[ic_ref].pads_at(ic_c, ground_net)
    cv = board.comps[cap_ref].pads_at(cap_c, power_net)
    cg = board.comps[cap_ref].pads_at(cap_c, ground_net)
    if not iv or not ig or not cv or not cg:
        return None
    best = None
    for a in iv:
        for b in ig:
            for c in cv:
                for d in cg:
                    per = (math.hypot(a[0] - c[0], a[1] - c[1]) + math.hypot(c[0] - d[0], c[1] - d[1])
                           + math.hypot(d[0] - b[0], d[1] - b[1]) + math.hypot(b[0] - a[0], b[1] - a[1]))
                    if best is None or per < best:
                        best = per
    return best


def edge_distance(bbox: tuple, edge: str, ob: tuple) -> float:
    if edge == "left":
        return bbox[0] - ob[0]
    if edge == "right":
        return ob[2] - bbox[2]
    if edge == "bottom":
        return bbox[1] - ob[1]
    if edge == "top":
        return ob[3] - bbox[3]
    raise ValueError(f"unknown edge {edge}")


def constraint_hard(item: dict) -> bool:
    lc = item["layout"]
    return bool(lc.get("hard", DEFAULT_HARD[lc["type"]]))


def expand_refs(board: LayoutBoard, refs: list) -> list:
    if refs == ["*"]:
        return sorted(board.comps.keys())
    return list(refs)


class LayoutProblem:
    def __init__(self, board: LayoutBoard, spec: dict, movable_refs: list | None = None,
                 extra_locked_refs: list | None = None):
        self.board = board
        self.spec = spec
        lo = spec.get("layoutOptions", {})
        self.constraints = [c for c in spec["constraints"] if c.get("kind") == "layout" or "layout" in c]
        self.min_gap_default = float(lo.get("minGapMil", max(10.0, float(board.rules.get("clearanceMil", 6)))))
        self.margin = float(lo.get("boardMarginMil", 20.0))
        self.seed = int(lo.get("seed", 42))
        self.iterations = int(lo.get("iterations", 12000))
        self.locked_refs = sorted(set(board.comps[r].ref for r in board.comps if board.comps[r].locked)
                                  | set(lo.get("lockedRefs", [])) | set(extra_locked_refs or []))
        if movable_refs is not None:
            mov = list(movable_refs)
        elif lo.get("movableRefs"):
            mov = list(lo["movableRefs"])
        else:
            mov = sorted(board.comps.keys())
        missing = [r for r in mov + self.locked_refs if r not in board.comps]
        if missing:
            raise ValueError(f"器件在板快照中不存在: {missing}")
        # 锁定器件绝不进入 movable 集；非子集器件一律作为固定障碍
        self.movable_refs = sorted(r for r in dict.fromkeys(mov) if r not in set(self.locked_refs))
        self.fixed_refs = sorted(r for r in board.comps if r not in set(self.movable_refs))
        self.immovable_refs = set(self.locked_refs) | set(self.fixed_refs)
        self.min_gap_pairs = self._build_gap_rules()
        self.bbox_interior = self._interior_bounds()

    def _interior_bounds(self) -> dict:
        ox0, oy0, ox1, oy1 = self.board.outline_bbox
        m = self.margin
        out = {}
        for r, c in self.board.comps.items():
            lo_x, hi_x = ox0 + m + c.w / 2, ox1 - m - c.w / 2
            lo_y, hi_y = oy0 + m + c.h / 2, oy1 - m - c.h / 2
            out[r] = (lo_x, lo_y, hi_x, hi_y)
        return out

    def _build_gap_rules(self) -> dict:
        reqs = {}
        refs_all = sorted(self.board.comps.keys())
        for i, a in enumerate(refs_all):
            for b in refs_all[i + 1:]:
                reqs[(a, b)] = self.min_gap_default
        for it in self.constraints:
            lc = it["layout"]
            if lc["type"] != "min_spacing":
                continue
            refs = expand_refs(self.board, lc["refs"])
            if refs == ["*"]:
                refs = refs_all
            g = float(lc["min_gap_mil"])
            for i, a in enumerate(refs):
                for b in refs[i + 1:]:
                    if a != b:
                        key = tuple(sorted((a, b)))
                        reqs[key] = max(reqs.get(key, 0.0), g)
        return reqs

    def gap_req(self, a: str, b: str) -> float:
        return self.min_gap_pairs.get(tuple(sorted((a, b))), self.min_gap_default)

    def hard_edge_bounds(self, ref: str) -> tuple | None:
        """返回指定器件的硬 board_edge 约束区间，把 (cx, cy) 允许范围叠加到 interior_bounds。"""
        c = self.board.comps[ref]
        lo_x, lo_y, hi_x, hi_y = self.bbox_interior[ref]
        ox0, oy0, ox1, oy1 = self.board.outline_bbox
        for it in self.constraints:
            lc = it["layout"]
            if lc["type"] != "board_edge" or not constraint_hard(it) or ref not in lc["refs"]:
                continue
            mn = float(lc.get("min_distance_mil", 0.0))
            mx = float(lc["max_distance_mil"])
            e = lc["edge"]
            if e == "left":
                # mn <= cx - w/2 - ox0 <= mx
                lo_x = max(lo_x, ox0 + mn + c.w / 2)
                hi_x = min(hi_x, ox0 + mx + c.w / 2)
            elif e == "right":
                # mn <= ox1 - (cx + w/2) <= mx
                lo_x = max(lo_x, ox1 - mx - c.w / 2)
                hi_x = min(hi_x, ox1 - mn - c.w / 2)
            elif e == "bottom":
                lo_y = max(lo_y, oy0 + mn + c.h / 2)
                hi_y = min(hi_y, oy0 + mx + c.h / 2)
            elif e == "top":
                lo_y = max(lo_y, oy1 - mx - c.h / 2)
                hi_y = min(hi_y, oy1 - mn - c.h / 2)
        if lo_x > hi_x + 1e-3 or lo_y > hi_y + 1e-3:
            return None  # 区间自相矛盾（不可行）
        return (lo_x, lo_y, hi_x, hi_y)

    def box_bounds(self, ref: str) -> tuple | None:
        bb = self.bbox_interior[ref]
        eb = self.hard_edge_bounds(ref)
        if eb is None:
            return None
        return (max(bb[0], eb[0]), max(bb[1], eb[1]), min(bb[2], eb[2]), min(bb[3], eb[3]))

    def move_is_legal(self, positions: dict, ref: str, center) -> bool:
        if ref not in self.movable_refs:
            return all(abs(center[i] - positions[ref][i]) < EPS for i in range(2))
        cb = self.box_bounds(ref)
        if cb is None or not (cb[0] - EPS <= center[0] <= cb[2] + EPS and cb[1] - EPS <= center[1] <= cb[3] + EPS):
            return False
        c = self.board.comps[ref]
        nb = c.bbox_at(center)
        for other_ref, other in self.board.comps.items():
            if other_ref == ref or other.layer != c.layer:
                continue
            ob = other.bbox_at(positions[other_ref])
            if bbox_gap(nb, ob) < self.gap_req(ref, other_ref) - EPS:
                return False
        return True

    def hard_violations(self, positions: dict, check_targets: list | None = None) -> list:
        out = []
        refs = check_targets or sorted(self.board.comps.keys())
        for r in refs:
            if r in self.immovable_refs:
                init = self.board.initial_centers[r]
                if math.hypot(positions[r][0] - init[0], positions[r][1] - init[1]) > 1e-3:
                    out.append(f"immovable_moved:{r}")
        checked_pairs = set()
        for r in refs:
            cb = self.box_bounds(r)
            nb = self.board.comps[r].bbox_at(positions[r])
            inside = self.board.outline_poly is None or all(
                point_in_poly(px, py, self.board.outline_poly)
                for px, py in ((nb[0], nb[1]), (nb[2], nb[1]), (nb[2], nb[3]), (nb[0], nb[3])))
            if r in self.movable_refs and (cb is None or not (cb[0] - EPS <= positions[r][0] <= cb[2] + EPS and cb[1] - EPS <= positions[r][1] <= cb[3] + EPS)):
                out.append(f"bbox_bounds_or_hard_edge:{r}")
            if r in self.movable_refs and not inside:
                out.append(f"outside_outline:{r}")
            for o in sorted(self.board.comps.keys()):
                if o == r or self.board.comps[o].layer != self.board.comps[r].layer:
                    continue
                pk = tuple(sorted((r, o)))
                if pk[0] not in self.movable_refs and pk[1] not in self.movable_refs:
                    continue  # 固定-固定对不纳入优化器硬门，其重叠在 summary.overlap_pairs 单独统计
                if pk in checked_pairs:
                    continue
                checked_pairs.add(pk)
                ob = self.board.comps[o].bbox_at(positions[o])
                if bbox_gap(nb, ob) < self.gap_req(r, o) - EPS:
                    out.append(f"spacing:{pk[0]}-{pk[1]}")
        # 硬性 B 类质量约束（去耦距离 / 回路周长）
        for it in self.constraints:
            if it.get("enforce_layer") != "B" or not constraint_hard(it):
                continue
            res = self._eval_one(it, positions)
            if not res["satisfied"]:
                out.append(f"hard_constraint:{it['id']}")
        return sorted(set(out))

    def _eval_one(self, it: dict, positions: dict) -> dict:
        lc = it["layout"]
        t = lc["type"]
        hard = constraint_hard(it)
        layer = it.get("enforce_layer", "B")
        base = {"id": it["id"], "type": t, "priority": it.get("priority"), "enforce_layer": layer,
                "hard": hard, "quantified_rule": it.get("quantified_rule")}
        details = []
        if t == "decoupling_distance":
            lim = float(lc["max_distance_mil"])
            for cap in lc["cap_refs"]:
                d = pad_distance(self.board, cap, lc["ic_ref"], lc["power_net"], positions, lc.get("measure", "pad"))
                details.append({"cap": cap, "ic_ref": lc["ic_ref"], "power_net": lc["power_net"],
                                "distance_mil": round(d, 3) if d is not None else None,
                                "max_distance_mil": lim, "ok": d is not None and d <= lim + 0.01})
            vals = [x["distance_mil"] for x in details if x["distance_mil"] is not None]
            ok = len(vals) == len(details) and all(x["ok"] for x in details)
            base.update(metric="max_decoupling_distance_mil",
                        measured=round(max(vals), 3) if vals else None,
                        mean_measured=round(sum(vals) / len(vals), 3) if vals else None,
                        threshold=lim)
        elif t == "loop_perimeter":
            lim = float(lc["max_perimeter_mil"])
            gnet = lc.get("ground_net", "GND")
            for cap in lc["cap_refs"]:
                p = loop_perimeter(self.board, lc["ic_ref"], cap, lc["power_net"], gnet, positions)
                details.append({"cap": cap, "ic_ref": lc["ic_ref"], "power_net": lc["power_net"],
                                "ground_net": gnet,
                                "perimeter_mil": round(p, 3) if p is not None else None,
                                "max_perimeter_mil": lim, "ok": p is not None and p <= lim + 0.01})
            vals = [x["perimeter_mil"] for x in details if x["perimeter_mil"] is not None]
            ok = len(vals) == len(details) and all(x["ok"] for x in details)
            base.update(metric="max_loop_perimeter_mil",
                        measured=round(max(vals), 3) if vals else None,
                        mean_measured=round(sum(vals) / len(vals), 3) if vals else None,
                        threshold=lim)
        elif t == "board_edge":
            mn, mx, e = float(lc.get("min_distance_mil", 0.0)), float(lc["max_distance_mil"]), lc["edge"]
            for r in lc["refs"]:
                d = edge_distance(self.board.comps[r].bbox_at(positions[r]), e, self.board.outline_bbox)
                details.append({"ref": r, "edge": e, "distance_mil": round(d, 3),
                                "min_distance_mil": mn, "max_distance_mil": mx,
                                "ok": mn - 0.01 <= d <= mx + 0.01})
            vals = [x["distance_mil"] for x in details]
            ok = all(x["ok"] for x in details)
            base.update(metric=f"mean_edge_{e}_distance_mil",
                        measured=round(sum(vals) / len(vals), 3) if vals else None,
                        max_measured=round(max(vals), 3) if vals else None,
                        min_measured=round(min(vals), 3) if vals else None,
                        threshold=f"[{mn}, {mx}]")
        elif t == "min_spacing":
            refs = expand_refs(self.board, lc["refs"])
            g = float(lc["min_gap_mil"])
            worst = None
            bad = 0
            pairs_checked = 0
            for i, a in enumerate(refs):
                for b in refs[i + 1:]:
                    if self.board.comps[a].layer != self.board.comps[b].layer:
                        continue
                    pairs_checked += 1
                    gap = bbox_gap(self.board.comps[a].bbox_at(positions[a]), self.board.comps[b].bbox_at(positions[b]))
                    if gap < g - 0.01:
                        bad += 1
                        details.append({"pair": f"{a}-{b}", "gap_mil": round(gap, 3), "min_gap_mil": g, "ok": False})
                    if worst is None or gap < worst:
                        worst = gap
            ok = bad == 0 and pairs_checked > 0
            base.update(metric="min_pair_bbox_gap_mil", measured=round(worst, 3) if worst is not None else None,
                        threshold=g, violating_pairs=bad)
            base["details"] = details
            base["satisfied"] = ok
            base["status"] = ("satisfied" if ok else "violated") if layer == "B" else "human_review_required"
            return base
        base["details"] = details
        base["satisfied"] = ok
        base["status"] = ("satisfied" if ok else "violated") if layer == "B" else "human_review_required"
        return base

    def evaluate(self, positions: dict) -> dict:
        cres = [self._eval_one(it, positions) for it in self.constraints]
        b_items = [r for r in cres if r["enforce_layer"] == "B"]
        sat = sum(1 for r in b_items if r["satisfied"])
        # 汇总对比指标（不依赖阈值，跨基线同口径）
        dec_vals, loop_vals, edge_vals = [], [], []
        for it in self.constraints:
            r = self._eval_one(it, positions)
            if r["type"] == "decoupling_distance":
                dec_vals.extend(d["distance_mil"] for d in r["details"] if d["distance_mil"] is not None)
            elif r["type"] == "loop_perimeter":
                loop_vals.extend(d["perimeter_mil"] for d in r["details"] if d["perimeter_mil"] is not None)
            elif r["type"] == "board_edge":
                edge_vals.extend(d["distance_mil"] for d in r["details"])
        min_gap = None
        overlaps = 0
        refs = sorted(self.board.comps.keys())
        for i, a in enumerate(refs):
            for b in refs[i + 1:]:
                if self.board.comps[a].layer != self.board.comps[b].layer:
                    continue
                g = bbox_gap(self.board.comps[a].bbox_at(positions[a]), self.board.comps[b].bbox_at(positions[b]))
                if g < -0.01:
                    overlaps += 1
                if min_gap is None or g < min_gap:
                    min_gap = g
        off_board = 0
        ox0, oy0, ox1, oy1 = self.board.outline_bbox
        for r in refs:
            bx = self.board.comps[r].bbox_at(positions[r])
            if bx[0] < ox0 - 0.01 or bx[1] < oy0 - 0.01 or bx[2] > ox1 + 0.01 or bx[3] > oy1 + 0.01:
                off_board += 1
        hv = self.hard_violations(positions)
        return {
            "constraints": cres,
            "summary": {
                "B_layer_constraints": len(b_items),
                "B_layer_satisfied": sat,
                "B_layer_violated": len(b_items) - sat,
                "B_layer_pass_rate_pct": round(100.0 * sat / len(b_items), 2) if b_items else None,
                "C_layer_count": sum(1 for r in cres if r["enforce_layer"] == "C"),
                "hard_feasible": not hv,
                "hard_violations": hv[:30],
                "hard_violation_count": len(hv),
                "decoupling_mean_distance_mil": round(sum(dec_vals) / len(dec_vals), 3) if dec_vals else None,
                "decoupling_max_distance_mil": round(max(dec_vals), 3) if dec_vals else None,
                "loop_mean_perimeter_mil": round(sum(loop_vals) / len(loop_vals), 3) if loop_vals else None,
                "loop_max_perimeter_mil": round(max(loop_vals), 3) if loop_vals else None,
                "edge_mean_distance_mil": round(sum(edge_vals) / len(edge_vals), 3) if edge_vals else None,
                "min_bbox_gap_mil": round(min_gap, 3) if min_gap is not None else None,
                "overlap_pairs": overlaps,
                "off_board_count": off_board,
            },
        }

    def soft_cost(self, positions: dict) -> float:
        cost = 0.0
        for it in self.constraints:
            if it.get("enforce_layer") != "B":
                continue
            lc = it["layout"]
            t = lc["type"]
            w = float(lc.get("weight", 1.0))
            if constraint_hard(it):
                continue  # 硬约束由可行性门负责，不进入软代价
            if t == "decoupling_distance":
                lim = float(lc["max_distance_mil"])
                for cap in lc["cap_refs"]:
                    d = pad_distance(self.board, cap, lc["ic_ref"], lc["power_net"], positions, lc.get("measure", "pad"))
                    d = 100000.0 if d is None else d
                    cost += w * (max(0.0, d - lim) * 20.0 + d)
            elif t == "loop_perimeter":
                lim = float(lc["max_perimeter_mil"])
                gnet = lc.get("ground_net", "GND")
                for cap in lc["cap_refs"]:
                    p = loop_perimeter(self.board, lc["ic_ref"], cap, lc["power_net"], gnet, positions)
                    p = 100000.0 if p is None else p
                    cost += w * (max(0.0, p - lim) * 10.0 + p)
            elif t == "board_edge":
                mn, mx, e = float(lc.get("min_distance_mil", 0.0)), float(lc["max_distance_mil"]), lc["edge"]
                for r in lc["refs"]:
                    d = edge_distance(self.board.comps[r].bbox_at(positions[r]), e, self.board.outline_bbox)
                    cost += w * (max(0.0, mn - d) + max(0.0, d - mx)) * 20.0
            elif t == "min_spacing":
                refs = expand_refs(self.board, lc["refs"])
                g = float(lc["min_gap_mil"])
                for i, a in enumerate(refs):
                    for b in refs[i + 1:]:
                        if self.board.comps[a].layer != self.board.comps[b].layer:
                            continue
                        gap = bbox_gap(self.board.comps[a].bbox_at(positions[a]), self.board.comps[b].bbox_at(positions[b]))
                        cost += w * max(0.0, g - gap) * 20.0
        # 轻微位移正则项：同等质量下尽量接近初始布局
        disp = sum(math.hypot(positions[r][0] - self.board.initial_centers[r][0],
                              positions[r][1] - self.board.initial_centers[r][1])
                   for r in self.movable_refs)
        return cost + 0.01 * disp


def positions_from_board(board: LayoutBoard, snapshot: dict) -> dict:
    out = {}
    for c in snapshot["components"]:
        bx = c["bbox"]
        out[c["designator"]] = [(bx["minX"] + bx["maxX"]) / 2, (bx["minY"] + bx["maxY"]) / 2]
    missing = set(board.comps) - set(out)
    if missing:
        raise ValueError(f"快照缺少器件位置: {sorted(missing)}")
    return out


def render_svg(board: LayoutBoard, positions: dict, out_path, problem: LayoutProblem | None = None,
               title: str = "layout", prev_positions: dict | None = None) -> str:
    ox0, oy0, ox1, oy1 = board.outline_bbox
    pad_mil = 180.0
    w_mil, h_mil = ox1 - ox0 + 2 * pad_mil, oy1 - oy0 + 2 * pad_mil
    W = 1200.0
    scale = W / w_mil
    H = h_mil * scale + 40

    def sx(x):
        return (x - (ox0 - pad_mil)) * scale

    def sy(y):
        return (oy1 + pad_mil - y) * scale + 24

    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.1f} {H:.1f}" width="{W:.0f}" height="{H:.0f}" font-family="Consolas,Menlo,monospace">',
             f'<rect width="100%" height="100%" fill="#0f172a"/>',
             f'<text x="14" y="20" fill="#e2e8f0" font-size="14">{_esc(title)}</text>',
             f'<rect x="{sx(ox0):.2f}" y="{sy(oy1):.2f}" width="{(ox1-ox0)*scale:.2f}" height="{(oy1-oy0)*scale:.2f}" fill="#1e293b" stroke="#94a3b8" stroke-width="2"/>']
    # 子集内部连线与回路可视化
    dec_pairs, loops = [], []
    for it in (problem.constraints if problem else []):
        lc = it["layout"]
        if lc["type"] == "decoupling_distance":
            for cap in lc["cap_refs"]:
                cp = board.comps[cap].pads_at(positions[cap], lc["power_net"])
                ip = board.comps[lc["ic_ref"]].pads_at(positions[lc["ic_ref"]], lc["power_net"])
                if cp and ip:
                    c0 = min(cp, key=lambda a: min(math.hypot(a[0] - b[0], a[1] - b[1]) for b in ip))
                    p0 = min(ip, key=lambda b: math.hypot(c0[0] - b[0], c0[1] - b[1]))
                    dec_pairs.append((c0, p0, math.hypot(c0[0] - p0[0], c0[1] - p0[1])))
        elif lc["type"] == "loop_perimeter":
            gnet = lc.get("ground_net", "GND")
            for cap in lc["cap_refs"]:
                iv = board.comps[lc["ic_ref"]].pads_at(positions[lc["ic_ref"]], lc["power_net"])
                ig = board.comps[lc["ic_ref"]].pads_at(positions[lc["ic_ref"]], gnet)
                cv = board.comps[cap].pads_at(positions[cap], lc["power_net"])
                cg = board.comps[cap].pads_at(positions[cap], gnet)
                if iv and ig and cv and cg:
                    best = None
                    for a0 in iv:
                        for b0 in ig:
                            for c0 in cv:
                                for d0 in cg:
                                    per = (math.hypot(a0[0] - c0[0], a0[1] - c0[1]) + math.hypot(c0[0] - d0[0], c0[1] - d0[1])
                                           + math.hypot(d0[0] - b0[0], d0[1] - b0[1]) + math.hypot(b0[0] - a0[0], b0[1] - a0[1]))
                                    if best is None or per < best[0]:
                                        best = (per, [a0, c0, d0, b0, a0])
                    if best:
                        loops.append(best[1])
    for poly in loops:
        pts_s = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in poly)
        lines.append(f'<polyline points="{pts_s}" fill="none" stroke="#c084fc" stroke-width="1.8" stroke-dasharray="5,4"/>')
    for c0, p0, d in dec_pairs:
        lines.append(f'<line x1="{sx(c0[0]):.1f}" y1="{sy(c0[1]):.1f}" x2="{sx(p0[0]):.1f}" y2="{sy(p0[1]):.1f}" stroke="#fb923c" stroke-width="1.6"/>')

    locked_set = set(problem.locked_refs) if problem else set()
    mov_set = set(problem.movable_refs) if problem else set()
    for ref in sorted(board.comps.keys()):
        c = board.comps[ref]
        ctr = positions[ref]
        bx = c.bbox_at(ctr)
        rx, ry = sx(bx[0]), sy(bx[3])
        rw, rh = (bx[2] - bx[0]) * scale, (bx[3] - bx[1]) * scale
        if ref in locked_set:
            fill, stroke = "#475569", "#f8fafc"
        elif ref in mov_set:
            fill, stroke = "#0e7490", "#22d3ee"
        else:
            fill, stroke = "#334155", "#64748b"
        dash = ' stroke-dasharray="4,3"' if ref in locked_set else ""
        lines.append(f'<rect x="{rx:.2f}" y="{ry:.2f}" width="{max(rw,1.5):.2f}" height="{max(rh,1.5):.2f}" fill="{fill}" fill-opacity="0.85" stroke="{stroke}" stroke-width="1.2"{dash}/>')
        # 焊盘（按网络着色小圆点）
        for p in c.pads:
            px, py = ctr[0] + p["dx"], ctr[1] + p["dy"]
            col = "#f87171" if p["net"] not in ("", "GND", "GND1", "GND2") else "#4ade80"
            if ref in mov_set or p["net"] in ("5V", "3.3V"):
                lines.append(f'<circle cx="{sx(px):.1f}" cy="{sy(py):.1f}" r="1.6" fill="{col}"/>')
        fs = max(7.0, min(11.0, rw / max(1, len(ref) * 0.65)))
        label_y = ry - 3 if ref not in mov_set else ry + rh + 10
        lines.append(f'<text x="{rx:.1f}" y="{label_y:.1f}" fill="#e2e8f0" font-size="{fs:.1f}">{_esc(ref)}</text>')
    if prev_positions:
        for r in sorted(mov_set):
            x0, y0 = prev_positions[r]
            x1, y1 = positions[r]
            if math.hypot(x1 - x0, y1 - y0) > 2:
                lines.append(f'<line x1="{sx(x0):.1f}" y1="{sy(y0):.1f}" x2="{sx(x1):.1f}" y2="{sy(y1):.1f}" stroke="#fde047" stroke-width="1" stroke-dasharray="2,3" opacity="0.6"/>')
    lines.append(f'<text x="14" y="{H-8:.0f}" fill="#cbd5e1" font-size="12">blue=cyan movable | dark-gray dashed border=locked (never moved) | orange line=decoupling pad distance | purple dashed=decoupling current loop</text>')
    lines.append("</svg>")
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text("\n".join(lines), encoding="utf-8")
    return str(out_path)


def _esc(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
