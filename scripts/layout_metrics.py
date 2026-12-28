#!/usr/bin/env python3
"""对任意布局（placement JSON 或 pcb dump 板快照）计算同一套 layout 指标与逐条满足情况。

所有实验臂（初始 / 官方 place-constrained / 官方 auto-place / 自研优化）都用本模块与
同一份约束规范表测量，保证去耦距离、回路周长、指定板边指标口径完全一致。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout_core import LayoutBoard, LayoutProblem, positions_from_board, render_svg  # noqa: E402
from validate_spec import validate  # noqa: E402


def measure_on_snapshot(board_json: str | dict, spec: dict, movable_refs=None,
                        extra_locked_refs=None, placement_json: str | None = None) -> tuple[dict, LayoutBoard, LayoutProblem]:
    data = board_json if isinstance(board_json, dict) else json.loads(Path(board_json).read_text(encoding="utf-8"))
    board = LayoutBoard(data, source="" if isinstance(board_json, dict) else str(Path(board_json).resolve()))
    problem = LayoutProblem(board, spec, movable_refs=movable_refs, extra_locked_refs=extra_locked_refs)
    angles = None
    if placement_json:
        pl = json.loads(Path(placement_json).read_text(encoding="utf-8"))
        positions = {k: list(v) for k, v in pl["finalPositions"].items()}
        angles = pl.get("finalAngles")
    else:
        positions = positions_from_board(board, data)
    return problem.evaluate(positions, angles=angles), board, problem


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", required=True)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--placement")
    ap.add_argument("--locked-refs", default="")
    ap.add_argument("--out")
    ap.add_argument("--svg")
    args = ap.parse_args()
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    vr = validate(spec)
    if not vr["ok"]:
        print(json.dumps({"ok": False, "errors": vr["errors"]}, ensure_ascii=False))
        sys.exit(2)
    res, board, problem = measure_on_snapshot(args.board, spec, extra_locked_refs=[x for x in args.locked_refs.split(",") if x], placement_json=args.placement)
    if args.svg:
        pl = json.loads(Path(args.placement).read_text(encoding="utf-8")) if args.placement else None
        positions = {k: list(v) for k, v in pl["finalPositions"].items()} if pl else board.initial_centers
        render_svg(board, positions, args.svg, problem, title=args.board)
    text = json.dumps(res, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(json.dumps(res["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
