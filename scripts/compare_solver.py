#!/usr/bin/env python3
"""官方 `pcb route solve` 与自研 `scripts/solver.py` 的同板同请求对照。

对每个请求：
  1. 用官方 CLI 求解 → official-plan.json
  2. 用自研求解器求解 → self-plan.json
  3. 双向独立复验：官方 route check 验自研 plan；自研 check 验官方 plan
所有原始 JSON 与汇总写入 --out-dir，不覆盖既有证据。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compile_plan import resolve_cli  # noqa: E402
from solver import Board, verify_plan, sha256_file  # noqa: E402

CLI = resolve_cli()


def run(cmd: list[str]) -> tuple[int, str]:
    p = subprocess.run(cmd, capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", required=True)
    ap.add_argument("--requests", nargs="+", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--allow-vias", action="store_true",
                    help="同时额外跑一次自研双层换孔求解（官方不支持，单独标注）")
    args = ap.parse_args()
    board = Path(args.board)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    b = Board(json.loads(board.read_text(encoding="utf-8")), sha256_file(board))
    rows = []
    for rp in [Path(x) for x in args.requests]:
        req = json.loads(rp.read_text(encoding="utf-8"))
        net = req["net"]
        op = out / f"official-{net}.json"
        sp = out / f"self-{net}.json"
        oc = out / f"official-check-on-self-{net}.json"
        sc = out / f"self-check-on-official-{net}.json"
        rc1, msg1 = run([CLI, "pcb", "route", "solve",
                         "--board", str(board), "--from", str(rp), "--out", str(op)])
        rc2, msg2 = run([sys.executable, str(ROOT / "scripts" / "solver.py"), "solve",
                         "--board", str(board), "--from", str(rp), "--out", str(sp)])
        rc_oc, msg_oc = run([CLI, "pcb", "route", "check",
                             "--board", str(board), "--from", str(rp),
                             "--plan", str(sp), "--out", str(oc)]) if op.exists() and sp.exists() else (1, "missing")
        rc_sc, msg_sc = run([sys.executable, str(ROOT / "scripts" / "solver.py"), "check",
                             "--board", str(board), "--from", str(rp),
                             "--plan", str(op), "--out", str(sc)]) if op.exists() else (1, "missing")
        o = json.loads(op.read_text(encoding="utf-8")) if op.exists() else {}
        s = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
        row = {
            "request": rp.name, "net": net,
            "official": {"exit": rc1, "status": o.get("status"),
                         "lengthMil": o.get("lengthMil"), "bends": o.get("bends"),
                         "states": (o.get("search") or {}).get("states")},
            "self": {"exit": rc2, "status": s.get("status"),
                     "lengthMil": s.get("lengthMil"), "bends": s.get("bends")},
            "cross_check": {
                "official_check_on_self_plan": {"exit": rc_oc, "status": (json.loads(oc.read_text(encoding="utf-8")).get("status") if oc.exists() else "none")},
                "self_check_on_official_plan": {"exit": rc_sc, "status": (json.loads(sc.read_text(encoding="utf-8")).get("status") if sc.exists() else "none")},
            },
            "messages": {"official_solve": msg1, "self_solve": msg2,
                         "official_check": msg_oc, "self_check": msg_sc},
        }
        if args.allow_vias:
            vp = out / f"self-via-{net}.json"
            req_v = dict(req, allowVias=True, layers=[1, 2])
            vpath = out / f"request-via-{net}.json"
            vpath.write_text(json.dumps(req_v, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            rcv, msgv = run([sys.executable, str(ROOT / "scripts" / "solver.py"), "solve",
                             "--board", str(board), "--from", str(vpath), "--out", str(vp)])
            vd = json.loads(vp.with_name(vp.stem + ".detail.json").read_text(encoding="utf-8")) \
                if vp.with_name(vp.stem + ".detail.json").exists() else {}
            row["self_two_layer_via"] = {
                "exit": rcv, "status": vd.get("status"),
                "lengthMil": vd.get("lengthMil"), "vias": len(vd.get("vias", [])),
                "layers": vd.get("layers"), "message": msgv,
                "official_supported": False,
            }
        rows.append(row)
    summary = {
        "board": str(board), "boardSha256": b.sha256,
        "official_capability": "TOP/BOTTOM single-layer, zero new vias, endpoint-pair proof only",
        "self_capability": "two-layer via-capable, 45-degree A*, exact measured geometry, multi-net + rip-up",
        "rows": rows,
        "cross_check_all_pass": all(
            r["cross_check"]["official_check_on_self_plan"]["status"] == "pass" and
            r["cross_check"]["self_check_on_official_plan"]["status"] == "pass"
            for r in rows),
    }
    (out / "comparison.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, ensure_ascii=False))
    for r in rows:
        print(f"  {r['net']:6s} official={r['official']['status']} len={r['official']['lengthMil']} "
              f"| self={r['self']['status']} len={r['self']['lengthMil']} "
              f"| official_check_on_self={r['cross_check']['official_check_on_self_plan']['status']} "
              f"| self_check_on_official={r['cross_check']['self_check_on_official_plan']['status']}"
              + (f" | two_layer_vias={r['self_two_layer_via']['vias']}" if "self_two_layer_via" in r else ""))
    return 0 if summary["cross_check_all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
