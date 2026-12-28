#!/usr/bin/env python3
"""工程师布局先验自动推断离线自检（纯标准库，无需 EDA 窗口）。

验证两层：
  1. 合成板泛化：去耦组、LED 限流、按键上拉、接口保护、电源链与功能模块分区
  2. 真实 ESP32 全板网表：与人工手写 29 条布局约束逐条对照，量化经验覆盖率与增量发现

用法：python3 scripts/test_placement_priors.py [--out evidence/placement-priors/priors-tests.json]
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from infer_placement_priors import infer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "evidence/placement-priors/esp32-netlist.json"
SPEC = ROOT / "cases/case_esp32_fullboard/constraints.json"


def check(name, cond, detail=""):
    return {"name": name, "pass": bool(cond), "detail": str(detail)}


def comp(des, device, pads):
    return {"designator": des, "device": device,
            "pads": [{"padNumber": str(n), "net": net, "x": x, "y": y}
                     for n, net, x, y in pads]}


def synth_board():
    """合成最小板：去耦电容、LED 限流、按键上拉、USB 保险丝与 ESD 电容、功能模块。"""
    return {"components": [
        comp("U1", "MCU32", [("1", "3V3", 0, 0), ("2", "GND", 0, 40), ("3", "IO1", 20, 20),
                             ("4", "IO2", 20, 40), ("5", "EN", -20, 20)]),
        comp("C1", "GRM21B", [("1", "3V3", 40, 0), ("2", "GND", 40, 40)]),
        comp("C2", "CC0603", [("1", "3V3", 60, 0), ("2", "GND", 60, 40)]),
        comp("C3", "CC0603", [("1", "+5V", 80, 0), ("2", "GND", 80, 40)]),
        comp("U2", "LDO33", [("1", "+5V", 100, 0), ("2", "GND", 100, 40), ("3", "3V3", 100, 20)]),
        comp("LED1", "HSMG", [("1", "$1N1", 20, 80), ("2", "GND", 20, 100)]),
        comp("R1", "0805", [("1", "$1N1", 40, 80), ("2", "IO1", 40, 100)]),
        comp("SW1", "TACT", [("1", "$1N2", -60, 80), ("2", "GND", -60, 100)]),
        comp("R2", "0805", [("1", "$1N2", -40, 80), ("2", "EN", -40, 100)]),
        comp("USB1", "TYPE-C16PIN", [("1", "UVCC", -120, 0), ("2", "$1N3", -120, 20),
                                     ("3", "GND", -120, 40)]),
        comp("F1", "MF-USMF050", [("1", "UVCC", -100, 0), ("2", "+5V", -100, 40)]),
        comp("C4", "CC0603", [("1", "$1N3", -90, 20), ("2", "GND", -90, 40)]),
        comp("U3", "CH340C", [("1", "$1N3", -60, 20), ("2", "GND", -60, 40),
                              ("3", "TX", -60, 60)]),
    ]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    results = []

    # ---- 合成板泛化测试 ----
    s = infer(synth_board())
    dec = {(g["power_net"], tuple(g["caps"]), tuple(g["target_ics"])) for g in s["decoupling_groups"]}
    results.append(check("synth_decoupling_3v3_group",
                         ("3V3", ("C1", "C2"), ("U1", "U2")) in dec, dec))
    results.append(check("synth_decoupling_5v_group",
                         ("+5V", ("C3",), ("U2",)) in dec, dec))
    pairs = {frozenset((p["a"], p["b"])): p for p in s["local_pairs"]}
    results.append(check("synth_led_series_resistor_pair",
                         frozenset(("LED1", "R1")) in pairs and
                         pairs[frozenset(("LED1", "R1"))]["role"] == "LED限流电阻贴身"))
    results.append(check("synth_switch_pullup_pair",
                         frozenset(("R2", "SW1")) in pairs and
                         pairs[frozenset(("R2", "SW1"))]["role"] == "按键上拉/下拉电阻贴身"))
    results.append(check("synth_usb_fuse_pair",
                         frozenset(("F1", "USB1")) in pairs and
                         pairs[frozenset(("F1", "USB1"))]["role"] == "接口输入保险丝贴身"))
    results.append(check("synth_usb_esd_cap_pair",
                         frozenset(("C4", "USB1")) in pairs and
                         pairs[frozenset(("C4", "USB1"))]["role"] == "信号滤波/ESD电容贴身"))
    sec = {(x["res"], x["ic"], x["net"]) for x in s["secondary_anchors"]}
    results.append(check("synth_switch_pullup_secondary_anchor",
                         ("R2", "U1", "EN") in sec, sec))
    results.append(check("synth_interface_anchor_detected",
                         "USB1" in {g["anchor"] for g in s["interface_groups"]}))
    results.append(check("synth_power_chain_3v3",
                         any(c["power_net"] == "3V3" and "U2" in c["regulators"] for c in s["power_chains"])))
    results.append(check("synth_functional_modules_nonempty", len(s["functional_modules"]) >= 2,
                         len(s["functional_modules"])))
    results.append(check("synth_usb_module_isolated",
                         any("USB1" in m["members"] and "U3" in m["members"] and "U1" not in m["members"]
                             for m in s["functional_modules"])))

    # ---- 真实 ESP32 全板网表 + 人工手写约束金标准 ----
    board = json.loads(FIXTURE.read_text(encoding="utf-8"))
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    cons = [c for c in spec["constraints"] if c.get("layout")]
    p = infer(board)

    inferred_pairs = {(frozenset((x["a"], x["b"])), x["net"]): x for x in p["local_pairs"]}
    inferred_dec = {(tuple(sorted(g["caps"])), g["power_net"]): g for g in p["decoupling_groups"]}
    inferred_anchors = {g["anchor"] for g in p["interface_groups"]}
    power_chain_members = {ch["power_net"]: set(ch["all_members"]) for ch in p["power_chains"]}
    sec_keys = {(frozenset((x["res"], x["ic"])), x["net"]) for x in p["secondary_anchors"]}

    rows, strict, strict_hit, with_anchor, anchor_hit = [], 0, 0, 0, 0
    for c in cons:
        l = c["layout"]
        t = l["type"]
        hit, category = False, "经验可推断"
        if t in ("decoupling_distance", "loop_perimeter"):
            caps, pwr = tuple(sorted(l["cap_refs"])), l["power_net"]
            hit = any(gp == pwr and set(caps) <= set(gc) for (gc, gp) in inferred_dec)
        elif t == "proximity_distance":
            key = (frozenset((l["refs"][0], l["target_ref"])), l["net"])
            hit = (key in inferred_pairs or key in sec_keys or
                   (l["net"] in power_chain_members and key[0] <= power_chain_members[l["net"]]))
        elif t == "keepout_zone":
            hit = l["anchor_ref"] in inferred_anchors
        elif t == "board_edge":
            category = "接口锚点(方位需人工)" if l["refs"][0] in inferred_anchors else "主控/机械窗口(需人工)"
            hit = l["refs"][0] in inferred_anchors
        elif t == "min_spacing":
            category = "工艺间距(规则库)"
        if category in ("经验可推断", "接口锚点(方位需人工)"):
            with_anchor += 1
            anchor_hit += int(hit)
        if category == "经验可推断":
            strict += 1
            strict_hit += int(hit)
        rows.append({"id": c["id"], "type": t, "category": category, "hit": hit})

    results.append(check("esp32_board_components", p["board_summary"]["components"] == 37))
    results.append(check("esp32_power_nets_detected",
                         set(p["board_summary"]["power_nets"]) == {"+5V", "3V3", "UVCC"}))
    results.append(check("esp32_decoupling_groups_2",
                         len(p["decoupling_groups"]) == 2, len(p["decoupling_groups"])))
    results.append(check("esp32_dec_3v3_caps",
                         ("C1", "C1002", "C1005", "C1006") in [tuple(sorted(g["caps"]))
                                                               for g in p["decoupling_groups"] if g["power_net"] == "3V3"]))
    results.append(check("esp32_dec_5v_caps",
                         ("C1003", "C1004") in [tuple(sorted(g["caps"]))
                                                for g in p["decoupling_groups"] if g["power_net"] == "+5V"]))
    results.append(check("esp32_led_pairs_4",
                         sum(1 for x in p["local_pairs"] if x["role"] == "LED限流电阻贴身") == 4))
    results.append(check("esp32_switch_pairs_2",
                         sum(1 for x in p["local_pairs"] if x["role"] == "按键上拉/下拉电阻贴身") == 2))
    results.append(check("esp32_switch_secondary_anchors_2", len(p["secondary_anchors"]) == 2))
    results.append(check("esp32_interface_anchors_6", len(p["interface_groups"]) == 6))
    results.append(check("esp32_functional_modules_7", len(p["functional_modules"]) == 7))
    results.append(check("esp32_usb_download_module_8",
                         any(m["size"] == 8 and "USB1001" in m["members"] and "U1001" in m["members"]
                             for m in p["functional_modules"])))
    results.append(check("esp32_manual_layout_constraints_29", len(cons) == 29, len(cons)))
    results.append(check("esp32_strict_experience_coverage_100pct",
                         strict == 19 and strict_hit == 19, f"{strict_hit}/{strict}"))
    results.append(check("esp32_experience_plus_interface_anchor_100pct",
                         with_anchor == 25 and anchor_hit == 25, f"{anchor_hit}/{with_anchor}"))
    results.append(check("esp32_mechanical_window_not_overclaimed",
                         any(r["category"] == "主控/机械窗口(需人工)" for r in rows)))

    manual_pairs = {(frozenset((c["layout"]["refs"][0], c["layout"]["target_ref"])), c["layout"]["net"])
                    for c in cons if c["layout"]["type"] == "proximity_distance"}
    novel = [x for k, x in inferred_pairs.items()
             if k not in manual_pairs and x["role"] not in ("接口信号贴身", "模块间接口信号")]
    results.append(check("esp32_novel_priors_found_3", len(novel) == 3, [x["a"] + "<->" + x["b"] for x in novel]))
    results.append(check("esp32_novel_usb_esd_cap",
                         any(x["a"] == "USB1001" and x["b"] == "C1001" for x in novel)))
    results.append(check("esp32_all_suggested_constraints_strings",
                         all(isinstance(x.get("suggested_constraint"), str)
                             for grp in ("decoupling_groups", "local_pairs", "secondary_anchors")
                             for x in p[grp])))

    # ---- 泛化：从网表推断与具体坐标解耦（同网表不同布局，先验应完全一致） ----
    shifted = json.loads(json.dumps(board))
    for c in shifted["components"]:
        c["x"] = (c.get("x") or 0) + 777
        c["y"] = (c.get("y") or 0) - 333
        for pad in c["pads"]:
            if pad.get("x") is not None:
                pad["x"] += 777
                pad["y"] -= 333
    p2 = infer(shifted)
    results.append(check("priors_layout_invariant",
                         p2["decoupling_groups"] == p["decoupling_groups"] and
                         p2["functional_modules"] == p["functional_modules"] and
                         [(x["a"], x["b"], x["net"]) for x in p2["local_pairs"]] ==
                         [(x["a"], x["b"], x["net"]) for x in p["local_pairs"]]))

    passed = sum(1 for r in results if r["pass"])
    out = {"all_pass": passed == len(results), "passed": passed, "total": len(results),
           "results": results,
           "esp32_strict_experience_coverage_pct": round(100 * strict_hit / strict, 1),
           "esp32_experience_plus_anchor_coverage_pct": round(100 * anchor_hit / with_anchor, 1),
           "novel_priors": novel}
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"placement priors self-test: {passed}/{len(results)} passed; "
          f"ESP32 experience coverage {strict_hit}/{strict} ({100*strict_hit/strict:.1f}%), "
          f"novel priors {len(novel)}")
    for r in results:
        if not r["pass"]:
            print("  FAIL:", r["name"], r["detail"])
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
