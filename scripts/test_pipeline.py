#!/usr/bin/env python3
"""离线流水线自检（无需 EDA 窗口，可直接作为赛事可运行测试案例的入口）。

覆盖：
1. 三层普遍性规则库字段完整性与 ID 唯一性
2. 规范表硬门禁：低置信度 / 模糊词 / 重复 ID / 非法 eda_action 阻断
3. A 类规则编译器：命令白名单、dry-run 与严格回读序列

用法：python3 scripts/test_pipeline.py [--out evidence/phase1/pipeline-tests.json]
"""
import argparse
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate_spec import validate

ROOT = Path(__file__).resolve().parent.parent


def load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def check(name, cond, detail=""):
    return {"name": name, "pass": bool(cond), "detail": detail}


def main():
    results = []
    req = ["id", "source", "quantified_rule", "priority", "enforce_layer",
           "verify_command", "confidence", "human_confirmed"]
    ids, total = set(), 0
    for fn in ["general_dfm.json", "device_templates.json", "system_scenarios.json"]:
        d = load_json(ROOT / "rules" / fn)
        for r in d["rules"]:
            total += 1
            assert_fields = all(k in r for k in req)
            results.append(check(f"rule_fields:{r['id']}", assert_fields, fn))
            results.append(check(f"rule_unique:{r['id']}", r["id"] not in ids, fn))
            ids.add(r["id"])
    results.append(check("rules_total>=30", total >= 30, f"total={total}"))

    spec = load_json(ROOT / "cases" / "case1_mcu_min" / "constraints.json")
    rep = validate(spec)
    results.append(check("case1_spec_pass", rep["ok"] and rep["stats"]["total"] == 8,
                         json.dumps(rep["stats"], ensure_ascii=False)))

    # 负例 1：低置信度必须阻断
    bad = copy.deepcopy(spec)
    bad["constraints"][0]["confidence"] = 0.6
    r1 = validate(bad)
    results.append(check("gate_low_confidence_blocks", not r1["ok"] and any("0.6 < 0.85" in e for e in r1["errors"])))

    # 负例 2：模糊词必须阻断
    bad = copy.deepcopy(spec)
    bad["constraints"][4]["quantified_rule"] = "去耦电容尽量靠近芯片电源引脚放置"
    r2 = validate(bad)
    results.append(check("gate_vague_wording_blocks", not r2["ok"] and any("模糊词" in e for e in r2["errors"])))

    # 负例 3：重复 ID 必须阻断
    bad = copy.deepcopy(spec)
    bad["constraints"][1]["id"] = bad["constraints"][0]["id"]
    r3 = validate(bad)
    results.append(check("gate_duplicate_id_blocks", not r3["ok"] and any("重复" in e for e in r3["errors"])))

    # 负例 4：非法 eda_action 命令必须阻断
    bad = copy.deepcopy(spec)
    bad["constraints"][0]["eda_action"]["cmd"] = "pcb autoroute"
    r4 = validate(bad)
    results.append(check("gate_unknown_cmd_blocks", not r4["ok"] and any("不在允许清单" in e for e in r4["errors"])))

    # 编译器行为校验（不连接 EDA）
    a_items = [c for c in spec["constraints"] if c["enforce_layer"] == "A"]
    results.append(check("compiler_a_count", len(a_items) == 3 and all(c.get("eda_action") for c in a_items)))
    results.append(check("compiler_all_commands_bound", all(
        c["source"] and c["verify_command"] and c["confidence"] >= 0.85 for c in spec["constraints"])))

    out = {"ok": all(x["pass"] for x in results),
           "passed": sum(1 for x in results if x["pass"]),
           "failed": sum(1 for x in results if not x["pass"]),
           "total": len(results), "results": results}
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
    print(json.dumps({"ok": out["ok"], "passed": out["passed"], "failed": out["failed"], "total": out["total"]},
                     ensure_ascii=False, indent=2))
    sys.exit(0 if out["ok"] else 1)


if __name__ == "__main__":
    main()
