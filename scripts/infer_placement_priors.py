#!/usr/bin/env python3
"""从真实 pcb dump 快照自动推断工程师级布局先验（元件组 + 模块分区）。

设计目标：把资深硬件工程师的隐性经验变成可计算、可校验、可生成约束草案的先验：
  1. 去耦电容组：两脚电容一端接 GND、一端接电源网 → 自动绑定到同电源网的 IC 电源脚
  2. 贴身信号组：专属信号网（仅连 2 个元件）两端的 LED/电阻/按键/电容/保护器件 → 就近成组
  3. 接口贴身组：连接器/USB/排针 + 保险丝/ESD/滤波/上拉器件 → 接口模块
  4. 电源链：输入 → 保险丝/电感 → 稳压器 → 输入/输出电容 → 负载 IC
  5. 功能模块分区：按专属信号网连通图做功能聚类，输出「先模块化后调整」的分组
输入为 easyeda pcb dump 的 JSON 结构，纯标准库，不依赖 EasyEDA 客户端。
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

GND_NAMES = {"GND", "AGND", "DGND", "PGND", "VSS", "VSSA"}
POWER_HINTS = ("3V3", "+3V3", "5V", "+5V", "UVCC", "VBUS", "VCC", "VDD", "VDDA", "1V8", "1V2", "VIN", "VOUT")
CAP_PREFIX = ("C", "EC", "C_")
IC_MIN_PADS = 3
CONNECTOR_PREFIX = ("J", "USB", "H", "P", "CON", "X", "CN")
LED_PREFIX = ("LED", "D", "L")
SWITCH_PREFIX = ("SW", "K", "S", "KEY")


def norm(s):
    return str(s or "").strip().upper()


def is_gnd(n):
    return norm(n) in GND_NAMES or norm(n).endswith("GND")


def is_power(n):
    nn = norm(n)
    return bool(nn) and not is_gnd(nn) and any(h in nn for h in POWER_HINTS)


def kind_of(comp):
    des = norm(comp.get("designator", ""))
    dev = norm(comp.get("device", ""))
    if des.startswith("USB") or des.startswith("CON") or des.startswith("CN") or "TYPE-C" in dev or "USB" in dev:
        return "connector"
    if des.startswith("H") or des.startswith("J") or des.startswith("P") or "PZ254" in dev or "排针" in dev:
        return "header"
    if des.startswith("LED") or "LED" in dev or "HSMG" in dev:
        return "led"
    if des.startswith("SW") or des.startswith("KEY") or "轻触开关" in dev or "SWITCH" in dev:
        return "switch"
    if des.startswith("F") or "MF-" in dev or "保险" in dev:
        return "fuse"
    if des.startswith("L") and not des.startswith("LED") or "电感" in dev:
        return "inductor"
    if des.startswith("Q") or "MOS" in dev or "8050" in dev:
        return "transistor"
    if des.startswith("C") and len(comp.get("pads", [])) == 2:
        return "cap"
    if des.startswith("R") and len(comp.get("pads", [])) == 2:
        return "res"
    if len(comp.get("pads", [])) >= IC_MIN_PADS:
        return "ic"
    return "other"


def pad_distance(c1, pnum1, c2, pnum2):
    p1 = next((p for p in c1["pads"] if str(p.get("padNumber")) == str(pnum1)), None)
    p2 = next((p for p in c2["pads"] if str(p.get("padNumber")) == str(pnum2)), None)
    if not p1 or not p2 or p1.get("x") is None or p2.get("x") is None:
        return None
    return round(((p1["x"] - p2["x"]) ** 2 + (p1["y"] - p2["y"]) ** 2) ** 0.5, 3)


def infer(board, power_nets=None):
    comps = board.get("components", [])
    by_des = {c["designator"]: c for c in comps}
    kinds = {c["designator"]: kind_of(c) for c in comps}
    net2comps = defaultdict(lambda: defaultdict(list))
    for c in comps:
        for p in c.get("pads", []):
            n = p.get("net", "")
            if n:
                net2comps[n][c["designator"]].append(str(p.get("padNumber", "")))
    ground = set(n for n in net2comps if is_gnd(n))
    powers = set(n for n in net2comps if is_power(n))
    if power_nets:
        powers = set(power_nets) | powers
    powers -= ground

    # 1. 去耦电容组：两脚电容 {GND, PWR}，绑定同一 PWR 网上的 IC
    dec_groups = []
    for c in comps:
        des = c["designator"]
        if kinds[des] != "cap":
            continue
        nets = {n for n in net2comps if des in net2comps[n]}
        if len(nets) != 2 or not (nets & ground):
            continue
        pwr = list(nets - ground)[0]
        if pwr not in powers:
            continue
        ics = [d for d, pads in net2comps[pwr].items() if kinds[d] == "ic"]
        dec_groups.append({
            "cap": des, "power_net": pwr, "candidate_ics": ics,
            "nets": sorted(nets),
            "measured_pad_dist_mil": {ic: min(
                (d for d in (pad_distance(c, pc, by_des[ic], pi)
                             for pc in net2comps[pwr][des] for pi in net2comps[pwr][ic]) if d is not None),
                default=None) for ic in ics},
        })

    # 按 (power_net, ics) 聚合去耦电容组
    cap_clusters = defaultdict(list)
    for g in dec_groups:
        cap_clusters[(g["power_net"], tuple(sorted(g["candidate_ics"])))].append(g["cap"])
    dec_cap_groups = [
        {"power_net": k[0], "target_ics": list(k[1]), "caps": sorted(v),
         "suggested_constraint": f"decoupling_distance({','.join(sorted(v))} -> {','.join(k[1])}, net={k[0]}) <= 100 mil"}
        for k, v in cap_clusters.items()
    ]

    # 2. 专属信号网贴身组（两元件网，非电源/地）
    local_pairs = []
    module_links = []
    for n, dmap in net2comps.items():
        if is_gnd(n) or len(dmap) > 3:
            continue
        # 电源网本身跳过，但「连接器↔保险丝/电感」的直连输入保护链属于贴身经验，破例保留
        pwr_net = n in powers
        ds = sorted(dmap)
        if pwr_net and not any(kinds[d] in ("connector", "fuse", "inductor") for d in ds):
            continue
        # 排针 header <-> 主控 IC 的并行 IO 属于模块间连接，而非「贴身元件组」，单独归类避免噪声
        if len(ds) == 2 and set(kinds[d] for d in ds) == {"header", "ic"}:
            module_links.append({"net": n, "a": ds[0], "b": ds[1], "role": "模块间接口信号"})
            continue
        # 3 元件网若含连接器，优先以连接器为锚点（ESD/滤波/分压必须贴近接口）
        anchors = [d for d in ds if kinds[d] == "connector"]
        cand = []
        pairs = [(anchors[0], o) for o in ds if o != anchors[0]] if anchors else [
            (ds[i], ds[j]) for i in range(len(ds)) for j in range(i + 1, len(ds))]
        for a, b in pairs:
            ka, kb = kinds[a], kinds[b]
            role = None
            if "led" in (ka, kb) and "res" in (ka, kb):
                role = ("LED限流电阻贴身", 10)
            elif "switch" in (ka, kb) and "res" in (ka, kb):
                role = ("按键上拉/下拉电阻贴身", 10)
            elif "fuse" in (ka, kb) and "connector" in (ka, kb):
                role = ("接口输入保险丝贴身", 10)
            elif "cap" in (ka, kb):
                role = ("信号滤波/ESD电容贴身", 9)
            elif "fuse" in (ka, kb) or ("connector" in (ka, kb) and "res" in (ka, kb)):
                role = ("接口保护/分压器件贴身", 8)
            elif "connector" in (ka, kb) or "header" in (ka, kb):
                role = ("接口信号贴身", 5)
            elif "res" in (ka, kb) and "ic" in (ka, kb):
                role = ("上拉/串联电阻贴身", 6)
            if not role:
                continue
            da = min((pad_distance(by_des[a], pa, by_des[b], pb)
                      for pa in dmap[a] for pb in dmap[b]), default=None)
            if da is None:
                continue
            cand.append((role[1], -da, a, b, role[0], da))
        if cand:
            cand.sort(reverse=True)
            _, _, a, b, role, da = cand[0]
            local_pairs.append({
                "net": n, "a": a, "b": b, "role": role,
                "measured_pad_dist_mil": da,
                "suggested_constraint": f"proximity_distance({a}, {b}, net={n}) <= 200 mil",
            })

    # 2b. 二级锚定：按键/复位信号的上拉电阻，除贴按键外还应贴主控 IC 输入脚
    secondary_anchors = []
    for r in [c["designator"] for c in comps if kinds[c["designator"]] == "res"]:
        rnets = [n for n in net2comps if r in net2comps[n]]
        if len(rnets) != 2:
            continue
        # 情况 A：一端电源/地，另一端同时有按键与 IC
        n_pwr = [n for n in rnets if n in ground or n in powers]
        n_sig = [n for n in rnets if n not in ground and n not in powers]
        candidates = []
        if n_pwr and len(n_sig) == 1:
            n = n_sig[0]
            if any(kinds[d] == "switch" for d in net2comps[n]):
                candidates.append((n, [d for d in net2comps[n] if kinds[d] == "ic"]))
        # 情况 B：一端是按键专属网，另一端是含 IC 的信号网（上拉电阻跨接按键与主控）
        if not candidates:
            for n_sw in rnets:
                if any(kinds[d] == "switch" for d in net2comps[n_sw]):
                    for n_ic in rnets:
                        if n_ic != n_sw:
                            ics = [d for d in net2comps[n_ic] if kinds[d] == "ic"]
                            if ics:
                                candidates.append((n_ic, ics))
        for n, ics in candidates:
            for ic in ics:
                da = min((pad_distance(by_des[r], pr, by_des[ic], pi)
                          for pr in net2comps[n].get(r, []) for pi in net2comps[n][ic]), default=None)
                secondary_anchors.append({
                    "res": r, "ic": ic, "net": n,
                    "role": "按键上拉电阻到主控输入脚贴身", "measured_pad_dist_mil": da,
                    "suggested_constraint": f"proximity_distance({r}, {ic}, net={n}) <= 380 mil",
                })

    # 3. 接口贴身组：连接器/USB/排针与共享网上的保护/滤波/上拉器件
    interface_groups = []
    for conn in [c["designator"] for c in comps if kinds[c["designator"]] in ("connector", "header")]:
        touch = defaultdict(list)
        for n, dmap in net2comps.items():
            if conn not in dmap:
                continue
            for d in dmap:
                if d != conn and kinds[d] in ("fuse", "cap", "res", "led", "transistor", "ic"):
                    touch[d].append(n)
        if touch:
            interface_groups.append({
                "anchor": conn, "anchor_kind": kinds[conn],
                "nearby": {d: sorted(set(ns)) for d, ns in sorted(touch.items())},
                "suggested_edge": "bottom/top/side 按板框与插拔方向锚定",
                "suggested_keepout": f"keepout_zone(anchor={conn}, depth=250 mil) 内侵入器件数=0",
            })

    # 4. 电源链：从输入源出发按共享电源网串联
    power_chain = []
    for pwr in sorted(powers):
        members = sorted(net2comps[pwr])
        regulators = [d for d in members if kinds[d] == "ic" and pwr in [n for n, dm in net2comps.items() if kinds.get(d) == "ic"]]
        passives = [d for d in members if kinds[d] in ("cap", "fuse", "inductor", "res")]
        if regulators or len(passives) >= 2:
            power_chain.append({"power_net": pwr, "regulators": [d for d in members if kinds[d] == "ic"],
                                "passives": passives, "all_members": members})

    # 5. 功能模块分区：专属信号网（2~3 个元件）连通分量
    parent = {c["designator"]: c["designator"] for c in comps}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for n, dmap in net2comps.items():
        if n in ground or n in powers:
            continue
        ds = list(dmap)
        if 2 <= len(ds) <= 3:
            for d in ds[1:]:
                union(ds[0], d)
    groups = defaultdict(list)
    for d in parent:
        groups[find(d)].append(d)
    modules = []
    for root, ds in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(ds) < 2:
            continue
        net_count = sum(1 for n, dm in net2comps.items()
                        if n not in ground and n not in powers and set(dm) & set(ds))
        modules.append({"members": sorted(ds), "size": len(ds), "internal_signal_nets": net_count,
                        "kinds": sorted(set(kinds[d] for d in ds))})

    return {
        "board_summary": {"components": len(comps), "nets": len(net2comps),
                          "ground_nets": sorted(ground), "power_nets": sorted(powers)},
        "component_kinds": kinds,
        "decoupling_groups": dec_cap_groups,
        "local_pairs": local_pairs,
        "secondary_anchors": secondary_anchors,
        "module_links": module_links,
        "interface_groups": interface_groups,
        "power_chains": power_chain,
        "functional_modules": modules,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    raw = json.loads(Path(args.board).read_text(encoding="utf-8"))
    board = raw if "components" in raw else raw.get("result", raw)
    res = infer(board)
    Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print("power nets:", res["board_summary"]["power_nets"])
    print("decoupling groups:", len(res["decoupling_groups"]))
    for g in res["decoupling_groups"]:
        print("  ", g["power_net"], g["caps"], "->", g["target_ics"])
    print("local pairs:", len(res["local_pairs"]))
    for p in res["local_pairs"]:
        print(f"   {p['role']}: {p['a']}<->{p['b']} (net={p['net']}, d={p['measured_pad_dist_mil']})")
    print("interface groups:", len(res["interface_groups"]),
          [g["anchor"] for g in res["interface_groups"]])
    print("functional modules:", len(res["functional_modules"]))
    for m in res["functional_modules"]:
        print("  ", m["size"], m["members"])


if __name__ == "__main__":
    main()
