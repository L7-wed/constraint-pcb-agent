#!/usr/bin/env python3
"""逐条约束举证聚合：把规范表每条约束对照到可核验的真实证据。

诚实原则：
- A 类：只有在编译计划中被编译、且严格回读通过，才记 machine_verified；
- B 类：有对应 DRC/check/net-path 原始证据记 machine_measured（可测量但需解读）；
- C 类：明确记 human_review_required，绝不冒充机器通过；
- 缺证据一律 evidence_missing，不静默算通过。

用法：
  python3 scripts/verify_evidence.py --spec cases/case1_mcu_min/constraints.json \
      --plan cases/case1_mcu_min/compile-plan.json \
      --apply evidence/phase1/case1-apply.json \
      --drc-before evidence/phase1/case1-drc.json \
      --drc-after evidence/phase1/case1-drc-final.json \
      --out evidence/phase1/case1-verification.json
"""
import argparse
import json
from pathlib import Path


def loadj(p):
    if not p:
        return None
    f = Path(p)
    if not f.is_file():
        return None
    s = f.read_text(encoding="utf-8", errors="replace")
    i = s.find("{")
    if i < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(s[i:])[0]
    except json.JSONDecodeError:
        return None


def drc_counts(d):
    if not isinstance(d, dict):
        return None
    return {"passed": d.get("passed"), "total": d.get("total"),
            "counts": d.get("counts", {})}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--plan")
    ap.add_argument("--apply")
    ap.add_argument("--drc-before")
    ap.add_argument("--drc-after")
    ap.add_argument("--check")
    ap.add_argument("--net-path", action="append", default=[],
                    help="net-path 举证文件（apply_plan 产出的 summary）")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    plan = loadj(args.plan)
    apply_ev = loadj(args.apply)
    before = loadj(args.drc_before)
    after = loadj(args.drc_after)
    # pcb check 输出是文本摘要而非 JSON，文件存在且非空即为有效原始证据
    check_raw = None
    if args.check and Path(args.check).is_file():
        t = Path(args.check).read_text(encoding="utf-8", errors="replace").strip()
        check_raw = t[:400] if t else None

    compiled = {c["id"] for c in (plan or {}).get("compiled", [])} if isinstance(plan, dict) else set()
    apply_ok = bool(apply_ev and apply_ev.get("ok")) if isinstance(apply_ev, dict) else False
    apply_checks = apply_ev.get("checks", {}) if isinstance(apply_ev, dict) else {}

    netpath = []
    for p in args.net_path:
        d = loadj(p)
        if isinstance(d, dict):
            s = next((x for x in d.get("steps", []) if x.get("step") == "net-path"), None)
            if s:
                netpath.append({"file": str(Path(p).name), "net": d.get("net"),
                                "ok": s.get("ok"),
                                "stdout": s.get("result", {}).get("stdout", "")[:400]})

    rows = []
    for c in spec["constraints"]:
        layer, prio, cid = c["enforce_layer"], c["priority"], c["id"]
        verify = c.get("verify_command", "")
        status, evidence, note = "evidence_missing", [], ""

        if layer == "A":
            if cid in compiled and apply_ok:
                status = "machine_verified"
                evidence = [args.plan, args.apply]
                note = "已编译为 CLI 命令，且经 save → reload → fresh readback 严格逐字段回读通过"
            elif cid in compiled:
                status = "machine_measured"
                evidence = [args.plan]
                note = "已编译为 CLI 命令，但缺少严格回读通过证据"
            else:
                note = "未编译（缺少 eda_action 或被显式跳过）"
        elif layer == "B":
            matched = []
            if "drc" in verify.lower() and after:
                matched.append(args.drc_after)
            if "check" in verify.lower() and check_raw:
                matched.append(args.check)
            if "net-path" in verify.lower() and netpath:
                matched.extend(args.net_path)
            if matched:
                status = "machine_measured"
                evidence = matched
                note = "已有原始机器校验输出；数值需按规范表阈值解读，不做自动通过判定"
            else:
                note = "未找到对应 DRC / check / net-path 原始证据"
        else:
            status = "human_review_required"
            evidence = []
            note = "C 类约束只能人工复核，Skill 明确不冒充机器通过"

        rows.append({"id": cid, "priority": prio, "enforce_layer": layer,
                     "verify_command": verify, "status": status,
                     "evidence": evidence, "note": note})

    p0 = [r for r in rows if r["priority"] == "P0"]
    p0_machine = [r for r in p0 if r["status"] in ("machine_verified", "machine_measured")]
    summary = {
        "ok": True,
        "spec": str(Path(args.spec).resolve()),
        "total_constraints": len(rows),
        "by_layer": {L: sum(1 for r in rows if r["enforce_layer"] == L) for L in "ABC"},
        "by_priority": {P: sum(1 for r in rows if r["priority"] == P) for P in ("P0", "P1", "P2")},
        "by_status": {S: sum(1 for r in rows if r["status"] == S) for S in
                      ("machine_verified", "machine_measured", "human_review_required", "evidence_missing")},
        "p0_total": len(p0),
        "p0_with_machine_evidence": len(p0_machine),
        "p0_machine_evidence_rate": round(len(p0_machine) / len(p0), 4) if p0 else None,
        "a_class_strict_readback": apply_checks,
        "drc_before": drc_counts(before),
        "drc_after": drc_counts(after),
        "drc_connection_error_before": (before or {}).get("counts", {}).get("Connection Error", 0),
        "drc_connection_error_after": (after or {}).get("counts", {}).get("Connection Error", 0),
        "pcb_check_summary": check_raw,
        "net_path_proofs": netpath,
        "honesty_note": "C 类约束与缺少证据的条目均不计为通过；DRC 剩余 Netlist Error 来自测试夹具未同步原理图，如实保留",
    }
    out = {"summary": summary, "constraints": rows}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    main()
