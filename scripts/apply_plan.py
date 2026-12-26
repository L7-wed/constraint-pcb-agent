#!/usr/bin/env python3
"""把 route solve 的候选路径经 typed CLI 写回工程，并采集持久化与连通证据。"""
import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from compile_plan import resolve_cli

CLI = resolve_cli()


def run(cmd, timeout=120):
    if cmd and cmd[0] == "easyeda":
        cmd = [CLI] + cmd[1:]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace")
        return {"cmd": " ".join(cmd), "exit_code": p.returncode,
                "stdout": p.stdout[:20000], "stderr": p.stderr[:4000]}
    except Exception as exc:
        return {"cmd": " ".join(cmd), "error": str(exc)}


def parse_json(text):
    pos = text.find("{")
    if pos < 0:
        return None
    try:
        return json.loads(text[pos:])
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description="求解候选路径写回与举证")
    ap.add_argument("--plan", required=True, help="route solve 生成的 plan.json")
    ap.add_argument("--project", required=True, help="工程 UUID 或名称")
    ap.add_argument("--doc", required=True, help="PCB 文档名或 UUID")
    ap.add_argument("--from", dest="src", default="", help="起点 位号.焊盘")
    ap.add_argument("--to", dest="dst", default="", help="终点 位号.焊盘")
    ap.add_argument("--out", default="evidence/phase0/apply-summary.json")
    ap.add_argument("--no-lock", action="store_true",
                    help="不锁定该网铜（策略层判定为非 P0 时使用，便于后续 rip-up 重排）")
    args = ap.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    if plan.get("status") != "pass":
        raise SystemExit("plan.json status != pass，拒绝写回")
    cand = plan["candidate"]
    net = cand["net"]
    layer = cand["layer"]
    width = cand["widthMil"]
    points = cand["points"]
    common = ["--project", args.project, "--doc", args.doc]

    steps = []
    for i in range(len(points) - 1):
        x1, y1 = points[i]
        x2, y2 = points[i + 1]
        cmd = ["easyeda", "pcb", "track", "--x1", str(x1), "--y1", str(y1),
               "--x2", str(x2), "--y2", str(y2), "--net", net,
               "--layer", str(layer), "--width", str(width)] + common
        steps.append({"segment": i, "result": run(cmd)})

    if not args.no_lock:
        steps.append({"step": "track-lock", "result": run(
            ["easyeda", "pcb", "track-lock", "--net", net] + common)})
    steps.append({"step": "save", "result": run(
        ["easyeda", "pcb", "save"] + common)})
    steps.append({"step": "reload", "result": run(
        ["easyeda", "doc", "reload", "--project", args.project])})
    steps.append({"step": "track-list", "result": run(
        ["easyeda", "pcb", "track-list", "--project", args.project, "--doc", args.doc])})
    steps.append({"step": "drc", "result": run(
        ["easyeda", "pcb", "drc", "--json", "--timeout", "30"] + common)})
    if args.src and args.dst:
        steps.append({"step": "net-path", "result": run(
            ["easyeda", "pcb", "net-path", "--from", args.src, "--to", args.dst,
             "--net", net, "--layer", str(layer)] + common)})

    for s in steps:
        stdout = s["result"].get("stdout", "")
        j = parse_json(stdout)
        if j is not None:
            s["ok"] = j.get("ok", j.get("passed"))
            s["result_summary"] = j.get("result")
        elif s.get("step") == "reload":
            s["ok"] = s["result"].get("exit_code") == 0
        elif s.get("step") == "net-path":
            s["ok"] = "PASS" in stdout and s["result"].get("exit_code") == 0

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "plan": args.plan, "net": net, "layer": layer,
        "widthMil": width, "segments": len(points) - 1,
        "locked": not args.no_lock,
        "steps": steps,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"out": str(out),
                      "steps": [(s.get("segment", s.get("step")), s.get("ok"), s["result"].get("exit_code")) for s in steps]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
