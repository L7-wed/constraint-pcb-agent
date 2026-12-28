#!/usr/bin/env python3
"""离线流水线自检（无需 EDA 窗口，可直接作为赛事可运行测试案例的入口）。

覆盖：
1. 七域普遍性规则库字段完整性、适用条件与 ID 唯一性
2. 规范表硬门禁：低置信度 / 模糊词 / 重复 ID / 非法 eda_action 阻断
3. A 类规则编译器：命令白名单、dry-run 与严格回读序列
4. 三案例规范表与编译计划完整性、dry-run 能力差异如实标注
5. AI 策略层：坐标红线、rip-up 排除已锁定网、迭代策略
6. apply_rules 路径归一化与 verify_evidence 诚实性

用法：python3 scripts/test_pipeline.py [--out evidence/phase1/pipeline-tests.json]
"""
import argparse
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate_spec import validate
import strategy  # noqa: E402
from apply_rules import norm_path, walk_diff, is_label_only_diff  # noqa: E402
from compile_plan import DRY_RUN_UNSUPPORTED, DRY_RUN_DEPENDENT  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CASES = {"case1_mcu_min": (8, 3), "case2_dcdc_sensor": (11, 4),
         "case3_smartcar_camera": (12, 5)}


def load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def check(name, cond, detail=""):
    return {"name": name, "pass": bool(cond), "detail": detail}


def main():
    results = []
    req = ["id", "source", "quantified_rule", "priority", "enforce_layer",
           "verify_command", "confidence", "human_confirmed"]
    ids, total = set(), 0
    rule_files = sorted((ROOT / "rules").glob("[0-9]*.json"))
    results.append(check("rules_domain_files==7", len(rule_files) == 7,
                         ",".join(p.name for p in rule_files)))
    for p in rule_files:
        d = load_json(p)
        for r in d["rules"]:
            total += 1
            assert_fields = all(k in r for k in req)
            results.append(check(f"rule_fields:{r['id']}", assert_fields, p.name))
            results.append(check(f"rule_unique:{r['id']}", r["id"] not in ids, p.name))
            results.append(check(f"rule_applicability:{r['id']}", bool(r.get("applicability")), p.name))
            ids.add(r["id"])
    results.append(check("rules_total>=100", total >= 100, f"total={total}"))
    results.append(check("rules_sources_index_exists", (ROOT / "rules" / "sources.json").exists()
                         and (ROOT / "rules" / "INDEX.md").exists()))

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

    # --- 三案例规范表与编译计划 ---
    for case, (n_spec, n_compiled) in CASES.items():
        cd = ROOT / "cases" / case
        s = load_json(cd / "constraints.json")
        v = validate(s)
        results.append(check(f"{case}:spec_gate", v["ok"] and v["stats"]["total"] == n_spec,
                             json.dumps(v.get("stats", {}), ensure_ascii=False)))
        p = load_json(cd / "compile-plan.json")
        results.append(check(f"{case}:compiled_count", len(p["compiled"]) == n_compiled))
        results.append(check(f"{case}:no_guessed_action", not p["skipped_a"]))
        results.append(check(f"{case}:readback_sequence", len(p["readback_commands"]) == 3
                             and "doc" in " ".join(p["readback_commands"][1])))
        results.append(check(f"{case}:dry_run_notes",
                             p["dry_run_notes"]["unsupported_commands"] == sorted(DRY_RUN_UNSUPPORTED)
                             and p["dry_run_notes"]["dependent_commands"] == sorted(DRY_RUN_DEPENDENT)))
        for r in p["dry_run_results"] or []:
            if r["mode"] == "help-probe":
                results.append(check(f"{case}:probe_not_fake_dryrun",
                                     "--dry-run" not in r["cmd"] and "能力探测" in r.get("note", "")))

    # --- AI 策略层：坐标红线与重排安全性 ---
    strat = load_json(ROOT / "evidence" / "phase1" / "case1-strategy.json")
    results.append(check("strategy_no_coordinate_leak", strat["no_coordinate_leak"]
                         and not strat["leaked_coordinate_keys"]))
    results.append(check("strategy_boundary_declared", "不输出" in strat["boundary"]))
    results.append(check("strategy_requests_have_no_points", all(
        "points" not in r["args"] for r in strat["solve_requests"])))
    results.append(check("strategy_locked_net_excluded_from_ripup",
                         not set(strat["locked_nets_in_board"]) & set(strat["rip_up_order"]["candidates"])))
    results.append(check("strategy_iteration_bounded",
                         1 <= strat["iteration_policy"]["max_rounds"] <= 5
                         and "人工介入" in strat["iteration_policy"]["on_no_convergence"]))
    results.append(check("strategy_conflict_audit_fields",
                         "constraint_id" in strat["conflict_arbitration"]["audit_fields"]))
    # 网络权重提取：P0 网必须排在 P2 网之前
    weights = strategy.collect_nets(spec)
    results.append(check("strategy_p0_outweighs_p2",
                         weights.get("GND", {}).get("max_priority") == "P0"))

    # --- apply_rules 路径归一化与严格 diff ---
    results.append(check("norm_path_cli_style",
                         norm_path("Spacing.Safe Spacing.copperThickness1oz.tables.1.content.0.0")
                         == "Spacing.Safe Spacing.copperThickness1oz.tables.1.content.0.0"))
    results.append(check("norm_path_diff_style_matches",
                         norm_path("ruleConfiguration.Spacing.Safe Spacing.copperThickness1oz.tables.1.content[0][0]")
                         == "Spacing.Safe Spacing.copperThickness1oz.tables.1.content.0.0"))
    d = walk_diff({"a": {"b": 0.3}}, {"a": {"b": 0.2999994}})
    results.append(check("strict_diff_detects_float_tail", len(d) == 1 and "b" in d[0]["path"]))
    results.append(check("strict_diff_tolerance", not walk_diff({"a": 1.0}, {"a": 1.0 + 1e-12})))
    results.append(check("label_only_config_rename_allowed",
                         is_label_only_diff({"path": "configurationName", "before": "JLCPCB Capability", "after": "自定义配置1"})))
    results.append(check("label_only_numeric_never_exempt",
                         not is_label_only_diff({"path": "configurationName", "before": 1, "after": 2})
                         and not is_label_only_diff({"path": "ruleConfiguration.Track.min", "before": "a", "after": "b"})))

    # --- verify_evidence 诚实性：C 类绝不冒充机器通过 ---
    ver = load_json(ROOT / "evidence" / "phase1" / "case1-verification.json")
    c_rows = [r for r in ver["constraints"] if r["enforce_layer"] == "C"]
    results.append(check("verify_c_layer_never_machine_pass",
                         c_rows and all(r["status"] == "human_review_required" for r in c_rows)))
    results.append(check("verify_drc_convergence_recorded",
                         ver["summary"]["drc_connection_error_before"] == 4
                         and ver["summary"]["drc_connection_error_after"] == 0
                         and ver["summary"]["drc_after"]["total"] == 1))
    results.append(check("verify_honesty_note", "不计为通过" in ver["summary"]["honesty_note"]))
    results.append(check("verify_status_counts_consistent",
                         sum(ver["summary"]["by_status"].values()) == ver["summary"]["total_constraints"]))

    # --- 离线三案例 run-report 存在且求解链路全绿 ---
    for case in CASES:
        rp = ROOT / "evidence" / case / "run-report.json"
        if rp.is_file():
            d = load_json(rp)
            results.append(check(f"{case}:offline_run_ok", d["ok"] and d["solve_requests"] == 3))
            results.append(check(f"{case}:offline_solve_checks",
                                 len(d["solve_checks"]) == 3
                                 and all(s["solve_exit"] == 0 and s["check_exit"] == 0
                                         for s in d["solve_checks"])))

    # --- layout 布局约束硬门禁（2026-12-28 新增） ---
    lspec = load_json(ROOT / "cases" / "case_b4_layout" / "constraints.json")
    lv = validate(lspec)
    results.append(check("layout_spec_gate_ok", lv["ok"] and lv["stats"]["B"] == 8))
    _schema = load_json(ROOT / "schema" / "constraint_spec.schema.json")
    results.append(check("schema_declares_layout_kind_and_layout",
                         "layoutConstraint" in _schema["$defs"]
                         and "layout" in _schema["properties"]["constraints"]["items"]["properties"]
                         and "kind" in _schema["properties"]["constraints"]["items"]["properties"]))
    for name, mut in (
        ("layout_forbid_A_layer", lambda s: s["constraints"][0].update(enforce_layer="A")),
        ("layout_forbid_eda_action", lambda s: s["constraints"][0].update(eda_action={"cmd": "pcb config track", "args": {}})),
        ("layout_forbid_missing_layout", lambda s: s["constraints"][0].pop("layout")),
        ("layout_forbid_nonpositive_limit", lambda s: s["constraints"][0]["layout"].update(max_distance_mil=0)),
        ("layout_forbid_edge_min_gt_max", lambda s: s["constraints"][6]["layout"].update(min_distance_mil=200)),
        ("layout_forbid_vague_wording", lambda s: s["constraints"][0].update(quantified_rule="去耦电容尽量靠近电源引脚")),
        ("layout_forbid_low_confidence", lambda s: s["constraints"][2].update(confidence=0.5)),
    ):
        bs = copy.deepcopy(lspec)
        mut(bs)
        results.append(check(name, not validate(bs)["ok"]))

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
