#!/usr/bin/env python3
"""B4 子集约束驱动自动布局对照实验编排器（在线 EDA 四臂对比）。

四臂（均在独立导入的实验副本工程上执行，原工程不动）：
  00_initial            — 原 B4 初始位置 + 锁定指定锚点（pcb lock），作为公共基线起点
  01_place_constrained  — 官方 `pcb place-constrained`（默认参数）→ save/reload → 指标与四项检查
  02_auto_place         — 恢复初始后跑官方 `pcb auto-place`（默认参数）→ save/reload → 指标与四项检查
  03_self               — 恢复初始后跑自研离线优化器，再经 modify --center 分步 + lock + save/reload 写回

所有臂的去耦距离 / 回路周长 / 指定板边距离均由 layout_metrics.py 在各自新鲜 dump 上用同一规范表计算。
实验前强制检查备份归档存在且 SHA256 记录；拒绝在原 B4 工程 UUID 上执行，除非显式 --allow-original。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apply_layout as al  # noqa: E402
from layout_core import LayoutBoard, LayoutProblem, render_svg, sha256_file  # noqa: E402
from layout_metrics import measure_on_snapshot  # noqa: E402
from layout_opt import build_placement, optimize  # noqa: E402

ORIGINAL_B4_UUID = "8a84f8b5b4aa7329e08ae37a6f566274471f28d48288bb9d41296ffa69ad4f88"


def dump_and_measure(project, doc, out_dir: Path, spec, spec_path, movable_refs, locked_refs, stem="board") -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    dump_path = out_dir / f"{stem}.json"
    al.save_dump(project, doc, dump_path)
    ev = al.run_evidence(project, doc, out_dir)
    res, board, problem = measure_on_snapshot(dump_path, spec, movable_refs=movable_refs, extra_locked_refs=locked_refs)
    (out_dir / "metrics.json").write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    render_svg(board, board.initial_centers, out_dir / "layout.svg", problem, title=f"{out_dir.name} (from live pcb dump)")
    return {"board": str(dump_path), "metrics": res["summary"], "details": res, "evidence": ev}


def positions_of(board_json: dict) -> dict:
    return {c["designator"]: [(c["bbox"]["minX"] + c["bbox"]["maxX"]) / 2, (c["bbox"]["minY"] + c["bbox"]["maxY"]) / 2] for c in board_json["components"]}


def write_svg_from_dump(dump_path: Path, out_svg: Path, spec: dict, movable_refs, locked_refs, title: str):
    import json as _json
    data = _json.loads(dump_path.read_text(encoding="utf-8"))
    board = LayoutBoard(data)
    pb = LayoutProblem(board, spec, movable_refs=movable_refs, extra_locked_refs=locked_refs)
    render_svg(board, board.initial_centers, out_svg, pb, title=title)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True, help="实验副本工程 UUID")
    ap.add_argument("--doc", default="PCB1")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--backup-file", action="append", required=True, help="实验前备份 .epro2 路径（可重复，必须真实存在且非空）")
    ap.add_argument("--out-root", default="evidence/layout/arms")
    ap.add_argument("--clean-snapshot", required=True, help="实验前干净初始板快照（含正确 rotation），每次恢复都以它为准")
    ap.add_argument("--allow-original", action="store_true")
    args = ap.parse_args()

    if args.project == ORIGINAL_B4_UUID and not args.allow_original:
        print("拒绝在原 B4 工程上执行布局基线与写回实验；请先导入副本工程再运行。")
        sys.exit(2)

    backups = []
    for b in args.backup_file:
        p = Path(b)
        if not p.is_file() or p.stat().st_size < 1024:
            print(f"实验前备份校验失败：{p} 不存在或过小")
            sys.exit(2)
        backups.append({"path": str(p.resolve()), "size": p.stat().st_size, "sha256": sha256_file(p)})
    (Path(args.out_root)).mkdir(parents=True, exist_ok=True)

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    lo = spec.get("layoutOptions", {})
    movable_refs = lo.get("movableRefs")
    spec_locked_refs = lo.get("lockedRefs", [])
    common = ["--project", args.project, "--doc", args.doc]

    # 打开 PCB1 并确保初始器件列表可读
    al.run_cli(["doc", "open", args.doc, "--project", args.project])
    live0 = al.get_live_list(args.project, args.doc)
    ids_to_lock = [it["primitiveId"] for it in live0["items"] if it["designator"] in spec_locked_refs]
    if len(ids_to_lock) != len(spec_locked_refs):
        missing = set(spec_locked_refs) - {it["designator"] for it in live0["items"]}
        print(f"锁定器件在板上缺失: {missing}")
        sys.exit(2)

    # 1) 在初始位置上加锁并 save/reload，作为四臂共同的基线锁态
    r_lock0 = al.run_cli(["pcb", "lock", "--ids", ",".join(ids_to_lock)] + common)
    r_s0 = al.run_cli(["pcb", "save"] + common)
    r_r0 = al.run_cli(["doc", "reload", args.doc, "--project", args.project])
    live_after_lock = al.get_live_list(args.project, args.doc)
    original_locked_ids = [it["primitiveId"] for it in live_after_lock["items"] if it["locked"]]
    locked_ok0 = all(next(x for x in live_after_lock["items"] if x["designator"] == r)["locked"] for r in spec_locked_refs)

    root = Path(args.out_root)
    clean_path = Path(args.clean_snapshot).resolve()

    def do_restore(tag: str) -> dict:
        import subprocess as sp
        out_d = root / f"restore-{tag}"
        r = sp.run([sys.executable, "scripts/apply_layout.py", "--mode", "restore",
                    "--positions-from", str(clean_path),
                    "--original-locked-ids", ",".join(original_locked_ids),
                    "--project", args.project, "--doc", args.doc,
                    "--out-dir", str(out_d)], capture_output=True, text=True, encoding="utf-8")
        (out_d / "stdout.txt").write_text(r.stdout, encoding="utf-8")
        (out_d / "stderr.txt").write_text(r.stderr, encoding="utf-8")
        rep_path = out_d / "restore-report.json"
        rep = json.loads(rep_path.read_text(encoding="utf-8")) if rep_path.is_file() else {}
        info = {"exit": r.returncode, "ok": bool(rep.get("ok")), "maxCenterErrorMil": rep.get("maxCenterErrorMil"),
                "maxRotationErrorDeg": rep.get("maxRotationErrorDeg"), "stderrTail": r.stderr[-600:]}
        print(f"[restore {tag}] {info}")
        if r.returncode != 0 or not info["ok"]:
            print(f"恢复 {tag} 失败，立即中止实验以防污染后续对比臂：{info}")
            sys.exit(1)
        return info

    restores_log = {}
    restores_log["pre_initial"] = do_restore("pre_initial")
    arms = {}
    print("[arm 00] initial + locked anchors")
    arms["00_initial"] = dump_and_measure(args.project, args.doc, root / "00_initial", spec, args.spec, movable_refs, spec_locked_refs)
    arms["00_initial"]["lockedOk"] = locked_ok0
    arms["00_initial"]["cleanRestore"] = restores_log["pre_initial"]
    arms["00_initial"]["setupCommands"] = {
        "lockExit": r_lock0["exit_code"], "saveExit": r_s0["exit_code"], "reloadExit": r_r0["exit_code"],
        "originalLockedIds": original_locked_ids,
    }
    base_pos = positions_of(json.loads((root / "00_initial" / "board.json").read_text(encoding="utf-8")))

    def arm_stats(name, arm_dir: Path, extra_cmds: list) -> dict:
        d = json.loads((arm_dir / "board.json").read_text(encoding="utf-8"))
        pos = positions_of(d)
        moved_movable = sum(1 for r in movable_refs if ((pos[r][0] - base_pos[r][0]) ** 2 + (pos[r][1] - base_pos[r][1]) ** 2) ** 0.5 > 1.0)
        moved_fixed = sum(1 for r in base_pos if r not in movable_refs and ((pos[r][0] - base_pos[r][0]) ** 2 + (pos[r][1] - base_pos[r][1]) ** 2) ** 0.5 > 1.0)
        rot0 = {c["designator"]: c.get("rotation", 0) for c in json.loads((root / "00_initial" / "board.json").read_text(encoding="utf-8"))["components"]}
        rot_now = {c["designator"]: c.get("rotation", 0) for c in d["components"]}
        rot_changed = [r for r in rot0 if abs((rot_now[r] or 0) - (rot0[r] or 0)) > 0.01]
        non_subset_rot_changed = [r for r in rot_changed if r not in movable_refs]
        locked_disp = {}
        for r in spec_locked_refs:
            locked_disp[r] = round(((pos[r][0] - base_pos[r][0]) ** 2 + (pos[r][1] - base_pos[r][1]) ** 2) ** 0.5, 3)
        live = al.get_live_list(args.project, args.doc)
        (arm_dir / "live-list-after.json").write_text(json.dumps(live["items"], ensure_ascii=False, indent=2), encoding="utf-8")
        summary = dict(arms[name])
        summary.update({
            "subsetMovableMovedCount": moved_movable, "nonSubsetFixedMovedCount": moved_fixed,
            "rotatedCount": len(rot_changed), "nonSubsetRotatedCount": len(non_subset_rot_changed),
            "lockedDisplacementsMil": locked_disp,
            "maxLockedDisplacementMil": max(locked_disp.values()),
            "lockedMovedCount": sum(1 for v in locked_disp.values() if v > 1.0),
            "baselineCommands": extra_cmds,
        })
        (arm_dir / "arm-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return summary

    # 2) 官方 place-constrained
    print("[arm 01] official place-constrained")
    d1 = al.run_cli(["pcb", "place-constrained", "--dry-run"] + common)
    (root / "01_place_constrained_dry_run.json").parent.mkdir(parents=True, exist_ok=True)
    (root / "01_place_constrained_dry_run.json").write_text(d1["stdout"], encoding="utf-8")
    r1 = al.run_cli(["pcb", "place-constrained"] + common, timeout=240)
    al.run_cli(["pcb", "save"] + common)
    al.run_cli(["doc", "reload", args.doc, "--project", args.project])
    arms["01_place_constrained"] = dump_and_measure(args.project, args.doc, root / "01_place_constrained", spec, args.spec, movable_refs, spec_locked_refs)
    arms["01_place_constrained"] = arm_stats("01_place_constrained", root / "01_place_constrained", [
        {"cmd": "place-constrained --dry-run", "exit": d1["exit_code"]},
        {"cmd": "place-constrained", "exit": r1["exit_code"], "stdoutTail": r1["stdout"][-1500:], "stderrTail": r1["stderr"][-300:]},
    ])

    # 恢复到干净初始快照（含 rotation 与锁态），失败即中止
    restores_log["after01"] = do_restore("after01")

    # 3) 官方 auto-place
    print("[arm 02] official auto-place")
    d2 = al.run_cli(["pcb", "auto-place", "--dry-run"] + common)
    (root / "02_auto_place_dry_run.json").write_text(d2["stdout"], encoding="utf-8")
    r2 = al.run_cli(["pcb", "auto-place"] + common, timeout=240)
    al.run_cli(["pcb", "save"] + common)
    al.run_cli(["doc", "reload", args.doc, "--project", args.project])
    arms["02_auto_place"] = dump_and_measure(args.project, args.doc, root / "02_auto_place", spec, args.spec, movable_refs, spec_locked_refs)
    arms["02_auto_place"] = arm_stats("02_auto_place", root / "02_auto_place", [
        {"cmd": "auto-place --dry-run", "exit": d2["exit_code"]},
        {"cmd": "auto-place", "exit": r2["exit_code"], "stdoutTail": r2["stdout"][-1500:], "stderrTail": r2["stderr"][-300:]},
    ])

    restores_log["after02"] = do_restore("after02")

    # 4) 自研离线优化 + modify --center + lock + save/reload 写回
    print("[arm 03] self layout offline optimize + apply_layout.py")
    board_init_path = root / "00_initial" / "board.json"
    lb = LayoutBoard(json.loads(board_init_path.read_text(encoding="utf-8")), source=str(board_init_path.resolve()))
    pb = LayoutProblem(lb, spec, movable_refs=movable_refs, extra_locked_refs=spec_locked_refs)
    best_pos, st = optimize(pb)
    import layout_opt
    layout_opt.stats_global = st
    self_dir = root / "03_self"
    self_dir.mkdir(parents=True, exist_ok=True)
    built = build_placement(pb, best_pos, str(Path(args.spec).resolve()), self_dir / "offline", stem="placement")
    # 离线报告里的 optimizer 统计来自全局变量（单进程内同步设置）
    offline_rep_path = Path(built["paths"]["report"])
    offline_rep = json.loads(offline_rep_path.read_text(encoding="utf-8"))
    offline_rep["optimizer"] = st
    offline_rep_path.write_text(json.dumps(offline_rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    import subprocess as sp
    py = sys.executable
    pa = sp.run([py, "scripts/apply_layout.py", "--mode", "apply",
                 "--placement", str(self_dir / "offline" / "placement.json"),
                 "--project", args.project, "--doc", args.doc,
                 "--out-dir", str(self_dir / "apply")], capture_output=True, text=True, encoding="utf-8")
    (self_dir / "apply-stdout.json").write_text(pa.stdout, encoding="utf-8")
    (self_dir / "apply-stderr.txt").write_text(pa.stderr, encoding="utf-8")
    apply_rep = json.loads((self_dir / "apply" / "apply-report.json").read_text(encoding="utf-8"))

    # 自研臂的指标与 SVG 一律用写回后真机新鲜 dump 的 after-board.json 计算（不是离线理想坐标）
    after_dump = self_dir / "apply" / "after-board.json"
    import shutil
    shutil.copyfile(after_dump, self_dir / "board.json")
    res_live, _, _ = measure_on_snapshot(after_dump, spec, movable_refs=movable_refs, extra_locked_refs=spec_locked_refs)
    (self_dir / "metrics.json").write_text(json.dumps(res_live, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_svg_from_dump(after_dump, self_dir / "layout.svg", spec, movable_refs, spec_locked_refs, "03_self (LIVE after modify+lock+save/reload)")
    for k, fn in (("layout-lint", "layout-lint.json"), ("layout-score", "layout-score.json"), ("pcb-check", "pcb-check.json")):
        src = self_dir / "apply" / fn
        if src.is_file():
            shutil.copyfile(src, self_dir / fn)
    shutil.copyfile(self_dir / "apply" / "pcb-drc.json", self_dir / "pcb-drc.json")
    ev_self = apply_rep["evidence"]

    arms["03_self"] = {
        "board": str(self_dir / "board.json"),
        "metrics": res_live["summary"], "details": res_live, "evidence": ev_self,
        "applyReport": {k: v for k, v in apply_rep.items() if k != "modifySteps"},
        "offlineReport": built["report"]["after"]["summary"],
        "optimizer": st,
    }
    arms["03_self"] = arm_stats("03_self", self_dir, [
        {"cmd": f"python scripts/apply_layout.py --mode apply ({len(built['placement']['placements'])} planned entries)", "exit": pa.returncode},
    ])
    # arm_stats 重写了 self_dir 的 arm-summary，但其中 evidence 已来自真机写回后的 run_evidence，一致

    comp = {
        "copyProjectUuid": args.project, "doc": args.doc,
        "spec": str(Path(args.spec).resolve()), "specSha256": sha256_file(args.spec),
        "backupsBeforeExperiment": backups,
        "lockedRefsRequested": spec_locked_refs, "movableRefs": movable_refs,
        "restoreResults": restores_log,
        "arms": {k: {kk: vv for kk, vv in v.items() if kk != "details"} for k, v in arms.items()},
    }
    (root.parent / "comparison.json").write_text(json.dumps(comp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("EXPERIMENT DONE. wrote", str(root.parent / "comparison.json"))
    for k, v in comp["arms"].items():
        m = v["metrics"]
        print(k, f"pass={m['B_layer_satisfied']}/{m['B_layer_constraints']}",
              f"dec_mean={m['decoupling_mean_distance_mil']}", f"loop_mean={m['loop_mean_perimeter_mil']}",
              f"edge={m['edge_mean_distance_mil']}", f"lockedMoved={v.get('lockedMovedCount')}",
              f"nonSubsetMoved={v.get('nonSubsetFixedMovedCount')}",
              f"lint={v['evidence']['layout-lint'].get('score')}",
              f"score={v['evidence']['layout-score'].get('overall')}",
              f"drc={v['evidence']['drc'].get('total')}")


if __name__ == "__main__":
    main()
