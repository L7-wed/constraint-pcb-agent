#!/usr/bin/env python3
"""单个测试案例的一键可复现运行入口。

串联：规范表硬门禁 → 规则编译与 dry-run 预检 → 真实板快照 → AI 策略调度
      → 求解器逐网求解与独立复验 →（可选）写回 → DRC → 逐条举证聚合。

安全边界：默认不写工程（只读 + 离线求解）；显式 --execute 才执行写回，
对应赛事 README 中的「运行命令」与「演示命令」两档。

用法：
  python3 scripts/run_case.py --case case1_mcu_min --project <uuid> --doc PCB1
  python3 scripts/run_case.py --case case1_mcu_min --project <uuid> --doc PCB1 --execute
"""
import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
from compile_plan import resolve_cli  # noqa: E402

CLI = resolve_cli()
PY = sys.executable


def py(script: str, *args: str) -> list:
    return [PY, str(SCRIPTS / script), *args]


def run(cmd: list, label: str, steps: list, out_file: Path = None) -> dict:
    p = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    if out_file:
        # 完整原始 stdout 落盘，避免摘要截断破坏 DRC JSON（其尾部还有一行提示文本）
        out_file.write_text(p.stdout, encoding="utf-8")
    rec = {"label": label, "cmd": [str(x) for x in cmd], "exit_code": p.returncode,
           "stdout": p.stdout.strip()[:2500], "stderr": p.stderr.strip()[:1200]}
    steps.append(rec)
    return rec


def loadj(p: Path):
    if not p.is_file():
        return None
    s = p.read_text(encoding="utf-8", errors="replace")
    i = s.find("{")
    if i < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(s[i:])[0]
    except json.JSONDecodeError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True,
                    help="cases/ 下的案例目录名")
    ap.add_argument("--project", required=True)
    ap.add_argument("--doc", default="PCB1")
    ap.add_argument("--execute", action="store_true",
                    help="真正把求解结果写回工程（默认只读）")
    ap.add_argument("--board", default=None,
                    help="离线复现：使用给定的真实板快照 JSON，不依赖 EDA 窗口；"
                         "省略则实时调用 pcb dump --include-copper 导出当前工程板快照")
    ap.add_argument("--evidence-root", default=None)
    ap.add_argument("--solver", choices=["official", "self"], default="official",
                    help="official=官方 pcb route solve；self=自研 scripts/solver.py（输出仍由官方 route check 独立复验）")
    ap.add_argument("--allow-vias", action="store_true",
                    help="仅 --solver self 有效：启用双层换孔（超出官方单层零过孔范围）")
    args = ap.parse_args()

    if args.execute and args.board:
        print(json.dumps({"ok": False,
                          "reason": "--execute 写回必须基于实时板快照，不能与 --board 离线快照同时指定"},
                         ensure_ascii=False))
        return 2

    case_dir = ROOT / "cases" / args.case
    if not (case_dir / "constraints.json").is_file():
        print(json.dumps({"ok": False, "reason": f"案例不存在: {args.case}"}, ensure_ascii=False))
        return 2
    ev = Path(args.evidence_root) if args.evidence_root else ROOT / "evidence" / args.case
    ev.mkdir(parents=True, exist_ok=True)
    req_dir = ev / "requests"
    spec = str(case_dir / "constraints.json")
    steps, expected_failures = [], []

    # 1) 规范表硬门禁
    r = run(py("validate_spec.py", "--spec", spec, "--out", str(case_dir / "validation.json")),
            "validate_spec", steps)
    if r["exit_code"] != 0:
        expected_failures.append("规范表未通过硬门禁")

    # 2) 编译 + 真实 dry-run 预检
    plan_path = case_dir / "compile-plan.json"
    r = run(py("compile_plan.py", "--spec", spec, "--out", str(plan_path),
               "--project", args.project, "--doc", args.doc, "--execute-dry-run"),
            "compile_plan", steps)
    plan = loadj(plan_path) if r["exit_code"] == 0 else None

    # 3) 板快照：在线实时导出，或用给定的真实快照离线复现
    board = ev / "board-snapshot.json"
    if args.board:
        src = Path(args.board)
        if not src.is_file():
            expected_failures.append(f"离线板快照不存在: {args.board}")
        else:
            board.write_bytes(src.read_bytes())
            steps.append({"label": "offline_board_snapshot", "source": str(src.resolve()),
                          "exit_code": 0, "stdout": "使用真实板快照离线复现（不依赖 EDA 窗口）"})
    else:
        r = run([CLI, "pcb", "dump", "--include-copper", "--project", args.project,
                 "--doc", args.doc, "--out", str(board)], "pcb_dump", steps)
        if r["exit_code"] != 0:
            expected_failures.append("板快照导出失败")

    # 4) AI 策略调度
    strategy_path = ev / "strategy.json"
    r = run(py("strategy.py", "--spec", spec, "--board", str(board),
               "--out", str(strategy_path), "--emit-requests", str(req_dir)),
            "strategy", steps)
    strategy = loadj(strategy_path) if r["exit_code"] == 0 else None

    # 5) 求解器逐网求解 + 独立复验
    solve_checks = []
    if strategy and board.is_file():
        for req in strategy.get("solve_requests", []):
            rid, net = req["request_id"], req["net"]
            req_file = req_dir / f"{rid}.json"
            plan_out, check_out = ev / f"solve-{net}.json", ev / f"check-{net}.json"
            if args.solver == "self":
                solve_cmd = py("solver.py", "solve", "--board", str(board),
                               "--from", str(req_file), "--out", str(plan_out))
                if args.allow_vias:
                    solve_cmd.append("--allow-vias")
            else:
                solve_cmd = [CLI, "pcb", "route", "solve", "--board", str(board),
                             "--from", str(req_file), "--out", str(plan_out)]
            s = run(solve_cmd, f"{args.solver}_solve:{net}", steps)
            # 单层零过孔时由官方 route check 独立复验；双层换孔用自研独立复验
            if args.allow_vias and args.solver == "self":
                c = run(py("solver.py", "check", "--board", str(board),
                           "--from", str(req_file), "--plan",
                           str(plan_out.with_name(plan_out.stem + ".detail.json")),
                           "--out", str(check_out)), f"self_route_check:{net}", steps)
            else:
                c = run([CLI, "pcb", "route", "check", "--board", str(board),
                         "--from", str(req_file), "--plan", str(plan_out),
                         "--out", str(check_out)], f"route_check:{net}", steps)
            solve_checks.append({"request": rid, "net": net, "solver": args.solver,
                                 "solve_exit": s["exit_code"], "check_exit": c["exit_code"],
                                 "plan": str(plan_out), "check": str(check_out)})

    # 6) 可选写回 + 前后 DRC
    drc_before, drc_after, applies = ev / "drc-before.json", ev / "drc-after.json", []
    if args.execute:
        run([CLI, "pcb", "drc", "--json", "--project", args.project, "--doc", args.doc],
            "drc_before", steps, out_file=drc_before)
        for req in (strategy or {}).get("solve_requests", []):
            net = req["net"]
            po = ev / f"solve-{net}.json"
            if not po.is_file():
                continue
            order = next((o for o in (strategy or {}).get("routing_order", [])
                          if o["net"] == net), {})
            pads = order.get("pads", [])
            extra = [] if order.get("lock_after_write") else ["--no-lock"]
            apply_cmd = py("apply_plan.py", "--plan", str(po), "--project", args.project,
                           "--doc", args.doc, "--from", pads[0] if pads else "",
                           "--to", pads[1] if len(pads) > 1 else "", *extra,
                           "--out", str(ev / f"apply-{net}.json"))
            if args.solver == "self":
                apply_cmd += ["--detail", str(po.with_name(po.stem + ".detail.json"))]
            a = run(apply_cmd, f"apply_plan:{net}", steps)
            applies.append(str(ev / f"apply-{net}.json"))
        run([CLI, "pcb", "drc", "--json", "--project", args.project, "--doc", args.doc],
            "drc_after", steps, out_file=drc_after)

    # 7) 逐条举证聚合
    verify_cmd = py("verify_evidence.py", "--spec", spec, "--plan", str(plan_path),
                    "--out", str(ev / "verification.json"))
    if args.execute and drc_before.is_file():
        verify_cmd += ["--drc-before", str(drc_before), "--drc-after", str(drc_after)]
    for f in applies:
        verify_cmd += ["--net-path", f]
    run(verify_cmd, "verify_evidence", steps)

    verification = loadj(ev / "verification.json")
    summary = verification.get("summary", {}) if verification else {}
    report = {
        "ok": not expected_failures and all(s["exit_code"] == 0 for s in steps
                                            if s["label"] in ("validate_spec", "compile_plan",
                                                              "pcb_dump", "strategy")),
        "case": args.case, "project": args.project, "doc": args.doc,
        "execute": args.execute, "cli": CLI,
        "board_source": str(Path(args.board).resolve()) if args.board else "live pcb dump --include-copper",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "steps": steps,
        "expected_failures": expected_failures,
        "compiled_constraints": len((plan or {}).get("compiled", [])),
        "solve_requests": len((strategy or {}).get("solve_requests", [])),
        "solve_checks": solve_checks,
        "no_coordinate_leak": (strategy or {}).get("no_coordinate_leak"),
        "verification_summary": summary,
    }
    out = ev / "run-report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "case": args.case, "execute": args.execute,
                      "steps": len(steps), "compiled": report["compiled_constraints"],
                      "solve_requests": report["solve_requests"],
                      "no_coordinate_leak": report["no_coordinate_leak"],
                      "drc_before": summary.get("drc_before"),
                      "drc_after": summary.get("drc_after"),
                      "report": str(out)}, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 3


if __name__ == "__main__":
    sys.exit(main())
