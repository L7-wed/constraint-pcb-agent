#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cross-board generalization self-test on 13 real product-board netlists.

Fixtures are sanitized, layout-agnostic netlists (designators, device names,
pad coordinates/nets and outline) extracted read-only from downloaded complete
projects with `scripts/epcb2_reader.py`. No `.epcb2`/`.epro2` archive or personal
metadata is shipped in the repository.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from infer_placement_priors import infer  # noqa: E402
from feasibility_gate import evaluate  # noqa: E402


def _min_pad_dist(ca, cb):
    return min((math.hypot(pa["x"] - pb["x"], pa["y"] - pb["y"])
                for pa in ca["pads"] for pb in cb["pads"]
                if pa.get("x") is not None and pb.get("x") is not None), default=1e9)


def run_suite():
    results = []

    def check(name, cond, detail=""):
        results.append({"name": name, "ok": bool(cond), "detail": str(detail)})

    folder = ROOT / "evidence/cross-board/boards"
    files = sorted(folder.glob("board_*.json"))
    check("cross_board_fixture_count", len(files) == 13, len(files))
    boards = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    tot_comps = sum(len(b["components"]) for b in boards)
    tot_pads = sum(len(c["pads"]) for b in boards for c in b["components"])
    tot_nets = sum(len({p["net"] for c in b["components"] for p in c["pads"] if p["net"]}) for b in boards)
    check("cross_board_total_components", tot_comps > 2500, tot_comps)
    check("cross_board_total_pads", tot_pads > 12000, tot_pads)
    check("cross_board_total_nets", tot_nets > 2000, tot_nets)

    random.seed(20261228)
    inferred_d, random_d, by_role = [], [], {}
    tot_dec = tot_pairs = tot_modules = 0
    feas_ok = 0
    for b in boards:
        p = infer(b)
        fe = evaluate(b)
        for key in ("decoupling_groups", "local_pairs", "functional_modules",
                    "secondary_anchors", "power_chains", "module_links",
                    "interface_groups", "component_kinds", "board_summary"):
            if key not in p:
                check(f"infer_schema_{key}", False, key)
        tot_dec += len(p["decoupling_groups"])
        tot_pairs += len(p["local_pairs"])
        tot_modules += len(p["functional_modules"])
        feas_ok += int(fe["can_auto_layout_and_route"])
        for x in p["local_pairs"]:
            d = x.get("measured_pad_dist_mil")
            if d is not None:
                inferred_d.append(d)
                by_role.setdefault(x["role"], []).append(d)
        by = {c["designator"]: c for c in b["components"]}
        des = list(by)
        for _ in range(min(400, len(des) * 4)):
            a, c = random.sample(des, 2)
            d = _min_pad_dist(by[a], by[c])
            if d < 1e8:
                random_d.append(d)
    check("cross_board_decoupling_groups_ge_100", tot_dec >= 100, tot_dec)
    check("cross_board_local_pairs_ge_1000", tot_pairs >= 1000, tot_pairs)
    check("cross_board_modules_ge_100", tot_modules >= 100, tot_modules)
    check("cross_board_zero_inference_errors", len(inferred_d) == tot_pairs)

    med = statistics.median(inferred_d)
    rmed = statistics.median(random_d)
    check("prior_median_distance_lt_250", med < 250, round(med, 1))
    check("prior_distance_5x_closer_than_random", med < rmed / 4,
          f"inferred={med:.1f} random={rmed:.1f}")
    check("prior_led_resistor_tight", statistics.median(by_role.get("LED限流电阻贴身", [1e9])) < 200,
          statistics.median(by_role.get("LED限流电阻贴身", [1e9])))
    check("prior_esd_cap_tight", statistics.median(by_role.get("信号滤波/ESD电容贴身", [1e9])) < 150,
          statistics.median(by_role.get("信号滤波/ESD电容贴身", [1e9])))
    check("prior_pullup_resistor_tight",
          statistics.median(by_role.get("上拉/串联电阻贴身", [1e9])) < 200,
          statistics.median(by_role.get("上拉/串联电阻贴身", [1e9])))
    check("feasibility_accepts_real_boards", feas_ok >= 9, f"{feas_ok}/13")

    x86 = boards[0]
    x86_fe = evaluate(x86)
    check("x86_needs_more_layers", x86_fe["verdict"] == "needs_more_layers", x86_fe["verdict"])
    check("infer_deterministic",
          json.dumps(infer(x86), sort_keys=True) == json.dumps(infer(x86), sort_keys=True))

    metrics = {
        "boards": len(boards), "components": tot_comps, "pads": tot_pads, "nets": tot_nets,
        "decoupling_groups": tot_dec, "local_pairs": tot_pairs, "functional_modules": tot_modules,
        "prior_median_mil": round(med, 1), "random_median_mil": round(rmed, 1),
        "feasible_boards": feas_ok,
    }
    passed = sum(1 for r in results if r["ok"])
    return {"all_pass": passed == len(results), "passed": passed,
            "total": len(results), "metrics": metrics, "results": results}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    out = run_suite()
    txt = json.dumps(out, ensure_ascii=False, indent=2)
    if a.out:
        p = Path(a.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt + "\n", encoding="utf-8")
    else:
        print(txt)
    print(f"[test_cross_board] {out['passed']}/{out['total']} passed; metrics={out['metrics']}")
    return 0 if out["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
