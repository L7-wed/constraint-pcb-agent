#!/usr/bin/env python3
"""AI 策略调度层：规范表 + 真实板快照 → 布线策略与求解请求序列。

边界（本项目核心主张）：
- 本层只输出「顺序、拓扑、仲裁、重排、求解请求参数」，绝不输出走线坐标；
- 几何由确定性求解器 pcb route solve 计算，并由 pcb route check 独立复验；
- 所有网络、焊盘编号、线宽数值来自 pcb dump --include-copper 真实板快照，
  不从模型记忆或自然语言猜测。

用法：
  python3 scripts/strategy.py --spec cases/case1_mcu_min/constraints.json \
      --board evidence/phase1/board-case1.json \
      --out evidence/phase1/case1-strategy.json \
      --emit-requests evidence/phase1/requests
"""
import argparse
import json
import re
from pathlib import Path

PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2}
LAYER_RANK = {"A": 0, "B": 1, "C": 2}
MAX_ROUNDS = 4
COORD_KEYS = {"x", "y", "startx", "starty", "endx", "endy",
              "coordinates", "points", "path", "track", "via", "polyline"}


def collect_nets(spec: dict) -> dict:
    """从约束 scope 抽取网络名，推导每条网络的策略权重。"""
    weights = {}
    for c in spec["constraints"]:
        scope = str(c.get("scope", ""))
        nets = re.findall(r"net:([A-Za-z0-9_+\-.]+)", scope)
        for n in nets:
            w = weights.setdefault(n, {"net": n, "max_priority": "P2",
                                       "constraints": [], "topology": [],
                                       "score": 0})
            if PRIORITY_RANK[c["priority"]] < PRIORITY_RANK[w["max_priority"]]:
                w["max_priority"] = c["priority"]
            w["constraints"].append(c["id"])
            # B/C 层约束人工最难保证，优先交给策略层前置处理
            w["score"] += 100 * (3 - PRIORITY_RANK[c["priority"]]) + (3 - LAYER_RANK[c["enforce_layer"]])
            if "net-path --through" in str(c.get("verify_command", "")):
                w["topology"].append({"constraint": c["id"],
                                      "requirement": c["quantified_rule"],
                                      "verify": "pcb net-path --through"})
    return weights


def extract_pairs(board: dict) -> list:
    """从真实板快照提取同网、跨器件的候选端点对。"""
    by_net = {}
    for comp in board.get("components", []):
        des = comp.get("designator")
        for pad in comp.get("pads", []):
            net, num = pad.get("net", ""), str(pad.get("padNumber", ""))
            if net and num:
                by_net.setdefault(net, []).append(f"{des}.{num}")
    return [{"net": n, "pads": sorted(v)} for n, v in sorted(by_net.items()) if len(v) >= 2]


def routed_nets(board: dict) -> dict:
    lines = board.get("copper", {}).get("lines", [])
    out = {}
    for ln in lines:
        n = ln.get("net", "")
        if not n:
            continue
        r = out.setdefault(n, {"segments": 0, "locked": True})
        r["segments"] += 1
        r["locked"] = r["locked"] and bool(ln.get("locked"))
    return out


def find_coord_keys(obj, path="", acc=None):
    if acc is None:
        acc = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in COORD_KEYS:
                acc.append(path + "." + str(k))
            find_coord_keys(v, path + "." + str(k), acc)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            find_coord_keys(v, f"{path}[{i}]", acc)
    return acc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--board", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--emit-requests")
    ap.add_argument("--max-rounds", type=int, default=MAX_ROUNDS)
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    board = json.loads(Path(args.board).read_text(encoding="utf-8"))
    rules = board.get("rules", {})
    width = rules.get("trackWidthMil", 10)
    already = routed_nets(board)
    pairs = extract_pairs(board)
    weights = collect_nets(spec)

    # 排序：P0 关键网优先 → B/C 层约束优先 → 网络名稳定排序（保证可复现）
    def rank(p):
        w = weights.get(p["net"], {"max_priority": "P2", "score": 0})
        return (PRIORITY_RANK[w["max_priority"]], -w["score"], p["net"])

    ordered = sorted(pairs, key=rank)
    requests, routing_order = [], []
    for i, p in enumerate(ordered):
        n = p["net"]
        w = weights.get(n, {"max_priority": "P2", "constraints": [],
                            "topology": [], "score": 0})
        status = "already_routed" if n in already else "pending"
        if status == "already_routed":
            status_detail = f"快照中已有 {already[n]['segments']} 段铜，locked={already[n]['locked']}；连通性以 pcb net-path 举证为准"
        else:
            status_detail = "快照中无该网铜线，需生成求解请求"
        routing_order.append({
            "order": i + 1, "net": n, "status": status,
            "locked_in_board": bool(already.get(n, {}).get("locked")),
            "status_detail": status_detail,
            "priority": w["max_priority"],
            "constraint_ids": w["constraints"],
            "topology_requirements": w["topology"],
            "pads": p["pads"],
            "lock_after_write": w["max_priority"] == "P0",
        })
        if status == "pending" and len(p["pads"]) >= 2:
            requests.append({
                "request_id": f"REQ-{i+1:03d}",
                "net": n,
                "command": "pcb route solve",
                "args": {
                    "schemaVersion": 1, "units": "mil", "net": n, "layer": 1,
                    "widthMil": width, "from": p["pads"][0], "to": p["pads"][1],
                    "stepMil": 5, "maxDetourMil": 200, "maxStates": 100000,
                },
                "independent_check": "pcb route check --board <同板快照> --from <本请求> --plan <求解结果>",
                "write_back": "scripts/apply_plan.py（typed action）+ pcb track-lock（仅 P0）",
            })

    strategy = {
        "ok": True,
        "spec": str(Path(args.spec).resolve()),
        "board": str(Path(args.board).resolve()),
        "board_semantic_sha256": board.get("semanticSha256"),
        "board_rules_source": rules.get("source"),
        "generated_by": "scripts/strategy.py（确定性策略编排，非坐标生成）",
        "boundary": "AI 策略层不输出任何走线坐标；几何由 pcb route solve 计算、route check 独立复验",
        "routing_order": routing_order,
        "solve_requests": requests,
        "topology_constraints": [
            {"constraint": c["id"], "requirement": c["quantified_rule"],
             "verify": c["verify_command"]}
            for c in spec["constraints"]
            if "net-path --through" in str(c.get("verify_command", ""))
        ],
        "lock_policy": {
            "lock_after_write": [r["net"] for r in routing_order if r["lock_after_write"]],
            "never_rip_up_locked": True,
            "command": "pcb track-lock --net <P0关键网>",
        },
        "conflict_arbitration": {
            "order": ["P0", "P1", "P2"],
            "rule": "约束冲突时优先满足 P0，必要时降级 P2；每次降级必须留痕",
            "audit_fields": ["constraint_id", "decided_by", "reason",
                             "round", "human_confirmed", "timestamp"],
            "forbidden": "不得静默牺牲 P0，不得放宽数值容差消除 verified:false（bug #258）",
        },
        "locked_nets_in_board": [r["net"] for r in routing_order if r["locked_in_board"]],
        "rip_up_order": {
            "candidates": [r["net"] for r in reversed(routing_order)
                           if r["status"] == "pending" and not r["lock_after_write"]
                           and not r["locked_in_board"]],
            "excluded": [r["net"] for r in routing_order
                         if r["locked_in_board"] or r["lock_after_write"]],
            "rule": "失败网按优先级逆序重排，先拆 P2 再拆 P1；已锁定或 P0 网络一律不拆",
            "command": "pcb route.rip_up --net <待重排网>",
        },
        "iteration_policy": {
            "max_rounds": args.max_rounds,
            "convergence": "每轮记录 P0 违反项数与 DRC 违规数，二者均不上升且 P0 归零视为收敛",
            "on_no_convergence": "输出人工介入清单与当前最佳快照，不假装成功、不死循环",
            "log_per_round": ["solve 请求", "搜索预算", "route check 报告", "DRC 收敛曲线"],
        },
        "evidence_bindings": [
            {"constraint": c["id"], "priority": c["priority"],
             "enforce_layer": c["enforce_layer"], "verify_command": c["verify_command"]}
            for c in spec["constraints"]
        ],
    }

    # 坐标红线自检：策略产物中不得出现任何坐标字段
    leaked = find_coord_keys({"routing_order": strategy["routing_order"],
                              "solve_requests": strategy["solve_requests"]})
    strategy["no_coordinate_leak"] = not leaked
    strategy["leaked_coordinate_keys"] = leaked
    strategy["ok"] = not leaked

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(strategy, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.emit_requests:
        d = Path(args.emit_requests)
        d.mkdir(parents=True, exist_ok=True)
        for r in requests:
            (d / f"{r['request_id']}.json").write_text(
                json.dumps(r["args"], ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "ok": strategy["ok"], "nets": len(routing_order),
        "pending_requests": len(requests),
        "already_routed": [r["net"] for r in routing_order if r["status"] == "already_routed"],
        "no_coordinate_leak": strategy["no_coordinate_leak"],
        "out": args.out,
    }, ensure_ascii=False, indent=2))
    return 0 if strategy["ok"] else 2


if __name__ == "__main__":
    main()
