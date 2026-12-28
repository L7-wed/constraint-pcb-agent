#!/usr/bin/env python3
"""执行 compile_plan.py 产出的 A 类规则注入计划，并做严格逐字段回读举证。

设计原则（对应赛事「不得用预设结果代替实际运行」）：
- 所有数值来自真实 CLI 输出，不内置任何期望结果；
- 写前后各采集一份 config get，逐字段 diff，未请求字段必须逐字段不变；
- 容差固定 1e-9，禁止为消除 verified:false 而放宽容差（bug #258）；
- 固定 save -> doc reload -> fresh readback，证据只采信 reload 之后的回读。

用法：
  python3 scripts/apply_rules.py --plan cases/case1_mcu_min/compile-plan.json \
      --project <uuid> --doc PCB1 --out evidence/phase1/case1-apply.json
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from compile_plan import resolve_cli

CLI = resolve_cli()
TOL = 1e-9


def run(argv: list) -> dict:
    p = subprocess.run([CLI] + argv, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    out, err = p.stdout.strip(), p.stderr.strip()
    return {"argv": argv, "returncode": p.returncode, "stdout": out,
            "stderr": err, "json": parse_json(out)}


def parse_json(s: str):
    """easyeda 偶尔在 JSON 前输出日志行，从第一个 '{' 开始解析。"""
    i = s.find("{")
    if i < 0:
        return None
    try:
        return json.loads(s[i:])
    except json.JSONDecodeError:
        return None


LABEL_ONLY_PATHS = {"configurationName"}


def is_label_only_diff(d: dict) -> bool:
    """原生 EDA 在写入自定义规则后会脱离出厂预设，自动把 configurationName 改名为「自定义配置N」。
    仅豁免纯字符串配置标签变化，任何数值/布尔字段绝不豁免（容差仍固定 1e-9）。"""
    return (norm_path(str(d.get("path", ""))) in LABEL_ONLY_PATHS
            and isinstance(d.get("before"), str) and isinstance(d.get("after"), str))


def norm_path(p: str) -> str:
    """统一 CLI 声明路径与 diff 路径：去 ruleConfiguration 前缀，[i] -> .i。"""
    if not isinstance(p, str):
        return str(p)
    s = p
    if s.startswith("ruleConfiguration."):
        s = s[len("ruleConfiguration."):]
    import re
    return re.sub(r"\[(\d+)\]", r".\1", s)


def walk_diff(x, y, path="", acc=None):
    if acc is None:
        acc = []
    if type(x) is not type(y):
        acc.append({"path": path, "before": x, "after": y, "kind": "type"})
        return acc
    if isinstance(x, dict):
        for k in sorted(set(x) | set(y)):
            walk_diff(x.get(k), y.get(k), f"{path}.{k}" if path else str(k), acc)
    elif isinstance(x, list):
        if len(x) != len(y):
            acc.append({"path": path + ".len", "before": len(x), "after": len(y), "kind": "len"})
        for i in range(min(len(x), len(y))):
            walk_diff(x[i], y[i], f"{path}[{i}]", acc)
    elif isinstance(x, (int, float)) and isinstance(y, (int, float)):
        if abs(x - y) > TOL:
            acc.append({"path": path, "before": x, "after": y, "kind": "value"})
    elif x != y:
        acc.append({"path": path, "before": x, "after": y, "kind": "value"})
    return acc


def result_of(rec: dict):
    j = rec.get("json") or {}
    return j.get("result", {}) if isinstance(j, dict) else {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--doc", default="PCB1")
    ap.add_argument("--out", required=True)
    ap.add_argument("--execute", action="store_true",
                    help="真正执行写入；缺省只做计划校验（不写工程）")
    args = ap.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    if not plan.get("ok"):
        print(json.dumps({"ok": False, "reason": "编译计划未通过"}, ensure_ascii=False))
        sys.exit(2)

    write_cmds = [c[1:] if c[0] == "easyeda" else c for c in plan["write_commands"]]
    evidence = {
        "plan": str(Path(args.plan).resolve()),
        "project": args.project,
        "doc": args.doc,
        "cli": CLI,
        "tolerance": TOL,
        "compiled": plan["compiled"],
        "steps": [],
    }

    if not args.execute:
        evidence["ok"] = False
        evidence["reason"] = "未指定 --execute，仅校验计划（未写入工程）"
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": False, "reason": evidence["reason"]}, ensure_ascii=False))
        return

    # 1) 写前基线
    before = run(["pcb", "config", "get", "--project", args.project, "--doc", args.doc])
    evidence["steps"].append({"name": "config-get-before", **before})
    b = result_of(before)
    if not before["json"] or not before["json"].get("ok") or "ruleConfiguration" not in b:
        evidence.update({"ok": False, "reason": "写前基线采集失败"})
        Path(args.out).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": False, "reason": evidence["reason"]}, ensure_ascii=False))
        sys.exit(3)
    evidence["configuration_name_before"] = b.get("configurationName")

    # 2) 逐条写入
    writes = []
    for i, c in enumerate(write_cmds):
        rec = run(c)
        j = rec.get("json") or {}
        r = result_of(rec)
        writes.append({
            "index": i, "cmd": c, "returncode": rec["returncode"],
            "ok": j.get("ok") if isinstance(j, dict) else None,
            "verified": r.get("verified"),
            "changes": r.get("changes", []),
            "stdout_head": rec["stdout"][:1200],
            "stderr_head": rec["stderr"][:600],
        })
        evidence["steps"].append({"name": f"write-{i}", **rec})
    evidence["writes"] = writes

    # 3) 固定持久化与回读序列
    for name, argv in [
        ("save", ["pcb", "save", "--project", args.project, "--doc", args.doc]),
        ("doc-reload", ["doc", "reload", "--project", args.project]),
        ("config-get-after", ["pcb", "config", "get", "--project", args.project, "--doc", args.doc]),
    ]:
        rec = run(argv)
        evidence["steps"].append({"name": name, **rec})

    after = evidence["steps"][-1]
    a = result_of(after)
    evidence["configuration_name_after"] = a.get("configurationName")

    # 4) 严格逐字段 diff
    diffs = walk_diff(b, a)
    evidence["diffs"] = diffs

    declared = []
    for w in writes:
        for ch in w["changes"] or []:
            declared.append({"path": norm_path(ch.get("path")), "after": ch.get("after"),
                             "source_cmd": w["cmd"]})
    evidence["declared_changes"] = declared
    diff_map = {norm_path(d["path"]): d for d in diffs}
    declared_paths = {d["path"] for d in declared}
    label_only = [d for d in diffs if is_label_only_diff(d)]
    undeclared = [d for d in diffs if norm_path(d["path"]) not in declared_paths and not is_label_only_diff(d)]
    evidence["label_only_diffs_recorded"] = label_only
    evidence["undeclared_diffs"] = undeclared

    # 更强举证：每个声明改动都必须真的出现在回读 diff 里，且落在容差内的目标值
    mismatched = []
    for d in declared:
        got = diff_map.get(d["path"])
        if got is None:
            mismatched.append({"path": d["path"], "reason": "声明了变更但回读未出现"})
            continue
        exp, act = d["after"], got["after"]
        if isinstance(exp, (int, float)) and isinstance(act, (int, float)):
            if abs(exp - act) > TOL:
                mismatched.append({"path": d["path"], "expected": exp, "actual": act})
        elif exp != act:
            mismatched.append({"path": d["path"], "expected": exp, "actual": act})
    evidence["declared_value_mismatches"] = mismatched

    all_ok = all(w["returncode"] == 0 and w["ok"] is True for w in writes)
    verified_ok = all(w["verified"] is not False for w in writes)
    evidence["ok"] = bool(all_ok and verified_ok and not undeclared and not mismatched
                          and after["json"] and after["json"].get("ok"))
    evidence["checks"] = {
        "all_write_ok": all_ok,
        "no_verified_false": verified_ok,
        "fresh_readback_ok": bool(after["json"] and after["json"].get("ok")),
        "no_undeclared_field_change": not undeclared,
        "declared_values_match_readback": not mismatched,
        "total_diffs": len(diffs),
        "declared_changes": len(declared),
    }

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": evidence["ok"], "checks": evidence["checks"],
                      "diffs": diffs[:8], "out": args.out}, ensure_ascii=False, indent=2))
    sys.exit(0 if evidence["ok"] else 4)


if __name__ == "__main__":
    main()
