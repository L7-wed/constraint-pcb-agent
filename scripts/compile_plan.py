#!/usr/bin/env python3
"""A 类约束 → easyeda CLI 规则注入计划编译器。

严格原则：
- 只编译显式声明 eda_action 的 A 类约束，绝不从中文自然语言猜测数值；
- 命令行与参数白名单来自本机 easyeda CLI v1.16.0 实测帮助；
- 默认只生成 dry-run 计划；写操作需显式 --execute-write，且写后固定
  save → doc reload → config get 严格回读序列。

用法：
  python3 scripts/compile_plan.py --spec <spec.json> --out <plan.json> \
      --project <uuid> --doc PCB1 [--execute-dry-run] [--execute-write]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from validate_spec import ALLOWED_CMD, validate

# 各子命令允许的 flag 及其数值类型
ALLOWED_FLAGS = {
    "pcb config clearance": {"name": str, "track-to-track": float, "unit": str},
    "pcb config track": {"name": str, "copy-from": str, "min": float,
                         "default": float, "max": float, "unit": str},
    "pcb config via": {"name": str, "min-outer": float, "min-hole": float,
                       "default-outer": float, "default-hole": float,
                       "max-outer": float, "max-hole": float, "unit": str},
    "pcb config bind": {"class": str, "track-rule": str},
    "pcb net-class create": {"name": str, "net": list},
}
ORDER = {
    "pcb net-class create": 0,
    "pcb config track": 1,
    "pcb config via": 1,
    "pcb config clearance": 2,
    "pcb config bind": 3,
}
# 实测（CLI v1.16.0）：net-class create 无 --dry-run，未知 flag 直接报错。
# 该类命令在预检阶段改用只读 --help 做能力探测，不伪造 dry-run 结果。
DRY_RUN_UNSUPPORTED = {"pcb net-class create"}
# config bind 的 dry-run 要求 class 已存在；预检阶段前序命令尚未执行，
# 因此其 dry-run 失败属于已知的「依赖顺序」，如实标注而非隐藏。
DRY_RUN_DEPENDENT = {"pcb config bind"}


def build_cmd(entry: dict, project: str, doc: str, dry_run: bool) -> list:
    if dry_run and entry["cmd"] in DRY_RUN_UNSUPPORTED:
        return ["easyeda"] + entry["cmd"].split() + ["--help"]
    cmd = ["easyeda"] + entry["cmd"].split()
    flags = entry["args"]
    allowed = ALLOWED_FLAGS[entry["cmd"]]
    for k, v in flags.items():
        if k not in allowed:
            raise ValueError(f"不允许的参数 {k} for {entry['cmd']}")
        expect = allowed[k]
        if expect is float:
            float(v)
        elif expect is str and not isinstance(v, str):
            raise ValueError(f"参数 {k} 必须为字符串")
        elif expect is list:
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise ValueError(f"参数 {k} 必须为字符串数组")
        if expect is list:
            # easyeda net-class create 使用可重复 --net；此处展开为多个 --net
            for x in v:
                cmd += [f"--{k}", x]
        else:
            cmd += [f"--{k}", str(v)]
    if dry_run:
        cmd.append("--dry-run")
    cmd += ["--project", project, "--doc", doc]
    return cmd


def resolve_cli() -> str:
    """Windows 下 easyeda 实际为 easyeda.exe，subprocess 需显式定位。"""
    candidates = [
        os.path.expanduser(r"~\.local\bin\easyeda.exe"),
        shutil.which("easyeda.exe"),
        shutil.which("easyeda"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return "easyeda"


def run_cmds(cmds: list) -> list:
    cli = resolve_cli()
    results = []
    for c in cmds:
        cmd = [cli] + c[1:] if c[0] == "easyeda" else c
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        results.append({"cmd": c, "returncode": p.returncode,
                        "stdout": p.stdout.strip()[:4000], "stderr": p.stderr.strip()[:2000]})
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--doc", default="PCB1")
    ap.add_argument("--execute-dry-run", action="store_true")
    ap.add_argument("--execute-write", action="store_true")
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    report = validate(spec)
    if not report["ok"]:
        print(json.dumps({"ok": False, "reason": "规范表未通过硬门禁", "errors": report["errors"]},
                         ensure_ascii=False, indent=2))
        sys.exit(2)

    entries, skipped_a, deferred = [], [], []
    for c in spec["constraints"]:
        if c["enforce_layer"] != "A":
            deferred.append({"id": c["id"], "layer": c["enforce_layer"],
                             "priority": c["priority"], "verify_command": c["verify_command"]})
            continue
        action = c.get("eda_action")
        if not action:
            skipped_a.append({"id": c["id"], "reason": "未声明 eda_action，禁止猜测参数"})
            continue
        if action["cmd"] not in ALLOWED_CMD:
            raise ValueError(f"不支持的命令: {action['cmd']}")
        try:
            entries.append((ORDER[action["cmd"]], c["id"], action))
        except (KeyError, ValueError) as exc:
            skipped_a.append({"id": c["id"], "reason": str(exc)})

    entries.sort(key=lambda x: x[0])
    dry_cmds = [build_cmd(a, args.project, args.doc, True) for _, _, a in entries]
    write_cmds = [build_cmd(a, args.project, args.doc, False) for _, _, a in entries]
    readback_cmds = [
        ["easyeda", "pcb", "save", "--project", args.project, "--doc", args.doc],
        ["easyeda", "doc", "reload", "--project", args.project],
        ["easyeda", "pcb", "config", "get", "--project", args.project, "--doc", args.doc],
    ]

    dry_results = None
    if args.execute_dry_run:
        dry_results = run_cmds(dry_cmds)
        for rec, (_, cid, a) in zip(dry_results, entries):
            if a["cmd"] in DRY_RUN_UNSUPPORTED:
                rec["mode"] = "help-probe"
                rec["note"] = "该命令无 --dry-run，仅做只读能力探测"
            elif a["cmd"] in DRY_RUN_DEPENDENT:
                rec["mode"] = "dependent-dry-run"
                rec["note"] = "前序 net-class create 尚未执行，失败属已知依赖顺序"
            else:
                rec["mode"] = "native-dry-run"

    plan = {
        "ok": True,
        "spec": str(Path(args.spec).resolve()),
        "project": args.project, "doc": args.doc,
        "compiled": [{"id": cid, "cmd": a["cmd"], "args": a["args"],
                      "dry_run_supported": a["cmd"] not in DRY_RUN_UNSUPPORTED,
                      "dry_run_dependency": ("需先执行 pcb net-class create"
                                             if a["cmd"] in DRY_RUN_DEPENDENT else None)}
                     for _, cid, a in entries],
        "skipped_a": skipped_a,
        "deferred": deferred,
        "dry_run_notes": {
            "unsupported_commands": sorted(DRY_RUN_UNSUPPORTED),
            "probe_strategy": "不支持 --dry-run 的命令改用只读 --help 做能力探测，结果不冒充 dry-run",
            "dependent_commands": sorted(DRY_RUN_DEPENDENT),
            "dependency_strategy": "依赖前序写操作的 dry-run 失败属已知预期，如实记录，不作为编译失败",
        },
        "dry_run_commands": dry_cmds,
        "write_commands": write_cmds,
        "readback_commands": readback_cmds,
        "dry_run_results": dry_results,
        "write_results": (run_cmds(write_cmds + readback_cmds) if args.execute_write else None),
        "note": "严格回读必须逐字段比对；禁止放宽数值容差消除 verified:false（参见 bug #258）",
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "compiled": len(entries), "skipped_a": len(skipped_a),
                      "deferred": len(deferred), "out": args.out}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
