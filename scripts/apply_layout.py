#!/usr/bin/env python3
"""布局写回与实验臂间恢复（基于 easyeda CLI 真机执行）。

写回严格顺序：
1. 实时读取 pcb list --include-bbox 获取 locked / primitiveId / bbox；
2. 锁定保护门：任何目标位移非零且当前已锁定的器件 → 拒绝执行（exit 2），绝不覆盖；
3. 分步执行 pcb modify --id <pid> --center --x <cx> --y <cy>（平移语义，不混写 rotation）；
4. pcb lock --ids <本次摆放器件> 锁定结果；
5. pcb save + doc reload；
6. 重新 dump / list 回读：核对目标位置误差、锁定器件位置零漂移、非目标固定器件位置零漂移；
7. 跑 pcb layout-lint --json / layout-score --json / pcb check --json / drc --json 并保存原始证据。

--restore 模式用于实验臂之间恢复初始基线位置与基线锁态：
仅解锁「当前锁定但基线未锁定」的增量锁（不碰原锁定器件），再按 modify --center 恢复坐标，
最后确保基线锁态全部生效并 save/reload 回读。
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compile_plan import resolve_cli  # noqa: E402
from layout_core import positions_from_board  # noqa: E402

CLI = resolve_cli()


def run_cli(args: list, timeout: int = 120) -> dict:
    p = subprocess.run([CLI] + args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {"cmd": [CLI] + args, "exit_code": p.returncode, "stdout": p.stdout, "stderr": p.stderr}


def parse_first_json(text: str):
    idx = text.find("{")
    if idx < 0:
        return None
    try:
        return json.loads(text[idx:])
    except json.JSONDecodeError:
        obj, _ = json.JSONDecoder().raw_decode(text[idx:])
        return obj


def parse_loose_json(text: str):
    idx = text.find("{")
    if idx < 0:
        return {}
    m = re.search(r"\{.*\}", text[idx:], re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    obj, _ = json.JSONDecoder().raw_decode(text[idx:])
    return obj


def get_live_list(project: str, doc: str) -> dict:
    r = run_cli(["pcb", "list", "--include-bbox", "--project", project, "--doc", doc])
    d = parse_first_json(r["stdout"]) or {}
    body = d.get("result", d) if isinstance(d, dict) else {}
    items = body.get("components") if isinstance(body, dict) else None
    if not r["exit_code"] == 0 or items is None:
        raise RuntimeError(f"pcb list 读取失败: exit={r['exit_code']} {r['stdout'][:300]} {r['stderr'][:300]}")
    by_ref, by_id = {}, {}
    for it in items:
        bx = it["bbox"]
        it["_center"] = [round((bx["minX"] + bx["maxX"]) / 2, 4), round((bx["minY"] + bx["maxY"]) / 2, 4)]
        by_ref[it["designator"]] = it
        by_id[it["primitiveId"]] = it
    return {"items": items, "by_ref": by_ref, "by_id": by_id, "raw": r}


def save_dump(project: str, doc: str, out: Path) -> dict:
    r = run_cli(["pcb", "dump", "--include-copper", "--project", project, "--doc", doc, "--out", str(out)], timeout=180)
    if r["exit_code"] != 0 or not out.is_file():
        raise RuntimeError(f"pcb dump 失败: {r['stdout'][:300]} {r['stderr'][:300]}")
    return json.loads(out.read_text(encoding="utf-8"))


def run_evidence(project: str, doc: str, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    ev = {}
    for name, args in (
        ("layout-lint", ["pcb", "layout-lint", "--json"]),
        ("layout-score", ["pcb", "layout-score", "--json"]),
        ("pcb-check", ["pcb", "check", "--json"]),
    ):
        r = run_cli(args + ["--project", project, "--doc", doc], timeout=180)
        (out_dir / f"{name}.json").write_text(r["stdout"] or r["stderr"], encoding="utf-8")
        d = parse_first_json(r["stdout"]) or {}
        ev[name] = {"exit_code": r["exit_code"], "rawFile": f"{name}.json"}
        if name == "layout-lint":
            rep = d.get("report", (d.get("result") or {}).get("report", {}))
            ev[name].update(score=rep.get("score"), verdict=rep.get("verdict"),
                            overlaps=len(rep.get("overlaps") or []),
                            outsideOutline=len(rep.get("outsideOutline") or []),
                            tightSpacing=len(rep.get("tightSpacing") or []),
                            ratsnestLenMil=rep.get("ratsnestLenMil"), crossingCount=rep.get("crossingCount"),
                            summary=rep.get("summary"))
        elif name == "layout-score":
            rep = d.get("report", d.get("result", d))
            ev[name].update(overall=rep.get("overall"), verdict=rep.get("verdict"),
                            incomplete=rep.get("incomplete"),
                            dimensions={x["id"]: x.get("score") for x in rep.get("dimensions", []) if isinstance(x, dict)})
        else:
            body = d.get("result", d)
            ev[name].update(passed=body.get("passed"), summary=body.get("summary"), trackCount=body.get("trackCount"))

    r = run_cli(["pcb", "drc", "--json", "--project", project, "--doc", doc], timeout=180)
    (out_dir / "pcb-drc.raw.txt").write_text(r["stdout"], encoding="utf-8")
    drc = parse_loose_json(r["stdout"])
    (out_dir / "pcb-drc.json").write_text(json.dumps(drc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ev["drc"] = {"exit_code": r["exit_code"], "total": drc.get("total"), "counts": drc.get("counts"), "passed": drc.get("passed")}
    return ev


def cmd_apply(args) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pl = json.loads(Path(args.placement).read_text(encoding="utf-8"))
    live = get_live_list(args.project, args.doc)
    (out_dir / "pre-write-list.json").write_text(json.dumps(live["items"], ensure_ascii=False, indent=2), encoding="utf-8")
    save_dump(args.project, args.doc, out_dir / "pre-write-board.json")

    entries = [e for e in pl["placements"] if e.get("movable") and not e.get("locked")
               and (e.get("moved") or e.get("rotated"))]
    refusals = []
    targets = []
    for e in entries:
        ref = e["designator"]
        cur = live["by_ref"].get(ref) or live["by_id"].get(e["primitiveId"])
        if cur is None:
            refusals.append(f"{ref}: 在实时板上找不到")
            continue
        dist = ((cur["_center"][0] - e["x"]) ** 2 + (cur["_center"][1] - e["y"]) ** 2) ** 0.5
        target_rot = float(e.get("rotation", cur.get("rotation") or 0))
        cur_rot = float(cur.get("rotation") or 0)
        rot_diff = min(abs(cur_rot - target_rot) % 360.0, 360.0 - (abs(cur_rot - target_rot) % 360.0))
        rot_changed = rot_diff > 0.01
        if cur["locked"]:
            refusals.append(f"{ref}: 当前在 EDA 中已锁定（locked=true），拒绝移动/旋转（位移需求 {dist:.1f} mil，角度变化 {rot_diff:.1f}°）")
            continue
        if dist > args.tolerance or rot_changed:
            targets.append((ref, cur, e))
    # 额外保护：placement 声明 locked 的器件若目标位置偏离当前，同样拒绝
    for e in pl["placements"]:
        if e.get("locked") or e["designator"] in set(pl.get("lockedRefs", [])):
            cur = live["by_ref"].get(e["designator"])
            if cur and ((cur["_center"][0] - e["x"]) ** 2 + (cur["_center"][1] - e["y"]) ** 2) ** 0.5 > args.tolerance:
                refusals.append(f"{e['designator']}: placement 标记为锁定器件但目标位置偏离当前，拒绝")
    if refusals:
        rep = {"ok": False, "stage": "locked-guard", "refusals": refusals, "writesExecuted": 0}
        (out_dir / "apply-report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 2

    common = ["--project", args.project, "--doc", args.doc]
    steps = []
    bad = 0
    moved_ids = []
    for ref, cur, e in targets:
        pid = cur["primitiveId"]
        if abs((cur.get("rotation") or 0) - e.get("rotation", cur.get("rotation"))) > 0.01:
            rot_patch = json.dumps({"rotation": e["rotation"]})
            rr = run_cli(["pcb", "modify", "--id", pid, "--patch", rot_patch] + common)
            steps.append({"step": "modify_rotation", "ref": ref, "exit_code": rr["exit_code"], "stdout": rr["stdout"][-600:]})
            bad += 0 if rr["exit_code"] == 0 else 1
        r = run_cli(["pcb", "modify", "--id", pid, "--center", "--x", str(e["x"]), "--y", str(e["y"])] + common)
        ok = r["exit_code"] == 0
        d = parse_first_json(r["stdout"]) or {}
        if isinstance(d, dict) and d.get("ok") is False:
            ok = False
        steps.append({"step": "modify_center", "ref": ref, "primitiveId": pid, "x": e["x"], "y": e["y"],
                      "exit_code": r["exit_code"], "ok": ok, "stdout_tail": r["stdout"][-500:], "stderr_tail": r["stderr"][-300:]})
        bad += 0 if ok else 1
        moved_ids.append(pid)

    lock_res = None
    if not args.no_lock and moved_ids:
        # 分批 lock，每批最多 40 个 id
        lock_batches = []
        for i in range(0, len(moved_ids), 40):
            lr = run_cli(["pcb", "lock", "--ids", ",".join(moved_ids[i:i + 40])] + common)
            ld = parse_first_json(lr["stdout"]) or {}
            body = ld.get("result", ld)
            lock_batches.append({"exit_code": lr["exit_code"], "result": body if isinstance(body, dict) else str(body)[:400], "stderr": lr["stderr"][-200:]})
        lock_res = lock_batches
        bad += sum(1 for b in lock_batches if b["exit_code"] != 0)

    s1 = run_cli(["pcb", "save"] + common)
    s2 = run_cli(["doc", "reload", args.doc, "--project", args.project])
    post_save_ok = (s1["exit_code"] == 0 and s2["exit_code"] == 0)
    bad += 0 if post_save_ok else 1

    after_live = get_live_list(args.project, args.doc)
    (out_dir / "after-list.json").write_text(json.dumps(after_live["items"], ensure_ascii=False, indent=2), encoding="utf-8")
    save_dump(args.project, args.doc, out_dir / "after-board.json")

    max_pos_err, max_rot_err = 0.0, 0.0
    pos_errs = {}
    for ref, _, e in targets:
        a = after_live["by_ref"].get(ref)
        if a:
            err = ((a["_center"][0] - e["x"]) ** 2 + (a["_center"][1] - e["y"]) ** 2) ** 0.5
            max_pos_err = max(max_pos_err, err)
            pos_errs[ref] = round(err, 4)
            target_rot = float(e.get("rotation", a.get("rotation") or 0))
            rerr = abs(float(a.get("rotation") or 0) - target_rot) % 360.0
            rerr = min(rerr, 360.0 - rerr)
            max_rot_err = max(max_rot_err, rerr)

    locked_drift = {}
    for it in live["items"]:
        if it["locked"]:
            a = after_live["by_ref"].get(it["designator"])
            if not a:
                locked_drift[it["designator"]] = "missing_after"
            else:
                d = ((a["_center"][0] - it["_center"][0]) ** 2 + (a["_center"][1] - it["_center"][1]) ** 2) ** 0.5
                if d > args.tolerance:
                    locked_drift[it["designator"]] = round(d, 4)

    fixed_drift = []
    fixed_rot_drift = []
    target_refs = {t[0] for t in targets}
    for it in live["items"]:
        if it["designator"] not in target_refs:
            a = after_live["by_ref"].get(it["designator"])
            if a:
                d = ((a["_center"][0] - it["_center"][0]) ** 2 + (a["_center"][1] - it["_center"][1]) ** 2) ** 0.5
                if d > args.tolerance:
                    fixed_drift.append({"ref": it["designator"], "driftMil": round(d, 3)})
                rdiff = abs(float(a.get("rotation") or 0) - float(it.get("rotation") or 0)) % 360.0
                rdiff = min(rdiff, 360.0 - rdiff)
                if rdiff > 0.01:
                    fixed_rot_drift.append({"ref": it["designator"], "deltaDeg": round(rdiff, 3)})

    ev = run_evidence(args.project, args.doc, out_dir)
    report = {
        "ok": bad == 0 and not locked_drift and not fixed_drift and not fixed_rot_drift
              and max_pos_err <= args.tolerance and max_rot_err <= 0.05,
        "plannedTargets": len(targets), "writeErrors": bad,
        "modifySteps": steps, "lockResult": lock_res,
        "saveExit": s1["exit_code"], "reloadExit": s2["exit_code"], "postSaveReloadOk": post_save_ok,
        "maxTargetCenterErrorMil": round(max_pos_err, 4), "targetCenterErrors": pos_errs,
        "maxTargetRotationErrorDeg": round(max_rot_err, 4),
        "lockedDrift": locked_drift, "nonTargetDrift": fixed_drift, "nonTargetRotationDrift": fixed_rot_drift,
        "lockedPreserved": not locked_drift,
        "evidence": ev,
    }
    (out_dir / "apply-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("modifySteps",)}, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def cmd_restore(args) -> int:
    out_dir = Path(args.out_dir) if args.out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
    snap = json.loads(Path(args.positions_from).read_text(encoding="utf-8"))
    targets = {c["designator"]: (c["primitiveId"], [(c["bbox"]["minX"] + c["bbox"]["maxX"]) / 2, (c["bbox"]["minY"] + c["bbox"]["maxY"]) / 2], c.get("rotation", 0)) for c in snap["components"]}
    orig_locked_ids = set(x for x in args.original_locked_ids.split(",") if x)
    orig_locked_refs = set()
    live = get_live_list(args.project, args.doc)
    for it in live["items"]:
        if it["primitiveId"] in orig_locked_ids:
            orig_locked_refs.add(it["designator"])

    common = ["--project", args.project, "--doc", args.doc]
    steps, bad, moved = [], 0, 0
    try:
        # 1) 解锁增量锁（只解锁不在原锁定集合里的 id）
        extra_locked = [it["primitiveId"] for it in live["items"] if it["locked"] and it["primitiveId"] not in orig_locked_ids]
        if extra_locked:
            for i in range(0, len(extra_locked), 40):
                r = run_cli(["pcb", "lock", "--ids", ",".join(extra_locked[i:i + 40]), "--unlock"] + common)
                steps.append({"step": "unlock_extra", "exit_code": r["exit_code"], "count": len(extra_locked[i:i + 40])})
                bad += 0 if r["exit_code"] == 0 else 1
        # 2) 恢复原 rotation（先转）与 bbox 中心（后移），跳过原锁定器件
        live = get_live_list(args.project, args.doc)
        moved = 0
        for ref, (pid, ctr, rot) in sorted(targets.items()):
            cur = live["by_ref"].get(ref)
            if not cur or ref in orig_locked_refs:
                continue
            if abs((cur.get("rotation") or 0) - rot) > 0.01:
                import json as _json
                rr = run_cli(["pcb", "modify", "--id", cur["primitiveId"], "--patch", _json.dumps({"rotation": rot})] + common)
                steps.append({"step": "restore_rotation", "ref": ref, "exit_code": rr["exit_code"], "stderr": rr["stderr"][-200:]})
                bad += 0 if rr["exit_code"] == 0 else 1
            dist = ((cur["_center"][0] - ctr[0]) ** 2 + (cur["_center"][1] - ctr[1]) ** 2) ** 0.5
            if dist <= args.tolerance:
                continue
            r = run_cli(["pcb", "modify", "--id", cur["primitiveId"], "--center", "--x", str(round(ctr[0], 4)), "--y", str(round(ctr[1], 4))] + common)
            steps.append({"step": "restore_center", "ref": ref, "exit_code": r["exit_code"], "stderr": r["stderr"][-200:]})
            bad += 0 if r["exit_code"] == 0 else 1
            moved += 1
        # 3) 恢复基线锁态
        orig_ids_now = [it["primitiveId"] for it in live["items"] if it["designator"] in orig_locked_refs or it["primitiveId"] in orig_locked_ids]
        if orig_ids_now:
            for i in range(0, len(orig_ids_now), 40):
                r = run_cli(["pcb", "lock", "--ids", ",".join(orig_ids_now[i:i + 40])] + common)
                steps.append({"step": "relock_original", "exit_code": r["exit_code"]})
                bad += 0 if r["exit_code"] == 0 else 1
    except Exception as exc:  # 恢复异常必须写报告并非零退出，绝不静默继续
        steps.append({"step": "exception", "error": repr(exc)})
        bad += 1
    s1 = run_cli(["pcb", "save"] + common)
    s2 = run_cli(["doc", "reload", args.doc, "--project", args.project])
    after = get_live_list(args.project, args.doc)
    max_err, max_rot_err = 0.0, 0.0
    for ref, (_, ctr, rot) in targets.items():
        a = after["by_ref"].get(ref)
        if a and ref not in orig_locked_refs:
            err = ((a["_center"][0] - ctr[0]) ** 2 + (a["_center"][1] - ctr[1]) ** 2) ** 0.5
            max_err = max(max_err, err)
            max_rot_err = max(max_rot_err, abs((a.get("rotation") or 0) - rot))
    report = {"ok": bad == 0 and max_err <= args.tolerance and max_rot_err <= 0.01 and s1["exit_code"] == 0 and s2["exit_code"] == 0,
              "movedCount": moved, "writeErrors": bad, "maxCenterErrorMil": round(max_err, 4),
              "maxRotationErrorDeg": round(max_rot_err, 4), "steps": steps}
    if out_dir:
        (out_dir / "restore-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "steps"}, ensure_ascii=False))
    return 0 if report["ok"] else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["apply", "restore"], default="apply")
    ap.add_argument("--placement")
    ap.add_argument("--positions-from")
    ap.add_argument("--original-locked-ids", default="")
    ap.add_argument("--project", required=True)
    ap.add_argument("--doc", default="PCB1")
    ap.add_argument("--out-dir")
    ap.add_argument("--no-lock", action="store_true")
    ap.add_argument("--tolerance", type=float, default=1.0, help="回读位置容差（mil）")
    args = ap.parse_args()
    if args.mode == "apply":
        if not args.placement or not args.out_dir:
            ap.error("apply 模式需要 --placement 与 --out-dir")
        sys.exit(cmd_apply(args))
    if not args.positions_from:
        ap.error("restore 模式需要 --positions-from")
    sys.exit(cmd_restore(args))


if __name__ == "__main__":
    main()
