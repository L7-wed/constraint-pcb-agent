#!/usr/bin/env python3
"""规则库完整性与索引生成器（纯标准库，无需 EDA 窗口）。

校验内容：
1. 七域 JSON 文件按编号顺序存在、字段完整、ID 唯一且前缀与文件域一致
2. 每条规则具备来源/章节定位、量化数值、适用条件、优先级、可执行层级、验证命令、置信度
3. sources.json 资料总表结构完整
4. 可选 --write-index 自动生成 rules/INDEX.md 全量速查表

用法：python3 scripts/check_rules.py [--write-index]
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = ROOT / "rules"

DOMAINS = [
    ("01_fabrication.json", "FAB"),
    ("02_electrical_safety.json", "ELE"),
    ("03_signal_integrity.json", "SI"),
    ("04_power_thermal.json", "PWR"),
    ("05_device_templates.json", "DEV"),
    ("06_testability.json", "DFT"),
    ("07_system_method.json", "SYS"),
]
REQUIRED = ["id", "title", "topic", "source", "scope", "applicability",
            "quantified_rule", "priority", "enforce_layer", "verify_command",
            "confidence", "human_confirmed"]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write-index", action="store_true", help="生成 rules/INDEX.md")
    args = ap.parse_args()

    errors = []
    seen = set()
    all_rules = []
    sections = []

    for fn, prefix in DOMAINS:
        p = RULES / fn
        if not p.exists():
            errors.append(f"missing domain file: {fn}")
            continue
        doc = load(p)
        rules = doc.get("rules", [])
        if doc.get("rule_count") != len(rules):
            errors.append(f"{fn}: rule_count mismatch")
        if doc.get("domain") != fn[:-5]:
            errors.append(f"{fn}: domain field mismatch")
        for r in rules:
            rid = r.get("id", "")
            for k in REQUIRED:
                if k not in r:
                    errors.append(f"{rid}: missing field {k}")
            if not rid.startswith(prefix + "-"):
                errors.append(f"{rid}: id prefix != {prefix}")
            if rid in seen:
                errors.append(f"{rid}: duplicate id")
            seen.add(rid)
            if r.get("priority") not in ("P0", "P1", "P2"):
                errors.append(f"{rid}: invalid priority")
            if r.get("enforce_layer") not in ("A", "B", "C"):
                errors.append(f"{rid}: invalid enforce_layer")
            conf = r.get("confidence")
            if not isinstance(conf, (int, float)) or not (0.0 <= conf <= 1.0):
                errors.append(f"{rid}: invalid confidence")
            if not isinstance(r.get("human_confirmed"), bool):
                errors.append(f"{rid}: human_confirmed must be bool")
            if not r.get("source") or not re.search(r"\d", r.get("source", "")):
                errors.append(f"{rid}: source lacks traceable locator")
            if r.get("enforce_layer") in ("A", "B") and not re.search(r"\d", r.get("quantified_rule", "")):
                errors.append(f"{rid}: A/B rule must carry a measurable number")
            if not r.get("applicability"):
                errors.append(f"{rid}: applicability missing")
            if not r.get("verify_command"):
                errors.append(f"{rid}: verify_command missing")
            all_rules.append((fn, doc.get("title", ""), r))
        sections.append((fn, doc.get("title", ""), doc.get("description", ""), rules))

    src_path = RULES / "sources.json"
    if not src_path.exists():
        errors.append("missing sources.json")
    else:
        src = load(src_path)
        if len(src.get("sources", [])) != src.get("source_count"):
            errors.append("sources.json: source_count mismatch")
        required_src = ["id", "name", "version", "file", "used_by"]
        for s in src.get("sources", []):
            if any(k not in s for k in required_src):
                errors.append(f"sources.json: incomplete entry {s.get('id')}")

    print(f"规则总数: {len(all_rules)}")
    for fn, title, _, rules in sections:
        print(f"  {fn:30s} {title:22s} {len(rules):3d}")
    print("优先级分布:", dict(Counter(r["priority"] for _, _, r in all_rules)))
    print("执行层分布:", dict(Counter(r["enforce_layer"] for _, _, r in all_rules)))
    print("内置层分布:", dict(Counter(load(RULES / fn).get("layer") for fn, _ in DOMAINS if (RULES / fn).exists())))

    if args.write_index and not errors:
        lines = [
            "# 规则库全量速查表（INDEX）",
            "",
            f"共 **{len(all_rules)} 条**规则，按工程域分为 7 个 JSON 文件。每条均含来源章节/表号/版本、量化值、适用条件、优先级、可执行层级与验证命令。",
            "",
            "| 域文件 | 主题 | 条数 |",
            "| --- | --- | ---: |",
        ]
        for fn, title, _, rules in sections:
            lines.append(f"| [`{fn}`]({fn}) | {title} | {len(rules)} |")
        lines += ["", "## 按优先级与执行层统计", "",
                  "| 维度 | P0 | P1 | P2 | 合计 |", "| --- | ---: | ---: | ---: | ---: |"]
        for layer in ("A", "B", "C"):
            row = [sum(1 for _, _, r in all_rules if r["enforce_layer"] == layer and r["priority"] == p)
                   for p in ("P0", "P1", "P2")]
            lines.append(f"| {layer} 类（{'EDA 注入' if layer == 'A' else '脚本可测' if layer == 'B' else '人工复核'}） | " +
                         " | ".join(map(str, row)) + f" | {sum(row)} |")
        lines.append("")
        for fn, title, desc, rules in sections:
            lines += [f"## {title}（`{fn}`）", "", desc, "",
                      "| ID | 主题 | 优先级 | 层级 | 适用条件 | 要点 | 出处 |",
                      "| --- | --- | --- | --- | --- | --- | --- |"]
            for r in rules:
                short = r["quantified_rule"].replace("|", "／").replace("\n", " ")
                if len(short) > 110:
                    short = short[:107] + "…"
                src = r["source"].replace("|", "／")
                lines.append(f"| `{r['id']}` | {r['topic']} | {r['priority']} | {r['enforce_layer']} | "
                             f"{r['applicability'].replace('|', '／')} | {short} | {src} |")
            lines.append("")
        (RULES / "INDEX.md").write_text("\n".join(lines), encoding="utf-8")
        print("已写入 rules/INDEX.md")

    if errors:
        print("ERRORS:", file=sys.stderr)
        for e in errors:
            print("  -", e, file=sys.stderr)
        sys.exit(1)
    print("规则库校验通过")


if __name__ == "__main__":
    main()
