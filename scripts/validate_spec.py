#!/usr/bin/env python3
"""约束规范表校验器（纯标准库，无第三方依赖）。

除 JSON Schema 结构校验外，实现项目硬门禁：
- 低置信度 (<0.85) 或来源缺失 → 阻断（exit 2）
- 量化规则含模糊词（尽量/远离/尽可能/适当等）→ 阻断
- 约束 ID 重复或格式不符 → 阻断
- A 类约束若缺少可编译的 eda_action → 警告（不阻断，但在编译阶段显式跳过）

用法：
  python3 scripts/validate_spec.py --spec cases/case1_mcu_min/constraints.json [--out report.json]
"""
import argparse
import json
import re
import sys
from pathlib import Path

ID_PATTERN = re.compile(r"^C-[A-Z0-9]+-\d{3}$")
REQUIRED_TOP = ["schemaVersion", "project", "constraints"]
REQUIRED_ITEM = ["id", "source", "scope", "quantified_rule", "priority",
                 "enforce_layer", "verify_command", "confidence", "human_confirmed"]
VAGUE_WORDS = ["尽量", "尽可能", "适当", "远离", "合理", "接近", "越短越好",
               "as close as possible", "as much as possible", "reasonable", "far from"]
ALLOWED_CMD = {
    "pcb config clearance", "pcb config track", "pcb config via",
    "pcb config bind", "pcb net-class create",
}
LAYOUT_TYPES = {"decoupling_distance", "loop_perimeter", "board_edge", "min_spacing",
                "proximity_distance", "keepout_zone"}
EDGES = {"left", "right", "top", "bottom"}


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def _is_str_list(v) -> bool:
    return isinstance(v, list) and bool(v) and all(isinstance(x, str) and x for x in v)


def validate_layout(lc, tag: str) -> list:
    """layout 布局约束字段校验（纯函数，返回错误列表）。"""
    errs = []
    if not isinstance(lc, dict):
        return [f"{tag} layout 必须是对象"]
    ltype = lc.get("type")
    if ltype not in LAYOUT_TYPES:
        return [f"{tag} layout.type 非法: {ltype}（允许 {sorted(LAYOUT_TYPES)}）"]
    if "hard" in lc and not isinstance(lc["hard"], bool):
        errs.append(f"{tag} layout.hard 必须是布尔值")
    if "weight" in lc and (not _is_num(lc["weight"]) or lc["weight"] <= 0):
        errs.append(f"{tag} layout.weight 必须是 >0 的有限数值")

    if ltype == "decoupling_distance":
        if not _is_str_list(lc.get("cap_refs")):
            errs.append(f"{tag} decoupling_distance 需要非空字符串数组 cap_refs")
        if not isinstance(lc.get("ic_ref"), str) or not lc["ic_ref"]:
            errs.append(f"{tag} decoupling_distance 缺少 ic_ref")
        if not isinstance(lc.get("power_net"), str) or not lc["power_net"]:
            errs.append(f"{tag} decoupling_distance 缺少 power_net")
        if not _is_num(lc.get("max_distance_mil")) or lc["max_distance_mil"] <= 0:
            errs.append(f"{tag} decoupling_distance max_distance_mil 必须 >0")
        if lc.get("measure", "pad") not in ("pad", "center"):
            errs.append(f"{tag} decoupling_distance measure 仅允许 pad|center")
        if "ic_refs" in lc and not _is_str_list(lc["ic_refs"]):
            errs.append(f"{tag} {ltype} ic_refs 若提供必须为非空字符串数组")
    elif ltype == "loop_perimeter":
        if not _is_str_list(lc.get("cap_refs")):
            errs.append(f"{tag} loop_perimeter 需要非空字符串数组 cap_refs")
        if not isinstance(lc.get("ic_ref"), str) or not lc["ic_ref"]:
            errs.append(f"{tag} loop_perimeter 缺少 ic_ref")
        if not isinstance(lc.get("power_net"), str) or not lc["power_net"]:
            errs.append(f"{tag} loop_perimeter 缺少 power_net")
        if "ground_net" in lc and (not isinstance(lc["ground_net"], str) or not lc["ground_net"]):
            errs.append(f"{tag} loop_perimeter ground_net 必须为非空字符串")
        if not _is_num(lc.get("max_perimeter_mil")) or lc["max_perimeter_mil"] <= 0:
            errs.append(f"{tag} loop_perimeter max_perimeter_mil 必须 >0")
        if "ic_refs" in lc and not _is_str_list(lc["ic_refs"]):
            errs.append(f"{tag} loop_perimeter ic_refs 若提供必须为非空字符串数组")
    elif ltype == "board_edge":
        if not _is_str_list(lc.get("refs")):
            errs.append(f"{tag} board_edge 需要非空字符串数组 refs")
        if lc.get("edge") not in EDGES:
            errs.append(f"{tag} board_edge edge 必须为 left|right|top|bottom")
        if not _is_num(lc.get("max_distance_mil")) or lc["max_distance_mil"] <= 0:
            errs.append(f"{tag} board_edge max_distance_mil 必须 >0")
        if "min_distance_mil" in lc:
            if not _is_num(lc["min_distance_mil"]) or lc["min_distance_mil"] < -100:
                errs.append(f"{tag} board_edge min_distance_mil 必须 >=-100（负值仅用于插接件外壳微凸出板框）")
            elif _is_num(lc.get("max_distance_mil")) and lc["min_distance_mil"] > lc["max_distance_mil"]:
                errs.append(f"{tag} board_edge min_distance_mil 不得大于 max_distance_mil")
    elif ltype == "min_spacing":
        if not _is_str_list(lc.get("refs")):
            errs.append(f"{tag} min_spacing 需要非空字符串数组 refs（['*'] 表示全部）")
        if not _is_num(lc.get("min_gap_mil")) or lc["min_gap_mil"] < 0:
            errs.append(f"{tag} min_spacing min_gap_mil 必须 >=0")
    elif ltype == "proximity_distance":
        if not _is_str_list(lc.get("refs")):
            errs.append(f"{tag} proximity_distance 需要非空字符串数组 refs")
        if not isinstance(lc.get("target_ref"), str) or not lc["target_ref"]:
            errs.append(f"{tag} proximity_distance 缺少 target_ref")
        if not isinstance(lc.get("net"), str) or not lc["net"]:
            errs.append(f"{tag} proximity_distance 缺少 net")
        if not _is_num(lc.get("max_distance_mil")) or lc["max_distance_mil"] <= 0:
            errs.append(f"{tag} proximity_distance max_distance_mil 必须 >0")
        if lc.get("measure", "pad") not in ("pad", "center"):
            errs.append(f"{tag} proximity_distance measure 仅允许 pad|center")
    elif ltype == "keepout_zone":
        if not isinstance(lc.get("anchor_ref"), str) or not lc["anchor_ref"]:
            errs.append(f"{tag} keepout_zone 缺少 anchor_ref")
        if lc.get("edge") not in EDGES:
            errs.append(f"{tag} keepout_zone edge 必须为 left|right|top|bottom")
        if not _is_num(lc.get("depth_mil")) or lc["depth_mil"] <= 0:
            errs.append(f"{tag} keepout_zone depth_mil 必须 >0")
        if "side_margin_mil" in lc and (not _is_num(lc["side_margin_mil"]) or lc["side_margin_mil"] < 0):
            errs.append(f"{tag} keepout_zone side_margin_mil 必须 >=0")
        if not _is_str_list(lc.get("refs")):
            errs.append(f"{tag} keepout_zone 需要非空字符串数组 refs（['*'] 表示除 anchor_ref 外全部）")
    return errs


def validate(spec: dict) -> dict:
    errors, warnings = [], []
    if not isinstance(spec, dict):
        return {"ok": False, "errors": ["根节点必须是对象"], "warnings": []}
    for k in REQUIRED_TOP:
        if k not in spec:
            errors.append(f"缺少顶层必填字段: {k}")
    if spec.get("schemaVersion") != 1:
        errors.append("schemaVersion 必须为 1")
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings}

    constraints = spec["constraints"]
    if not isinstance(constraints, list) or not constraints:
        errors.append("constraints 必须是非空数组")
        return {"ok": False, "errors": errors, "warnings": warnings}

    seen = set()
    stats = {"total": len(constraints), "A": 0, "B": 0, "C": 0,
             "P0": 0, "P1": 0, "P2": 0, "blocked": 0}

    for idx, c in enumerate(constraints):
        tag = f"constraints[{idx}]"
        if not isinstance(c, dict):
            errors.append(f"{tag} 必须是对象")
            continue
        for k in REQUIRED_ITEM:
            if k not in c:
                errors.append(f"{tag} 缺少必填字段: {k}")
        cid = c.get("id", "")
        if not ID_PATTERN.match(str(cid)):
            errors.append(f"{tag} id 格式不符 {ID_PATTERN.pattern}: {cid}")
        elif cid in seen:
            errors.append(f"{tag} id 重复: {cid}")
        seen.add(cid)

        if c.get("priority") not in ("P0", "P1", "P2"):
            errors.append(f"{tag} priority 非法: {c.get('priority')}")
        else:
            stats[c["priority"]] += 1
        if c.get("enforce_layer") not in ("A", "B", "C"):
            errors.append(f"{tag} enforce_layer 非法: {c.get('enforce_layer')}")
        else:
            stats[c["enforce_layer"]] += 1

        conf = c.get("confidence")
        if not isinstance(conf, (int, float)) or not (0 <= conf <= 1):
            errors.append(f"{tag} confidence 必须是 0~1 数值")
        elif conf < 0.85:
            errors.append(f"{tag} [{cid}] 置信度 {conf} < 0.85，强制阻断转人工复核")
            stats["blocked"] += 1

        source = str(c.get("source", "")).strip()
        if len(source) < 8 or not any(ch.isdigit() for ch in source):
            errors.append(f"{tag} [{cid}] 来源缺失版本/页码/日期，强制阻断")
            stats["blocked"] += 1

        rule_text = str(c.get("quantified_rule", ""))
        if not re.search(r"\d", rule_text):
            errors.append(f"{tag} [{cid}] 量化规则缺少数值")
        low = rule_text.lower()
        for w in VAGUE_WORDS:
            if w in rule_text or w.lower() in low:
                errors.append(f"{tag} [{cid}] 量化规则含模糊词「{w}」")
                break
        if not str(c.get("verify_command", "")).strip():
            errors.append(f"{tag} [{cid}] 缺少验证命令")
        if not isinstance(c.get("human_confirmed"), bool):
            errors.append(f"{tag} [{cid}] human_confirmed 必须是布尔值")

        kind = c.get("kind", "routing")
        if kind not in ("routing", "layout"):
            errors.append(f"{tag} [{cid}] kind 非法: {kind}（仅允许 routing|layout）")
        if kind == "layout" or "layout" in c:
            if kind != "layout":
                errors.append(f"{tag} [{cid}] 含 layout 字段时 kind 必须显式为 layout")
            if c.get("enforce_layer") not in ("B", "C"):
                errors.append(f"{tag} [{cid}] layout 约束为脚本测量/人工复核类，enforce_layer 仅允许 B 或 C")
            if "eda_action" in c:
                errors.append(f"{tag} [{cid}] layout 约束禁止声明 eda_action（不得冒充 EDA 电气规则注入）")
            if "layout" in c:
                errors.extend(validate_layout(c["layout"], f"{tag} [{cid}]"))
            else:
                errors.append(f"{tag} [{cid}] kind=layout 时缺少必填 layout 对象")

        action = c.get("eda_action")
        if c.get("enforce_layer") == "A":
            if not action:
                warnings.append(f"{cid} 为 A 类但未声明 eda_action，编译器将跳过且不猜测参数")
            elif not isinstance(action, dict) or action.get("cmd") not in ALLOWED_CMD:
                errors.append(f"{tag} [{cid}] eda_action.cmd 不在允许清单: {action}")

    lo = spec.get("layoutOptions")
    if lo is not None:
        if not isinstance(lo, dict):
            errors.append("layoutOptions 必须是对象")
        else:
            if "movableRefs" in lo and not _is_str_list(lo["movableRefs"]):
                errors.append("layoutOptions.movableRefs 必须为非空字符串数组")
            if "lockedRefs" in lo and not isinstance(lo["lockedRefs"], list):
                errors.append("layoutOptions.lockedRefs 必须为数组")
            for nk, allow_zero in (("minGapMil", True), ("boardMarginMil", True)):
                if nk in lo and (not _is_num(lo[nk]) or (lo[nk] < 0) or (not allow_zero and lo[nk] == 0)):
                    errors.append(f"layoutOptions.{nk} 数值非法")
            for ik in ("seed", "iterations"):
                if ik in lo and (not isinstance(lo[ik], int) or isinstance(lo[ik], bool) or (ik == "iterations" and lo[ik] < 1)):
                    errors.append(f"layoutOptions.{ik} 必须为合法整数")

            def _valid_angles(v):
                return (isinstance(v, list) and bool(v)
                        and all(_is_num(a) and 0 <= a < 360 and abs((a % 90.0)) < 1e-6 for a in v))

            if "rotationAngles" in lo and not _valid_angles(lo["rotationAngles"]):
                errors.append("layoutOptions.rotationAngles 必须为 [0,360) 内 90 的倍数组成的非空数组")
            if "rotationByRef" in lo:
                if not isinstance(lo["rotationByRef"], dict):
                    errors.append("layoutOptions.rotationByRef 必须为对象")
                else:
                    for rk, rv in lo["rotationByRef"].items():
                        if not isinstance(rk, str) or not rk or not _valid_angles(rv):
                            errors.append(f"layoutOptions.rotationByRef.{rk} 角度列表非法（须为 [0,360) 内 90 的倍数）")
            if "fixedRotationRefs" in lo and not isinstance(lo["fixedRotationRefs"], list):
                errors.append("layoutOptions.fixedRotationRefs 必须为字符串数组")
            for wk in ("wirelengthWeight", "displacementWeight", "mstWeight", "crossingPenalty", "gridSnapMil"):
                if wk in lo and (not _is_num(lo[wk]) or lo[wk] < 0):
                    errors.append(f"layoutOptions.{wk} 必须为 >=0 的有限数值")
            for tk in ("saStartTemp", "saEndTemp"):
                if tk in lo and (not _is_num(lo[tk]) or lo[tk] <= 0):
                    errors.append(f"layoutOptions.{tk} 必须为 >0 的有限数值")
            if _is_num(lo.get("saStartTemp")) and _is_num(lo.get("saEndTemp")) and lo["saEndTemp"] > lo["saStartTemp"]:
                errors.append("layoutOptions.saEndTemp 不能大于 saStartTemp")
            if "greedySwapPasses" in lo and (not isinstance(lo["greedySwapPasses"], int) or isinstance(lo["greedySwapPasses"], bool) or not (0 <= lo["greedySwapPasses"] <= 10)):
                errors.append("layoutOptions.greedySwapPasses 必须为 [0,10] 内整数")
            for pk, pmax in (("swapMoveRate", 0.5), ("focusBias", 1.0), ("neighborJumpRate", 0.5), ("pushMoveRate", 0.5)):
                if pk in lo and (not _is_num(lo[pk]) or not (0 <= lo[pk] <= pmax)):
                    errors.append(f"layoutOptions.{pk} 必须为 [0, {pmax}] 区间内的数值")
            if "pushMaxBlockers" in lo and (not isinstance(lo["pushMaxBlockers"], int) or isinstance(lo["pushMaxBlockers"], bool) or not (1 <= lo["pushMaxBlockers"] <= 30)):
                errors.append("layoutOptions.pushMaxBlockers 必须为 [1,30] 内整数")
            for bk in ("adaptiveFocus", "topologyInit", "padLevelMst", "originGridSnap"):
                if bk in lo and not isinstance(lo[bk], bool):
                    errors.append(f"layoutOptions.{bk} 必须为布尔值")
            if "netWeights" in lo:
                if not isinstance(lo["netWeights"], dict):
                    errors.append("layoutOptions.netWeights 必须为对象")
                else:
                    for nk, nv in lo["netWeights"].items():
                        if not isinstance(nk, str) or not nk or not _is_num(nv) or nv < 0:
                            errors.append(f"layoutOptions.netWeights.{nk} 必须为 >=0 的有限数值")
            if "excludeNetsFromWirelength" in lo and not isinstance(lo["excludeNetsFromWirelength"], list):
                errors.append("layoutOptions.excludeNetsFromWirelength 必须为字符串数组")

    return {"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out")
    args = ap.parse_args()
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    report = validate(spec)
    report["spec"] = str(Path(args.spec).resolve())
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    sys.exit(0 if report["ok"] else 2)


if __name__ == "__main__":
    main()
