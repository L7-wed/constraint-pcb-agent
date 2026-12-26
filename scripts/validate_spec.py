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

        action = c.get("eda_action")
        if c.get("enforce_layer") == "A":
            if not action:
                warnings.append(f"{cid} 为 A 类但未声明 eda_action，编译器将跳过且不猜测参数")
            elif not isinstance(action, dict) or action.get("cmd") not in ALLOWED_CMD:
                errors.append(f"{tag} [{cid}] eda_action.cmd 不在允许清单: {action}")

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
