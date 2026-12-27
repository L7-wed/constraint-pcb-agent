#!/usr/bin/env python3
"""多网冲突 rip-up 轮次的独立复验：三网共存净距、45°、官方 route check 交叉验证与 SVG 预览。"""
import argparse
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

from compile_plan import resolve_cli
from solver import Board, sha256_file, verify_plan, render_svg, segment_clear, via_clear

CLI = resolve_cli()
OFFICIAL_REQ_KEYS = ("schemaVersion", "units", "net", "layer", "widthMil",
                     "from", "to", "stepMil", "maxDetourMil", "maxStates")


def official_plan(pts, net, layer, width, board_sha, req_sha):
    return {
        "schemaVersion": 1, "status": "pass",
        "boardSha256": board_sha, "requestSha256": req_sha,
        "candidate": {"net": net, "layer": layer, "widthMil": width, "points": pts},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", required=True)
    ap.add_argument("--batch", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    board_path = Path(args.board)
    board_sha = sha256_file(board_path)
    board = Board(json.loads(board_path.read_text(encoding="utf-8")), board_sha)
    batch = json.loads(Path(args.batch).read_text(encoding="utf-8"))
    assert batch["all_pass"], "batch 未收敛，拒绝复验"

    # 把三网最终路径全部加入 board，做真实共存净距复验
    for rid, info in batch["results"].items():
        g = info["geometry"]
        segs = [(int(s[0]), (float(s[1][0]), float(s[1][1])),
                 (float(s[2][0]), float(s[2][1])), float(s[3])) for s in g["segments"]]
        vias = [(float(v[0]), float(v[1])) for v in g["vias"]]
        board.add_route(info["net"], segs, vias, "solver:" + rid, locked=info["locked"])

    rows = []
    for rid, info in batch["results"].items():
        g = info["geometry"]
        req = g["request"]
        net = info["net"]
        width = float(req.get("widthMil", board.rules["trackWidthMil"]))
        routes = []
        for lyr, a, b, w in g["segments"]:
            routes.append({"layer": lyr, "widthMil": w,
                           "points": [[a[0], a[1]], [b[0], b[1]]]})
        vias = [{"x": v[0], "y": v[1]} for v in g["vias"]]
        # 独立复验：基于共存板快照重新验所有段与过孔
        plan = {"status": "pass", "routes": routes, "vias": vias,
                "boardSha256": board_sha, "requestSha256": ""}
        chk = verify_plan(board, req, plan, board_sha, "")
        angle_bad = []
        for lyr, a, b, w in g["segments"]:
            dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
            if dx > 1e-6 and dy > 1e-6 and abs(dx - dy) > 0.02:
                angle_bad.append([a, b])
        row = {"request": rid, "net": net, "priority": info["priority"],
               "round": info["round"], "layers": info["layers"],
               "vias": len(vias), "lengthMil": info["lengthMil"],
               "self_independent_check": chk["status"], "errors": chk["errors"],
               "non_45_segments": angle_bad}
        render_svg(board, {"routes": routes, "vias": vias}, out / f"{rid}.svg")
        # 单层零过孔网：交官方 route check 独立判 pass
        if len(info["layers"]) == 1 and not vias:
            req_file = out / f"{rid}-official-req.json"
            req_file.write_text(json.dumps({k: req[k] for k in OFFICIAL_REQ_KEYS if k in req},
                                           ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            req_sha = sha256_file(req_file)
            pts = []
            for lyr, a, b, _ in g["segments"]:
                if not pts:
                    pts.append([a[0], a[1]])
                pts.append([b[0], b[1]])
            plan_file = out / f"{rid}-official-plan.json"
            plan_file.write_text(json.dumps(official_plan(
                pts, net, int(req.get("layer", 1)), width, board_sha, req_sha),
                ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            check_out = out / f"{rid}-official-check.json"
            p = subprocess.run([CLI, "pcb", "route", "check", "--board", str(board_path),
                                "--from", str(req_file), "--plan", str(plan_file),
                                "--out", str(check_out)], capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
            row["official_check"] = {"exit_code": p.returncode, "stdout": p.stdout[:2000],
                                     "stderr": p.stderr[:1000], "out": str(check_out)}
        else:
            row["official_check"] = {"skipped": True,
                                     "reason": "双层换孔路径超出官方 pcb route check 兼容范围，由共存板独立几何复验举证"}
        rows.append(row)

    report = {
        "board": str(board_path), "batch": str(args.batch),
        "boardSha256": board_sha,
        "converged": batch["converged"], "rounds": len(batch["rounds"]),
        "rip_up_events": len(batch["rip_up_events"]),
        "all_coexisting_checks_pass": all(
            r["self_independent_check"] == "pass" and not r["non_45_segments"] for r in rows),
        "rows": rows,
    }
    (out / "independent-check.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("INDEPENDENT all_pass=", report["all_coexisting_checks_pass"],
          "official_GND=", rows[0].get("official_check", {}).get("exit_code"))
    return 0 if report["all_coexisting_checks_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
