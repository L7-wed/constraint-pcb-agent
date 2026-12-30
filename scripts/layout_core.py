#!/usr/bin/env python3
"""布局约束共享几何核心（纯标准库）。

坐标契约：
- 所有位置均为「器件渲染包围盒（bbox）几何中心」，单位 mil，与
  `easyeda pcb modify --id <pid> --center --x <cx> --y <cy>` 语义一致；
- 支持 90° 整数倍旋转（围绕 bbox 中心旋转，焊盘相对偏移 (dx, dy) 随角度精确旋转，宽高在 90/270° 互换）与平移；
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
    "proximity_distance": False,
    "keepout_zone": True,
}


def keepout_rect(board, lc: dict, positions: dict, angles: dict | None = None) -> tuple:
    """keepout_zone 矩形：锚定器件 bbox 沿 edge 向外延伸 depth_mil，两侧各加 side_margin_mil。

    独立模块级函数（不依赖 LayoutBoard 类型前向引用，运行时按 duck-typing 访问 board.comps）。
    """
    anchor = lc["anchor_ref"]
    a = (angles or {}).get(anchor)
    ab = board.comps[anchor].bbox_at(positions[anchor], a if a is not None else board.comps[anchor].rotation)
    d = float(lc["depth_mil"])
    sm = float(lc.get("side_margin_mil", 0.0))
    e = lc["edge"]
    if e == "top":
        return (ab[0] - sm, ab[3], ab[2] + sm, ab[3] + d)
    if e == "bottom":
        return (ab[0] - sm, ab[1] - d, ab[2] + sm, ab[1])
    if e == "left":
        return (ab[0] - d, ab[1] - sm, ab[0], ab[3] + sm)
    if e == "right":
        return (ab[2], ab[1] - sm, ab[2] + d, ab[3] + sm)
    raise ValueError(f"unknown keepout edge {e}")


def keepout_targets(board, lc: dict) -> list:
    refs = expand_refs(board, lc["refs"])
    return [r for r in refs if r != lc["anchor_ref"]]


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
        self.ox0 = float(c.get("x", self.cx0))
        self.oy0 = float(c.get("y", self.cy0))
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

    @staticmethod
    def rot_off(dx: float, dy: float, da: float) -> tuple:
        """y-up 坐标系逆时针旋转 da 度（支持任意角度，90 倍数走精确分支）。"""
        a = da % 360.0
        if abs(a) < 1e-9 or abs(a - 360.0) < 1e-9:
            return dx, dy
        if abs(a - 90.0) < 1e-9:
            return -dy, dx
        if abs(a - 180.0) < 1e-9:
            return -dx, -dy
        if abs(a - 270.0) < 1e-9:
            return dy, -dx
        rad = math.radians(da)
        return dx * math.cos(rad) - dy * math.sin(rad), dx * math.sin(rad) + dy * math.cos(rad)

    def size_at(self, angle: float | None = None) -> tuple:
        a = self.rotation if angle is None else angle
        w, h = self.w, self.h
        for k in range(4):
            cur = (self.rotation + 90 * k) % 360.0
            if abs((a - cur) % 360.0) < 1e-6 or abs((a - cur) % 360.0 - 360.0) < 1e-6:
                return (h, w) if k % 2 else (w, h)
        rad = math.radians(a - self.rotation)
        ca, sa = abs(math.cos(rad)), abs(math.sin(rad))
        return (w * ca + h * sa, w * sa + h * ca)

    def bbox_at(self, center, angle: float | None = None) -> tuple:
        cx, cy = center
        w, h = self.size_at(angle)
        hw, hh = w / 2, h / 2
        return (cx - hw, cy - hh, cx + hw, cy + hh)

    def pads_at(self, center, net: str, angle: float | None = None) -> list:
        cx, cy = center
        a = self.rotation if angle is None else angle
        da = (a - self.rotation) % 360.0
        out = []
        for p in self.pads:
            if p["net"] == net:
                rx, ry = self.rot_off(p["dx"], p["dy"], da)
                out.append((cx + rx, cy + ry))
        return out

    def pad_points_at(self, center, angle: float | None = None) -> list:
        cx, cy = center
        a = self.rotation if angle is None else angle
        da = (a - self.rotation) % 360.0
        return [(cx + self.rot_off(p["dx"], p["dy"], da)[0], cy + self.rot_off(p["dx"], p["dy"], da)[1], p["net"]) for p in self.pads]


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
        self.initial_angles = {r: c.rotation for r, c in self.comps.items()}

    def net_pads(self, ref: str, net: str, center=None) -> list:
        c = self.comps[ref]
        ctr = center if center is not None else self.initial_centers[ref]
        return c.pads_at(ctr, net)


def _as_ref_list(ic_ref) -> list:
    return [ic_ref] if isinstance(ic_ref, str) else list(ic_ref)


def lc_ic_refs(lc: dict) -> list:
    """去耦/回路约束的目标 IC 列表：可选 ic_refs 表示任一最近 IC，缺省回退 ic_ref。"""
    return list(lc["ic_refs"]) if lc.get("ic_refs") else [lc["ic_ref"]]


def pad_distance(board: LayoutBoard, cap_ref: str, ic_ref, power_net: str,
                 positions: dict, measure: str = "pad", angles: dict | None = None) -> float | None:
    a_map = angles or {}
    cp = board.comps[cap_ref].pads_at(positions[cap_ref], power_net, a_map.get(cap_ref))
    if not cp:
        return None
    best = None
    for ic_r in _as_ref_list(ic_ref):
        if ic_r not in positions or ic_r not in board.comps:
            continue
        ic = positions[ic_r]
        if measure == "center":
            dmin = math.hypot(positions[cap_ref][0] - ic[0], positions[cap_ref][1] - ic[1])
        else:
            ip = board.comps[ic_r].pads_at(ic, power_net, a_map.get(ic_r))
            if not ip:
                continue
            dmin = min(math.hypot(a[0] - b[0], a[1] - b[1]) for a in cp for b in ip)
        if best is None or dmin < best:
            best = dmin
    return best


def loop_perimeter(board: LayoutBoard, ic_ref, cap_ref: str, power_net: str,
                   ground_net: str, positions: dict, angles: dict | None = None) -> float | None:
    cap_c = positions[cap_ref]
    a_map = angles or {}
    cv = board.comps[cap_ref].pads_at(cap_c, power_net, a_map.get(cap_ref))
    cg = board.comps[cap_ref].pads_at(cap_c, ground_net, a_map.get(cap_ref))
    if not cv or not cg:
        return None
    best = None
    for ic_r in _as_ref_list(ic_ref):
        if ic_r not in positions or ic_r not in board.comps:
            continue
        ic_c = positions[ic_r]
        iv = board.comps[ic_r].pads_at(ic_c, power_net, a_map.get(ic_r))
        ig = board.comps[ic_r].pads_at(ic_c, ground_net, a_map.get(ic_r))
        if not iv or not ig:
            continue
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
        self.fixed_rot_refs = set(lo.get("fixedRotationRefs", []))
        self.default_angles = lo.get("rotationAngles")
        self.rotation_by_ref = lo.get("rotationByRef", {}) or {}
        self.allowed_angles = {}
        for r, c in self.board.comps.items():
            init_a = c.rotation % 360.0
            if r in self.immovable_refs or r in self.fixed_rot_refs:
                al = [init_a]
            elif r in self.rotation_by_ref:
                al = [float(a) % 360.0 for a in self.rotation_by_ref[r]]
            elif self.default_angles is not None:
                al = [float(a) % 360.0 for a in self.default_angles]
            else:
                al = [init_a]
            self.allowed_angles[r] = sorted(set(round(a, 6) for a in al))
        self.wirelength_weight = float(lo.get("wirelengthWeight", 0.0))
        self.net_weights = {str(k): float(v) for k, v in (lo.get("netWeights") or {}).items()}
        self.exclude_wl_nets = set(lo.get("excludeNetsFromWirelength", ["GND"]))
        self.disp_weight = float(lo.get("displacementWeight", 0.01))
        self.sa_t0 = float(lo.get("saStartTemp", 400.0))
        self.sa_tend = float(lo.get("saEndTemp", 0.5))
        self.swap_rate = float(lo.get("swapMoveRate", 0.0))
        self.focus_bias = float(lo.get("focusBias", 0.55))
        self.grid_snap = float(lo.get("gridSnapMil", 0.0))
        self.greedy_swap_passes = int(lo.get("greedySwapPasses", 0) or 0)
        self.neighbor_jump_rate = float(lo.get("neighborJumpRate", 0.0))
        # 网络邻居表（排除 GND 与高扇出总线 net 节点数 >8）：供跨障碍邻居跳变提案使用
        net_members = {}
        for r, c in board.comps.items():
            for n in {p["net"] for p in c.pads if p["net"] and p["net"] != "GND"}:
                net_members.setdefault(n, set()).add(r)
        self.net_neighbors = {}
        for n, rs in net_members.items():
            if not (2 <= len(rs) <= 8):
                continue
            for r in rs:
                for o in rs:
                    if o != r:
                        self.net_neighbors.setdefault(r, []).append((o, n))
        for r in self.net_neighbors:
            self.net_neighbors[r] = sorted(set(self.net_neighbors[r]))
        # 显式声明负 min_distance_mil 的 board_edge 允许连接器外壳微凸出板框（不超过 |min|）
        self.overhang_allow = {}
        for it in self.constraints:
            if it.get("enforce_layer") != "B":
                continue
            lc = it["layout"]
            if lc["type"] == "board_edge" and float(lc.get("min_distance_mil", 0.0)) < 0:
                mn = float(lc["min_distance_mil"])
                for r in expand_refs(board, lc["refs"]):
                    cur = self.overhang_allow.setdefault(r, {})
                    cur[lc["edge"]] = min(cur.get(lc["edge"], 0.0), mn)
        self.hard_keepouts = [it["layout"] for it in self.constraints
                              if it.get("enforce_layer") == "B" and it["layout"]["type"] == "keepout_zone"
                              and constraint_hard(it)]
        self.bbox_interior = self._interior_bounds()
        # 预构建 HPWL 网络表（net -> (weight, [(ref, dx0, dy0), ...])，每个器件对该网取全部焊盘中心均值以加速）
        net_pts = {}
        for r, c in self.board.comps.items():
            by_net = {}
            for p in c.pads:
                if p["net"]:
                    by_net.setdefault(p["net"], []).append((p["dx"], p["dy"]))
            for net, pts in by_net.items():
                if net in self.exclude_wl_nets:
                    continue
                mx = sum(x for x, _ in pts) / len(pts)
                my = sum(y for _, y in pts) / len(pts)
                net_pts.setdefault(net, []).append((r, mx, my))
        self.hpwl_nets = []
        for net, pts in net_pts.items():
            refs_in_net = {x[0] for x in pts}
            if len(refs_in_net) < 2:
                continue
            w = self.net_weights.get(net, 1.0)
            if w <= 0:
                continue
            self.hpwl_nets.append((net, w, pts))
        self.mst_weight = float(lo.get("mstWeight", 0.0))
        self.cross_penalty = float(lo.get("crossingPenalty", 0.0))
        self.pad_level_mst = bool(lo.get("padLevelMst", False))
        if self.pad_level_mst:
            # 焊盘级 MST（官方 layout-lint 飞线口径）：每个同网络焊盘都是独立节点
            pad_nets = {}
            for r, c in self.board.comps.items():
                for p in c.pads:
                    if p["net"] and p["net"] not in self.exclude_wl_nets:
                        pad_nets.setdefault(p["net"], []).append((r, p["dx"], p["dy"]))
            self.mst_nets = []
            for net, pts in sorted(pad_nets.items()):
                w = self.net_weights.get(net, 1.0)
                if w > 0 and len({x[0] for x in pts}) >= 2:
                    self.mst_nets.append((net, w, pts))
        else:
            self.mst_nets = self.hpwl_nets if (self.mst_weight > 0 or self.cross_penalty > 0) else []
        self.ref_to_mst = {}
        for idx, (_, _, pts) in enumerate(self.mst_nets):
            for r in {p[0] for p in pts}:
                self.ref_to_mst.setdefault(r, set()).add(idx)

        # —— 交叉/扇出/聚类 主目标权重（缺省 0，保持旧行为）——
        self.near_touch_gap = float(lo.get("nearTouchGapMil", 0.0))       # 近邻接触判定间距
        self.near_touch_pen = float(lo.get("nearTouchPenalty", 0.0))      # 近邻接触软惩罚
        self.fanout_ent_weight = float(lo.get("fanoutEntropyWeight", 0.0))  # 扇出方向熵惩罚
        self.cluster_pull_weight = float(lo.get("clusterPullWeight", 0.0))  # 模块簇引力
        self.cluster_pull_radius = float(lo.get("clusterPullRadiusMil", 0.0))  # 簇引力作用半径（>0 则软钳制）
        # 模块簇：来自 layoutOptions.clusters = [{refs:[...], weight:...}, ...]
        # 每个簇内器件受「向簇质心聚拢」的引力，抵消线长局部最优造成的功能模块散开。
        self.clusters = []
        raw_clusters = lo.get("clusters") or []
        for cl in raw_clusters:
            refs = [r for r in (cl.get("refs") or []) if r in self.board.comps]
            if len(refs) >= 2:
                self.clusters.append((refs, float(cl.get("weight", 1.0))))
        # 器件 -> 所属簇索引集合
        self.ref_to_cluster = {}
        for ci, (refs, _) in enumerate(self.clusters):
            for r in refs:
                self.ref_to_cluster.setdefault(r, set()).add(ci)

    def _net_points(self, pts: list, positions: dict, angles: dict | None) -> list:
        a_map = angles or {}
        out = []
        for ref, dx0, dy0 in pts:
            c = self.board.comps[ref]
            a = a_map.get(ref, c.rotation)
            rx, ry = Comp.rot_off(dx0, dy0, (a - c.rotation) % 360.0)
            out.append((positions[ref][0] + rx, positions[ref][1] + ry, ref))
        return out

    def _mst_segments_for(self, net_idx: int, positions: dict, angles: dict | None) -> tuple:
        """返回 (mst_len, [(x1,y1,x2,y2, ref_a, ref_b), ...])，Prim 最小生成树边作为飞线近似。

        每条线段额外携带两端器件位号 ref_a/ref_b，供扇出方向熵与模块聚类引力按器件聚合。
        """
        _, _, raw = self.mst_nets[net_idx]
        pts = self._net_points(raw, positions, angles)  # [(x, y, ref), ...]
        n = len(pts)
        if n < 2:
            return 0.0, []
        used = [False] * n
        dist = [float("inf")] * n
        parent = [0] * n
        dist[0] = 0.0
        total = 0.0
        for _ in range(n):
            u = -1
            best = float("inf")
            for i in range(n):
                if not used[i] and dist[i] < best:
                    best, u = dist[i], i
            used[u] = True
            for v in range(n):
                if used[v]:
                    continue
                d = math.hypot(pts[u][0] - pts[v][0], pts[u][1] - pts[v][1])
                if d < dist[v]:
                    dist[v], parent[v] = d, u
        segs = []
        for i in range(1, n):
            p = parent[i]
            total += math.hypot(pts[i][0] - pts[p][0], pts[i][1] - pts[p][1])
            segs.append((pts[i][0], pts[i][1], pts[p][0], pts[p][1], pts[i][2], pts[p][2]))
        return total, segs

    def mst_cross_metrics(self, positions: dict, angles: dict | None = None) -> tuple:
        """全量计算非排除网络的 MST 总长 (mil) 与异网 MST 线段交叉对数。"""
        if not self.mst_nets:
            return 0.0, 0
        all_segs = []
        total_len = 0.0
        for i in range(len(self.mst_nets)):
            ln, segs = self._mst_segments_for(i, positions, angles)
            total_len += self.mst_nets[i][1] * ln
            all_segs.extend(segs)
        cross = 0
        for a in range(len(all_segs)):
            for b in range(a + 1, len(all_segs)):
                if _seg_proper_cross(all_segs[a], all_segs[b]):
                    cross += 1
        return total_len, cross

    def _overhang_vec(self, r: str) -> tuple:
        """返回 (左, 下, 右, 上) 四侧允许凸出板框外的正距离 mil（默认 0）。"""
        oh = self.overhang_allow.get(r, {})
        return (-oh.get("left", 0.0), -oh.get("bottom", 0.0), -oh.get("right", 0.0), -oh.get("top", 0.0))

    def _interior_bounds_for(self, r: str, angle: float | None = None) -> tuple:
        ox0, oy0, ox1, oy1 = self.board.outline_bbox
        c = self.board.comps[r]
        w, h = c.size_at(angle)
        m = self.margin
        ol, ob, orr, ot = self._overhang_vec(r)
        return ((ox0 - ol + w / 2) if ol > m else (ox0 + m + w / 2),
                (oy0 - ob + h / 2) if ob > m else (oy0 + m + h / 2),
                (ox1 + orr - w / 2) if orr > m else (ox1 - m - w / 2),
                (oy1 + ot - h / 2) if ot > m else (oy1 - m - h / 2))

    def _interior_bounds(self) -> dict:
        return {r: self._interior_bounds_for(r, c.rotation) for r, c in self.board.comps.items()}

    def angle_for(self, ref: str, angles: dict | None) -> float:
        return self.board.comps[ref].rotation if angles is None else angles.get(ref, self.board.comps[ref].rotation)

    def bbox_of(self, ref: str, positions: dict, angles: dict | None = None) -> tuple:
        return self.board.comps[ref].bbox_at(positions[ref], self.angle_for(ref, angles))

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

    def hard_edge_bounds(self, ref: str, angle: float | None = None) -> tuple | None:
        """返回指定器件的硬 board_edge 约束区间，把 (cx, cy) 允许范围叠加到 interior_bounds。"""
        a = self.angle_for(ref, {ref: angle} if angle is not None else None)
        w, h = self.board.comps[ref].size_at(a)
        lo_x, lo_y, hi_x, hi_y = self._interior_bounds_for(ref, a)
        ox0, oy0, ox1, oy1 = self.board.outline_bbox
        for it in self.constraints:
            lc = it["layout"]
            if lc["type"] != "board_edge" or not constraint_hard(it) or ref not in lc["refs"]:
                continue
            mn = float(lc.get("min_distance_mil", 0.0))
            mx = float(lc["max_distance_mil"])
            e = lc["edge"]
            if e == "left":
                lo_x = max(lo_x, ox0 + mn + w / 2)
                hi_x = min(hi_x, ox0 + mx + w / 2)
            elif e == "right":
                lo_x = max(lo_x, ox1 - mx - w / 2)
                hi_x = min(hi_x, ox1 - mn - w / 2)
            elif e == "bottom":
                lo_y = max(lo_y, oy0 + mn + h / 2)
                hi_y = min(hi_y, oy0 + mx + h / 2)
            elif e == "top":
                lo_y = max(lo_y, oy1 - mx - h / 2)
                hi_y = min(hi_y, oy1 - mn - h / 2)
        if lo_x > hi_x + 1e-3 or lo_y > hi_y + 1e-3:
            return None  # 区间自相矛盾（不可行）
        return (lo_x, lo_y, hi_x, hi_y)

    def box_bounds(self, ref: str, angle: float | None = None) -> tuple | None:
        a = self.angle_for(ref, {ref: angle} if angle is not None else None)
        bb = self._interior_bounds_for(ref, a)
        eb = self.hard_edge_bounds(ref, a)
        if eb is None:
            return None
        return (max(bb[0], eb[0]), max(bb[1], eb[1]), min(bb[2], eb[2]), min(bb[3], eb[3]))

    def move_is_legal(self, positions: dict, ref: str, center, angle: float | None = None,
                      angles: dict | None = None) -> bool:
        if ref not in self.movable_refs:
            same_xy = all(abs(center[i] - positions[ref][i]) < EPS for i in range(2))
            a_ok = angle is None or abs((angle - self.angle_for(ref, angles)) % 360.0) < 1e-6 or abs((angle - self.angle_for(ref, angles)) % 360.0 - 360.0) < 1e-6
            return same_xy and a_ok
        eff_angle = angle if angle is not None else self.angle_for(ref, angles)
        if not any(abs((eff_angle - al) % 360.0) < 1e-5 or abs((eff_angle - al) % 360.0 - 360.0) < 1e-5 for al in self.allowed_angles[ref]):
            return False
        cb = self.box_bounds(ref, eff_angle)
        if cb is None or not (cb[0] - EPS <= center[0] <= cb[2] + EPS and cb[1] - EPS <= center[1] <= cb[3] + EPS):
            return False
        c = self.board.comps[ref]
        nb = c.bbox_at(center, eff_angle)
        if not self._bbox_inside_outline(nb, ref):
            return False
        for other_ref, other in self.board.comps.items():
            if other_ref == ref or other.layer != c.layer:
                continue
            oa = angles.get(other_ref) if angles is not None else other.rotation
            ob = other.bbox_at(positions[other_ref], oa)
            if bbox_gap(nb, ob) < self.gap_req(ref, other_ref) - EPS:
                return False
        if self.hard_keepouts:
            pos_ov = dict(positions)
            pos_ov[ref] = list(center)
            ang_ov = dict(angles) if angles is not None else {}
            if angle is not None:
                ang_ov[ref] = eff_angle
            for kl in self.hard_keepouts:
                targets = keepout_targets(self.board, kl)
                if ref != kl["anchor_ref"] and ref not in targets:
                    continue
                rect = keepout_rect(self.board, kl, pos_ov, ang_ov)
                for tr in targets:
                    ta = self.angle_for(tr, ang_ov)
                    tb = self.board.comps[tr].bbox_at(pos_ov[tr], ta)
                    if bbox_gap(rect, tb) < -0.01:
                        return False
        return True

    def hard_violations(self, positions: dict, check_targets: list | None = None, angles: dict | None = None) -> list:
        out = []
        refs = check_targets or sorted(self.board.comps.keys())
        for r in refs:
            if r in self.immovable_refs:
                init = self.board.initial_centers[r]
                if math.hypot(positions[r][0] - init[0], positions[r][1] - init[1]) > 1e-3:
                    out.append(f"immovable_moved:{r}")
                if angles is not None and abs((angles.get(r, self.board.comps[r].rotation) - self.board.comps[r].rotation) % 360.0) > 1e-3:
                    out.append(f"immovable_rotated:{r}")
            elif angles is not None:
                av = angles.get(r, self.board.comps[r].rotation)
                if not any(abs((av - al) % 360.0) < 1e-4 or abs((av - al) % 360.0 - 360.0) < 1e-4 for al in self.allowed_angles[r]):
                    out.append(f"angle_not_allowed:{r}")
        checked_pairs = set()
        for r in refs:
            a = self.angle_for(r, angles)
            cb = self.box_bounds(r, a)
            nb = self.board.comps[r].bbox_at(positions[r], a)
            inside = self._bbox_inside_outline(nb, r)
            if r in self.movable_refs and (cb is None or not (cb[0] - EPS <= positions[r][0] <= cb[2] + EPS and cb[1] - EPS <= positions[r][1] <= cb[3] + EPS)):
                out.append(f"bbox_bounds_or_hard_edge:{r}")
            if r in self.movable_refs and not inside:
                out.append(f"outside_outline:{r}")
            for o in sorted(self.board.comps.keys()):
                if o == r or self.board.comps[o].layer != self.board.comps[r].layer:
                    continue
                pk = tuple(sorted((r, o)))
                if pk[0] not in self.movable_refs and pk[1] not in self.movable_refs:
                    continue
                if pk in checked_pairs:
                    continue
                checked_pairs.add(pk)
                ob = self.board.comps[o].bbox_at(positions[o], self.angle_for(o, angles))
                if bbox_gap(nb, ob) < self.gap_req(r, o) - EPS:
                    out.append(f"spacing:{pk[0]}-{pk[1]}")
        for it in self.constraints:
            if it.get("enforce_layer") != "B" or not constraint_hard(it):
                continue
            res = self._eval_one(it, positions, angles)
            if not res["satisfied"]:
                out.append(f"hard_constraint:{it['id']}")
        return sorted(set(out))

    def _bbox_inside_outline(self, nb: tuple, r: str) -> bool:
        # 与 box_bounds / edge_distance 统一使用 outline_bbox 作为板边基准，避免线宽外扩造成基准偏移
        ox0, oy0, ox1, oy1 = self.board.outline_bbox
        poly = self.board.outline_poly
        ol, ob, orr, ot = self._overhang_vec(r)
        for px, py in ((nb[0], nb[1]), (nb[2], nb[1]), (nb[2], nb[3]), (nb[0], nb[3])):
            ok = (poly is None and (ox0 - EPS <= px <= ox1 + EPS and oy0 - EPS <= py <= oy1 + EPS)) or (
                poly is not None and point_in_poly(px, py, poly))
            if not ok:
                # 仅允许在该器件显式声明负 min_distance_mil 对应的外凸带内越界（连续覆盖至板框 bbox 内部）
                in_x = (ox0 - EPS <= px <= ox1 + EPS)
                in_y = (oy0 - EPS <= py <= oy1 + EPS)
                in_strip = ((ol > 0 and in_y and ox0 - ol - EPS <= px <= ox1 + EPS) or
                            (orr > 0 and in_y and ox0 - EPS <= px <= ox1 + orr + EPS) or
                            (ob > 0 and in_x and oy0 - ob - EPS <= py <= oy1 + EPS) or
                            (ot > 0 and in_x and oy0 - EPS <= py <= oy1 + ot + EPS))
                if not in_strip:
                    return False
        return True

    def _eval_one(self, it: dict, positions: dict, angles: dict | None = None) -> dict:
        lc = it["layout"]
        t = lc["type"]
        hard = constraint_hard(it)
        layer = it.get("enforce_layer", "B")
        base = {"id": it["id"], "type": t, "priority": it.get("priority"), "enforce_layer": layer,
                "hard": hard, "quantified_rule": it.get("quantified_rule")}
        details = []
        if t == "decoupling_distance":
            lim = float(lc["max_distance_mil"])
            ics = lc_ic_refs(lc)
            for cap in lc["cap_refs"]:
                d = pad_distance(self.board, cap, ics, lc["power_net"], positions, lc.get("measure", "pad"), angles)
                details.append({"cap": cap, "ic_ref": lc["ic_ref"], "ic_refs": ics, "power_net": lc["power_net"],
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
            ics = lc_ic_refs(lc)
            for cap in lc["cap_refs"]:
                p = loop_perimeter(self.board, ics, cap, lc["power_net"], gnet, positions, angles)
                details.append({"cap": cap, "ic_ref": lc["ic_ref"], "ic_refs": ics, "power_net": lc["power_net"],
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
                d = edge_distance(self.board.comps[r].bbox_at(positions[r], self.angle_for(r, angles)), e, self.board.outline_bbox)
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
                    gap = bbox_gap(self.bbox_of(a, positions, angles), self.bbox_of(b, positions, angles))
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
        elif t == "proximity_distance":
            lim = float(lc["max_distance_mil"])
            meas = lc.get("measure", "pad")
            net = lc["net"]
            for r in lc["refs"]:
                d = pad_distance(self.board, r, lc["target_ref"], net, positions, meas, angles)
                details.append({"ref": r, "target_ref": lc["target_ref"], "net": net, "measure": meas,
                                "distance_mil": round(d, 3) if d is not None else None,
                                "max_distance_mil": lim, "ok": d is not None and d <= lim + 0.01})
            vals = [x["distance_mil"] for x in details if x["distance_mil"] is not None]
            ok = len(vals) == len(details) and all(x["ok"] for x in details)
            base.update(metric="max_proximity_distance_mil",
                        measured=round(max(vals), 3) if vals else None,
                        mean_measured=round(sum(vals) / len(vals), 3) if vals else None,
                        threshold=lim)
        elif t == "keepout_zone":
            rect = keepout_rect(self.board, lc, positions, angles)
            bad = []
            for tr in keepout_targets(self.board, lc):
                tb = self.bbox_of(tr, positions, angles)
                gap = bbox_gap(rect, tb)
                if gap < -0.01:
                    ox = min(rect[2], tb[2]) - max(rect[0], tb[0])
                    oy = min(rect[3], tb[3]) - max(rect[1], tb[1])
                    bad.append({"ref": tr, "overlap_area_mil2": round(ox * oy, 2),
                                "penetration_mil": round(-gap, 3), "ok": False})
            ok = not bad
            details.extend(bad)
            base.update(metric="keepout_intruding_refs", measured=len(bad),
                        threshold=0, keepout_rect_mil=[round(v, 2) for v in rect])
        base["details"] = details
        base["satisfied"] = ok
        base["status"] = ("satisfied" if ok else "violated") if layer == "B" else "human_review_required"
        return base

    def net_hpwl(self, positions: dict, angles: dict | None = None) -> float:
        total = 0.0
        a_map = angles or {}
        for _, w, pts in self.hpwl_nets:
            xs, ys = [], []
            for ref, dx0, dy0 in pts:
                c = self.board.comps[ref]
                a = a_map.get(ref, c.rotation)
                rx, ry = Comp.rot_off(dx0, dy0, (a - c.rotation) % 360.0)
                px, py = positions[ref]
                xs.append(px + rx)
                ys.append(py + ry)
            total += w * ((max(xs) - min(xs)) + (max(ys) - min(ys)))
        return total

    def evaluate(self, positions: dict, angles: dict | None = None, include_wiring: bool = False) -> dict:
        cres = [self._eval_one(it, positions, angles) for it in self.constraints]
        b_items = [r for r in cres if r["enforce_layer"] == "B"]
        sat = sum(1 for r in b_items if r["satisfied"])
        dec_vals, loop_vals, edge_vals = [], [], []
        for r in cres:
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
                g = bbox_gap(self.bbox_of(a, positions, angles), self.bbox_of(b, positions, angles))
                if g < -0.01:
                    overlaps += 1
                if min_gap is None or g < min_gap:
                    min_gap = g
        off_board = 0
        ox0, oy0, ox1, oy1 = self.board.outline_bbox
        for r in refs:
            if not self._bbox_inside_outline(self.bbox_of(r, positions, angles), r):
                off_board += 1
        hv = self.hard_violations(positions, angles=angles)
        rot_refs = sorted(r for r in self.movable_refs
                          if abs((self.angle_for(r, angles) - self.board.comps[r].rotation) % 360.0) > 1e-4
                          and abs((self.angle_for(r, angles) - self.board.comps[r].rotation) % 360.0 - 360.0) > 1e-4)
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
                "net_hpwl_mil": round(self.net_hpwl(positions, angles), 3),
                "mst_len_mil": (round(self.mst_cross_metrics(positions, angles)[0], 3) if self.mst_nets else None),
                "mst_crossings": (self.mst_cross_metrics(positions, angles)[1] if self.mst_nets else None),
                "rotated_movable_count": len(rot_refs),
            },
            "wiring": self._wiring_quality(positions, angles) if include_wiring else None,
        }

    def _wiring_quality(self, positions: dict, angles: dict | None) -> dict:
        """飞线质量多指标：严格交叉、近邻接触、扇出熵、簇引力（可视化热区数据源）。"""
        out = {"mst_len_mil": None, "crossings": 0, "near_touch": 0,
               "fanout_entropy": 0.0, "cluster_pull": 0.0, "cross_points": [],
               "dense_fanout_refs": []}
        if not self.mst_nets:
            return out
        total_len = 0.0
        all_segs = []
        per_ref = {}
        for i in range(len(self.mst_nets)):
            ln, segs = self._mst_segments_for(i, positions, angles)
            total_len += self.mst_nets[i][1] * ln
            all_segs.extend(segs)
            for s in segs:
                per_ref.setdefault(s[4], []).append(s)
                per_ref.setdefault(s[5], []).append(s)
        cross_pts = []
        for a in range(len(all_segs)):
            for b in range(a + 1, len(all_segs)):
                if _seg_proper_cross(all_segs[a], all_segs[b]):
                    ix = self._cross_point(all_segs[a], all_segs[b])
                    cross_pts.append({"a": all_segs[a][4:6], "b": all_segs[b][4:6],
                                      "x": round(ix[0], 2), "y": round(ix[1], 2)})
        near = 0
        if self.near_touch_gap > 0:
            for a in range(len(all_segs)):
                for b in range(a + 1, len(all_segs)):
                    if _seg_near_touch(all_segs[a], all_segs[b], self.near_touch_gap):
                        near += 1
        ent = sum(_fanout_entropy(segs) for segs in per_ref.values())
        # 簇引力（与 RatsnestTracker._cluster_total 同口径；独立于权重，供诊断）
        clu = 0.0
        for refs, w in self.clusters:
            xs = [positions[r][0] for r in refs]
            ys = [positions[r][1] for r in refs]
            cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
            for r in refs:
                d = math.hypot(positions[r][0] - cx, positions[r][1] - cy)
                if self.cluster_pull_radius > 0 and d <= self.cluster_pull_radius:
                    continue
                clu += w * (d if self.cluster_pull_radius <= 0 else (d - self.cluster_pull_radius))
        # 密集扇出：扇出数最多的器件
        dense = sorted(((r, len(segs), _fanout_entropy(segs)) for r, segs in per_ref.items()),
                       key=lambda t: (-t[1], -t[2]))[:12]
        out.update({
            "mst_len_mil": round(total_len, 3),
            "crossings": len(cross_pts),
            "near_touch": near,
            "fanout_entropy": round(ent, 4),
            "cluster_pull": round(clu, 3),
            "cross_points": cross_pts,
            "dense_fanout_refs": [{"ref": r, "fanout": n, "entropy": round(e, 4)} for r, n, e in dense],
        })
        return out

    @staticmethod
    def _cross_point(s1: tuple, s2: tuple) -> tuple:
        """两线段严格相交时的交点坐标。"""
        x1, y1, x2, y2 = _seg_coords(s1)
        x3, y3, x4, y4 = _seg_coords(s2)
        d = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(d) < 1e-12:
            return ((x1 + x2) / 2, (y1 + y2) / 2)
        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / d
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))

    def soft_item_cost(self, it: dict, positions: dict, angles: dict | None = None) -> float:
        lc = it["layout"]
        t = lc["type"]
        w = float(lc.get("weight", 1.0))
        cost = 0.0
        if t == "decoupling_distance":
            lim = float(lc["max_distance_mil"])
            ics = lc_ic_refs(lc)
            for cap in lc["cap_refs"]:
                d = pad_distance(self.board, cap, ics, lc["power_net"], positions, lc.get("measure", "pad"), angles)
                d = 100000.0 if d is None else d
                cost += w * (max(0.0, d - lim) * 20.0 + d)
        elif t == "loop_perimeter":
            lim = float(lc["max_perimeter_mil"])
            gnet = lc.get("ground_net", "GND")
            ics = lc_ic_refs(lc)
            for cap in lc["cap_refs"]:
                p = loop_perimeter(self.board, ics, cap, lc["power_net"], gnet, positions, angles)
                p = 100000.0 if p is None else p
                cost += w * (max(0.0, p - lim) * 10.0 + p)
        elif t == "board_edge":
            mn, mx, e = float(lc.get("min_distance_mil", 0.0)), float(lc["max_distance_mil"]), lc["edge"]
            for r in expand_refs(self.board, lc["refs"]):
                d = edge_distance(self.board.comps[r].bbox_at(positions[r], self.angle_for(r, angles)), e, self.board.outline_bbox)
                cost += w * (max(0.0, mn - d) + max(0.0, d - mx)) * 20.0
        elif t == "min_spacing":
            refs = expand_refs(self.board, lc["refs"])
            g = float(lc["min_gap_mil"])
            for i, a in enumerate(refs):
                for b in refs[i + 1:]:
                    if self.board.comps[a].layer != self.board.comps[b].layer:
                        continue
                    gap = bbox_gap(self.bbox_of(a, positions, angles), self.bbox_of(b, positions, angles))
                    cost += w * max(0.0, g - gap) * 20.0
        elif t == "proximity_distance":
            lim = float(lc["max_distance_mil"])
            for r in lc["refs"]:
                d = pad_distance(self.board, r, lc["target_ref"], lc["net"], positions,
                                 lc.get("measure", "pad"), angles)
                d = 100000.0 if d is None else d
                cost += w * (max(0.0, d - lim) * 20.0 + 0.5 * d)
        elif t == "keepout_zone":
            rect = keepout_rect(self.board, lc, positions, angles)
            for tr in keepout_targets(self.board, lc):
                tb = self.bbox_of(tr, positions, angles)
                gap = bbox_gap(rect, tb)
                if gap < 0:
                    ox = min(rect[2], tb[2]) - max(rect[0], tb[0])
                    oy = min(rect[3], tb[3]) - max(rect[1], tb[1])
                    cost += w * (5000.0 + min(ox, oy) * 50.0)
        return cost

    def soft_item_deps(self, it: dict) -> set | None:
        """返回影响该软约束代价的位号集合；返回 None 表示依赖面过大每次全量重算。"""
        lc = it["layout"]
        t = lc["type"]
        if t == "decoupling_distance" or t == "loop_perimeter":
            out = set(lc["cap_refs"]) | set(lc_ic_refs(lc))
            return out
        if t == "proximity_distance":
            return set(lc["refs"]) | {lc["target_ref"]}
        if t == "board_edge":
            refs = expand_refs(self.board, lc["refs"])
            return set(refs) if len(refs) <= 12 else None
        if t == "keepout_zone":
            tgts = keepout_targets(self.board, lc)
            return ({lc["anchor_ref"]} | set(tgts)) if len(tgts) <= 12 else None
        return None  # min_spacing 等两两约束直接全量重算

    def soft_cost(self, positions: dict, angles: dict | None = None, include_wire: bool = True) -> float:
        cost = 0.0
        for it in self.constraints:
            if it.get("enforce_layer") != "B":
                continue
            if constraint_hard(it):
                continue
            cost += self.soft_item_cost(it, positions, angles)
        disp = sum(math.hypot(positions[r][0] - self.board.initial_centers[r][0],
                              positions[r][1] - self.board.initial_centers[r][1])
                   for r in self.movable_refs)
        base_wl = cost + self.disp_weight * disp + (self.wirelength_weight * self.net_hpwl(positions, angles) if include_wire else 0.0)
        if include_wire and (self.mst_weight > 0 or self.cross_penalty > 0):
            mst_len, cross_n = self.mst_cross_metrics(positions, angles)
            base_wl += self.mst_weight * mst_len + self.cross_penalty * cross_n
        return base_wl


def _seg_coords(s: tuple) -> tuple:
    """兼容 4 元组 (x1,y1,x2,y2) 与带 ref 的 6 元组，仅取前 4 个坐标。"""
    return s[0], s[1], s[2], s[3]


def _seg_proper_cross(s1: tuple, s2: tuple) -> bool:
    """两线段严格内部相交（共享端点或共线接触不计，避免同器件相邻飞线误报）。"""
    x1, y1, x2, y2 = _seg_coords(s1)
    x3, y3, x4, y4 = _seg_coords(s2)
    if max(x1, x2) < min(x3, x4) - 1e-6 or max(x3, x4) < min(x1, x2) - 1e-6:
        return False
    if max(y1, y2) < min(y3, y4) - 1e-6 or max(y3, y4) < min(y1, y2) - 1e-6:
        return False

    def cross(ox, oy, ax, ay, bx, by):
        return (ax - ox) * (by - oy) - (ay - oy) * (bx - ox)

    d1 = cross(x1, y1, x2, y2, x3, y3)
    d2 = cross(x1, y1, x2, y2, x4, y4)
    if d1 * d2 < -1e-6:
        d3 = cross(x3, y3, x4, y4, x1, y1)
        d4 = cross(x3, y3, x4, y4, x2, y2)
        return d3 * d4 < -1e-6
    return False


def _seg_point_dist(s: tuple, px: float, py: float) -> float:
    """点到线段的最短距离（mil）。"""
    x1, y1, x2, y2 = _seg_coords(s)
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / l2
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _seg_min_dist(s1: tuple, s2: tuple) -> float:
    """两线段之间的最小距离（mil）。"""
    x1, y1, x2, y2 = _seg_coords(s1)
    x3, y3, x4, y4 = _seg_coords(s2)
    # 端点组合到另一线段的最短距离
    return min(_seg_point_dist(s1, x3, y3), _seg_point_dist(s1, x4, y4),
               _seg_point_dist(s2, x1, y1), _seg_point_dist(s2, x2, y2))


def _seg_near_touch(s1: tuple, s2: tuple, gap_mil: float) -> bool:
    """两异网飞线段在 gap_mil 内「近邻接触」——捕捉视觉上贴得极近/几乎相切、
    但未严格穿越的杂乱飞线（严格穿越由 _seg_proper_cross 单独计数）。"""
    return _seg_min_dist(s1, s2) <= gap_mil


def _fanout_entropy(segs: list, angle_bins: int = 8) -> float:
    """按线段起点的方向角分桶，返回方向分布的 Shannon 熵（0~ln(bins)）。

    同器件飞线若朝四面八方发散，熵高；成束走线熵低。segs 为带 ref 的 6 元组列表。
    """
    from collections import Counter
    cnt = Counter()
    for s in segs:
        x1, y1, x2, y2 = s[0], s[1], s[2], s[3]
        if x1 == x2 and y1 == y2:
            continue
        ang = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 360.0
        cnt[int(ang / (360.0 / angle_bins)) % angle_bins] += 1
    tot = sum(cnt.values())
    if tot == 0:
        return 0.0
    return -sum((c / tot) * math.log(c / tot) for c in cnt.values() if c > 0)


class RatsnestTracker:
    """增量维护 MST 飞线长、异网交叉数、近邻接触、扇出方向熵与模块簇引力。

    SA 单次移动只需重算受影响网络，新增软目标（近邻接触/扇出熵/簇引力）均按
    layoutOptions 权重接入，缺省权重为 0 时完全等价于旧行为。
    """

    def __init__(self, problem: LayoutProblem, positions: dict, angles: dict):
        self.p = problem
        p = problem
        self.enabled = bool(problem.mst_nets) and (
            problem.mst_weight > 0 or problem.cross_penalty > 0
            or problem.near_touch_pen > 0 or problem.cluster_pull_weight > 0)
        self.net_segs: dict[int, list] = {}
        self.net_len: dict[int, float] = {}
        self.mst_sum = 0.0
        self.cross_sum = 0
        self.near_cross_sum = 0
        self.cluster_sum = 0.0
        if self.enabled:
            for i in range(len(problem.mst_nets)):
                ln, segs = problem._mst_segments_for(i, positions, angles)
                self.net_len[i] = ln
                self.net_segs[i] = segs
                self.mst_sum += problem.mst_nets[i][1] * ln
            flat = [s for i in sorted(self.net_segs) for s in self.net_segs[i]]
            self.cross_sum = self._cross_count(flat, flat, self_cross=True)
            if p.near_touch_pen > 0 and p.near_touch_gap > 0:
                self.near_cross_sum = self._near_count(flat, flat, self_cross=True)
            if p.cluster_pull_weight > 0:
                self.cluster_sum = self._cluster_total(positions)

    # ---------- 严格穿越交叉 ----------
    @staticmethod
    def _cross_count(a_segs: list, b_segs: list, self_cross: bool = False) -> int:
        n_a, n_b = len(a_segs), len(b_segs)
        cnt = 0
        if self_cross:
            for i in range(n_a):
                for j in range(i + 1, n_a):
                    if _seg_proper_cross(a_segs[i], a_segs[j]):
                        cnt += 1
        else:
            for i in range(n_a):
                ai = a_segs[i]
                for j in range(n_b):
                    if _seg_proper_cross(ai, b_segs[j]):
                        cnt += 1
        return cnt

    def _local_cross(self, seg_map: dict, changed: set) -> int:
        chg = [s for i in sorted(changed) for s in seg_map.get(i, [])]
        rest = [s for i in sorted(seg_map) if i not in changed for s in seg_map[i]]
        return self._cross_count(chg, chg, True) + self._cross_count(chg, rest, False)

    # ---------- 近邻接触（软交叉） ----------
    @staticmethod
    def _near_count(a_segs: list, b_segs: list, self_cross: bool = False, gap: float = 0.0) -> int:
        n_a, n_b = len(a_segs), len(b_segs)
        cnt = 0
        if self_cross:
            for i in range(n_a):
                for j in range(i + 1, n_a):
                    if _seg_near_touch(a_segs[i], a_segs[j], gap):
                        cnt += 1
        else:
            for i in range(n_a):
                ai = a_segs[i]
                for j in range(n_b):
                    if _seg_near_touch(ai, b_segs[j], gap):
                        cnt += 1
        return cnt

    def _local_near(self, seg_map: dict, changed: set) -> int:
        chg = [s for i in sorted(changed) for s in seg_map.get(i, [])]
        rest = [s for i in sorted(seg_map) if i not in changed for s in seg_map[i]]
        gap = self.p.near_touch_gap
        # 自交叉（chg 内部）：规模小，直接 O(n²)
        cnt = self._near_count(chg, chg, True, gap)
        # chg × rest：用 uniform grid 加速，避免 O(chg × rest) 全量距离计算
        if not chg or not rest:
            return cnt
        cnt += self._near_via_grid(chg, rest, gap)
        return cnt

    @staticmethod
    def _near_via_grid(chg: list, rest: list, gap: float) -> int:
        """uniform grid 加速：rest 线段按包围盒落入网格，chg 只查邻格。"""
        cell = max(gap, 1.0)
        grid = {}
        for s in rest:
            x1, y1, x2, y2 = _seg_coords(s)
            minx, maxx = (x1, x2) if x1 <= x2 else (x2, x1)
            miny, maxy = (y1, y2) if y1 <= y2 else (y2, y1)
            gx0, gx1 = int(math.floor(minx / cell)), int(math.floor(maxx / cell))
            gy0, gy1 = int(math.floor(miny / cell)), int(math.floor(maxy / cell))
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    grid.setdefault((gx, gy), []).append(s)
        cnt = 0
        for s in chg:
            x1, y1, x2, y2 = _seg_coords(s)
            minx, maxx = (x1, x2) if x1 <= x2 else (x2, x1)
            miny, maxy = (y1, y2) if y1 <= y2 else (y2, y1)
            gx0, gx1 = int(math.floor((minx - gap) / cell)), int(math.floor((maxx + gap) / cell))
            gy0, gy1 = int(math.floor((miny - gap) / cell)), int(math.floor((maxy + gap) / cell))
            seen = set()
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    for t in grid.get((gx, gy), ()):
                        if id(t) in seen:
                            continue
                        seen.add(id(t))
                        if _seg_near_touch(s, t, gap):
                            cnt += 1
        return cnt

    # ---------- 扇出方向熵 ----------
    # 注：扇出方向分布（桶数/最大桶占比/熵）经随机布局对照验证无法区分好坏布局
    # （飞线方向由网络拓扑决定，与器件位置基本无关），故不作为优化目标；
    # 仅保留 _fanout_entropy 用于 wiring_quality 的密集扇出诊断输出。
    @staticmethod
    def _fanout_total(seg_map: dict) -> float:
        """全板扇出熵总和（仅诊断用，不进入 SA 代价）。"""
        from collections import defaultdict
        by_ref = defaultdict(list)
        for segs in seg_map.values():
            for s in segs:
                by_ref[s[4]].append(s)
                by_ref[s[5]].append(s)
        return sum(_fanout_entropy(segs) for segs in by_ref.values())

    # ---------- 模块簇引力 ----------
    def _cluster_total(self, positions: dict) -> float:
        """簇引力总和：簇内器件到簇质心的距离（可软钳制在半径内）。"""
        tot = 0.0
        for refs, w in self.p.clusters:
            xs = [positions[r][0] for r in refs]
            ys = [positions[r][1] for r in refs]
            cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
            for r in refs:
                d = math.hypot(positions[r][0] - cx, positions[r][1] - cy)
                if self.p.cluster_pull_radius > 0 and d <= self.p.cluster_pull_radius:
                    continue
                tot += w * (d if self.p.cluster_pull_radius <= 0
                            else (d - self.p.cluster_pull_radius))
        return tot

    # ---------- SA 增量接口 ----------
    def propose_delta(self, positions: dict, angles: dict, changed_refs) -> float:
        if not self.enabled:
            return 0.0
        changed = set()
        for r in changed_refs:
            changed |= self.p.ref_to_mst.get(r, set())
        changed_refs = set(changed_refs)
        self._pending_changed = changed
        if not changed:
            self._pending_segs, self._pending_mst, self._pending_cross = {}, {}, 0.0
            self._pending_near = self.near_cross_sum
            self._pending_cluster = self.cluster_sum
            return 0.0
        new_segs, new_mst = {}, {}
        mst_sum = self.mst_sum
        for i in changed:
            ln, segs = self.p._mst_segments_for(i, positions, angles)
            new_segs[i], new_mst[i] = segs, ln
            mst_sum += self.p.mst_nets[i][1] * ln - self.p.mst_nets[i][1] * self.net_len[i]
        old_cross = self._local_cross(self.net_segs, changed)
        merged = dict(self.net_segs)
        merged.update(new_segs)
        new_cross_local = self._local_cross(merged, changed)
        cross_sum = self.cross_sum - old_cross + new_cross_local
        # 近邻接触
        near_sum = self.near_cross_sum
        if self.p.near_touch_pen > 0 and self.p.near_touch_gap > 0:
            near_sum = (self.near_cross_sum
                        - self._local_near(self.net_segs, changed)
                        + self._local_near(merged, changed))
        # 簇引力
        cluster_sum = self.cluster_sum
        if self.p.cluster_pull_weight > 0:
            cluster_sum = self._cluster_total(positions)
        self._pending_segs, self._pending_mst = new_segs, new_mst
        self._pending_cross = cross_sum
        self._pending_near = near_sum
        self._pending_cluster = cluster_sum
        return (self.p.mst_weight * (mst_sum - self.mst_sum)
                + self.p.cross_penalty * (cross_sum - self.cross_sum)
                + self.p.near_touch_pen * (near_sum - self.near_cross_sum)
                + self.p.cluster_pull_weight * (cluster_sum - self.cluster_sum))

    def commit(self) -> None:
        if not self.enabled or not getattr(self, "_pending_segs", None):
            return
        for i, segs in self._pending_segs.items():
            self.net_segs[i] = segs
            self.net_len[i] = self._pending_mst[i]
        self.mst_sum = sum(self.p.mst_nets[i][1] * self.net_len[i] for i in self.net_len)
        self.cross_sum = self._pending_cross
        self.near_cross_sum = self._pending_near
        self.cluster_sum = self._pending_cluster
        self._pending_segs, self._pending_mst = {}, {}

    def current_cost(self) -> float:
        return (self.p.mst_weight * self.mst_sum
                + self.p.cross_penalty * self.cross_sum
                + self.p.near_touch_pen * self.near_cross_sum
                + self.p.cluster_pull_weight * self.cluster_sum)



class SoftCostTracker:
    """增量维护非硬 B 层软约束与位移代价，与 problem.soft_cost(include_wire=False) 等价。"""

    def __init__(self, problem: LayoutProblem, positions: dict, angles: dict):
        self.p = problem
        self.items = [it for it in problem.constraints
                      if it.get("enforce_layer") == "B" and not constraint_hard(it)]
        self.costs = [problem.soft_item_cost(it, positions, angles) for it in self.items]
        self.total = sum(self.costs)
        self.mov_set = set(problem.movable_refs)
        self.disp_sum = sum(math.hypot(positions[r][0] - problem.board.initial_centers[r][0],
                                       positions[r][1] - problem.board.initial_centers[r][1])
                            for r in self.mov_set)
        self.dep_map: dict[str, set] = {}
        self.always: set = set()
        for idx, it in enumerate(self.items):
            deps = problem.soft_item_deps(it)
            if deps is None:
                self.always.add(idx)
            else:
                for r in deps:
                    self.dep_map.setdefault(r, set()).add(idx)
        self._cur_positions = {r: list(v) for r, v in positions.items()}
        self._pending_costs = None
        self._pending_total = self.total
        self._pending_disp = self.disp_sum

    def _disp_of(self, r: str, pos: dict) -> float:
        ic = self.p.board.initial_centers[r]
        return math.hypot(pos[r][0] - ic[0], pos[r][1] - ic[1])

    def propose_cost(self, positions: dict, angles: dict, changed_refs) -> float:
        affected = set(self.always)
        chg_mov = set()
        for r in changed_refs:
            affected |= self.dep_map.get(r, set())
            if r in self.mov_set:
                chg_mov.add(r)
        new_costs = {}
        total = self.total
        for idx in affected:
            c = self.p.soft_item_cost(self.items[idx], positions, angles)
            new_costs[idx] = c
            total += c - self.costs[idx]
        disp = self.disp_sum
        for r in chg_mov:
            disp += self._disp_of(r, positions) - self._disp_of(r, self._cur_positions)
        self._pending_costs = new_costs
        self._pending_total = total
        self._pending_disp = disp
        self._pending_disp_refs = chg_mov
        self._pending_pos = positions
        return total + self.p.disp_weight * disp

    def current_cost(self) -> float:
        return self.total + self.p.disp_weight * self.disp_sum

    def commit(self) -> None:
        if self._pending_costs is None:
            return
        for idx, c in self._pending_costs.items():
            self.costs[idx] = c
        self.total = self._pending_total
        self.disp_sum = self._pending_disp
        for r in self._pending_disp_refs:
            self._cur_positions[r] = list(self._pending_pos[r])
        self._pending_costs = None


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
               title: str = "layout", prev_positions: dict | None = None, angles: dict | None = None) -> str:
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
                cp = board.comps[cap].pads_at(positions[cap], lc["power_net"], (angles or {}).get(cap))
                ip = board.comps[lc["ic_ref"]].pads_at(positions[lc["ic_ref"]], lc["power_net"], (angles or {}).get(lc["ic_ref"]))
                if cp and ip:
                    c0 = min(cp, key=lambda a: min(math.hypot(a[0] - b[0], a[1] - b[1]) for b in ip))
                    p0 = min(ip, key=lambda b: math.hypot(c0[0] - b[0], c0[1] - b[1]))
                    dec_pairs.append((c0, p0, math.hypot(c0[0] - p0[0], c0[1] - p0[1])))
        elif lc["type"] == "loop_perimeter":
            gnet = lc.get("ground_net", "GND")
            for cap in lc["cap_refs"]:
                iv = board.comps[lc["ic_ref"]].pads_at(positions[lc["ic_ref"]], lc["power_net"], (angles or {}).get(lc["ic_ref"]))
                ig = board.comps[lc["ic_ref"]].pads_at(positions[lc["ic_ref"]], gnet, (angles or {}).get(lc["ic_ref"]))
                cv = board.comps[cap].pads_at(positions[cap], lc["power_net"], (angles or {}).get(cap))
                cg = board.comps[cap].pads_at(positions[cap], gnet, (angles or {}).get(cap))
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
    for it in (problem.constraints if problem else []):
        lc = it["layout"]
        if lc["type"] == "keepout_zone":
            kr = keepout_rect(board, lc, positions, angles)
            lines.append(f'<rect x="{sx(kr[0]):.2f}" y="{sy(kr[3]):.2f}" width="{(kr[2]-kr[0])*scale:.2f}" '
                         f'height="{(kr[3]-kr[1])*scale:.2f}" fill="none" stroke="#f43f5e" stroke-width="1.4" '
                         f'stroke-dasharray="6,4"/><text x="{sx(kr[0])+3:.1f}" y="{sy(kr[3])+12:.1f}" '
                         f'fill="#fda4af" font-size="10">keepout {it["id"]}</text>')

    locked_set = set(problem.locked_refs) if problem else set()
    mov_set = set(problem.movable_refs) if problem else set()
    # 非 GND 小扇出网络飞线提示（淡蓝细线，展示连接聚类效果）
    if problem is not None:
        net_by_ref = {}
        for net, _, pts in problem.hpwl_nets:
            if len(pts) > 8:
                continue
            for ref, _, _ in pts:
                net_by_ref.setdefault(net, set()).add(ref)
        drawn = set()
        for refs in net_by_ref.values():
            rs = sorted(refs)
            if len(rs) < 2:
                continue
            for i in range(len(rs) - 1):
                a, b = rs[i], rs[i + 1]
                key = tuple(sorted((a, b)))
                if key in drawn:
                    continue
                drawn.add(key)
                pa, pb = positions[a], positions[b]
                lines.append(f'<line x1="{sx(pa[0]):.1f}" y1="{sy(pa[1]):.1f}" x2="{sx(pb[0]):.1f}" y2="{sy(pb[1]):.1f}" stroke="#60a5fa" stroke-width="0.6" opacity="0.22"/>')

    for ref in sorted(board.comps.keys()):
        c = board.comps[ref]
        ctr = positions[ref]
        ca = angles.get(ref) if angles is not None else None
        bx = c.bbox_at(ctr, ca)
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
        for px, py, pnet in c.pad_points_at(ctr, ca):
            col = "#f87171" if pnet not in ("", "GND", "GND1", "GND2") else "#4ade80"
            if ref in mov_set or pnet in ("5V", "3.3V", "+5V", "3V3"):
                lines.append(f'<circle cx="{sx(px):.1f}" cy="{sy(py):.1f}" r="1.4" fill="{col}"/>')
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
