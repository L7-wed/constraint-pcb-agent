# 自研求解器实测报告（第 1 阶段）

> 所有数值均来自原始 JSON 与实测命令，不使用预设结果。板快照：`evidence/phase1/board-case1.json`（SHA256 `9b763e824544d9a3ffd6b3f0fbebb0e5a7d1dbb97fe3cda86004f3fd93d43b4e`）。

## 1. 实现范围

`scripts/solver.py`，纯 Python 标准库，无第三方依赖：

- 精确几何建模：旋转矩形/圆形焊盘、已有铜线、圆弧（折线逼近）、过孔圆盘、板框多边形、禁布区；
- 精确净距：线段-线段、线段-多边形、线段-圆，板边净距与 `copperToEdgeMil` 对齐；默认禁止 via-in-pad；
- 八方向 45° A*（带方向状态，转弯惩罚），双层（TOP/BOTTOM）换孔搜索，过孔代价与状态上限可控；
- 多网优先级顺序求解 + 冲突时按逆序 rip-up 未锁定网（最多 4 轮，锁定网与 P0 不拆）；
- `solve` 输出**官方 `route check` 严格兼容的纯净 plan**（单层零过孔时无额外字段），扩展明细另存 `*.detail.json`；
- `check` 独立复验：只从 board + request + plan 重新验几何与哈希，不复用求解器搜索状态；
- `scripts/apply_plan.py --detail` 已支持按 `routes` / `vias` 写回双层路径，`run_case.py --solver self` 已接入三案例一键复现。

## 2. 与官方 `pcb route solve` 同板同请求双向对照

命令：`python3 scripts/compare_solver.py --board evidence/phase1/board-case1.json --requests evidence/phase1/requests/REQ-001.json evidence/phase1/requests/REQ-002.json --out-dir evidence/solver/comparison`

| 请求 | 官方 solve | 自研 solve | 长度（官方 / 自研，mil） | 官方 check 验自研 plan | 自研 check 验官方 plan |
| --- | --- | --- | --- | --- | --- |
| REQ-001 (GND) | pass | pass | 1212.4264069 / 1212.426407 | **pass** | **pass** |
| REQ-002 (VIN) | pass | pass | 1200 / 1200.0 | **pass** | **pass** |

结论：自研求解器在官方能力范围内与之**几何等价**，并可通过官方独立复验，不是自说自话。

原始证据：`evidence/solver/comparison/comparison.json`、`official-*.json`、`self-*.json`、`official-check-on-self-*.json`、`self-check-on-official-*.json` 及同名 SVG。

### 边界发现（如实记录）

把 `evidence/phase0/route-request.json`（空白夹具板的 VOUT 请求）套到 case1 板快照时，官方 `route solve` 直接复用了板快照中已有的 3 段同网 VOUT 铜，但官方 `route check` 对新 plan 判 `path segment 0 violates clearance`。这说明官方 solve/check 对「已有同网铜是否需保持净距」的口径不一致；该请求与板快照不匹配，已排除在对照之外，不作为自研求解器缺陷。

## 3. 能力边界实证：TOP 层贯穿阻挡下的双层换孔

夹具：`evidence/solver/via-demo/blocked-board.json`，在 TOP 层 `x=1150`、`y=0..1500`、线宽 100 mil 增加异网 `BLOCK` 铜带，将板分为左右两半；请求仍为 GND `U1.3 → U2.3`。

| 求解器 | 结果 | 证据 |
| --- | --- | --- |
| 官方 `pcb route solve`（单层零过孔） | `incomplete`，`no-path-within-bounds`，退出码 1 | `evidence/solver/via-demo/official-GND.json` |
| 自研 `solver.py solve --allow-vias` | `pass`，TOP→BOTTOM→TOP，2 个过孔、2 转折、1208.2843 mil，退出码 0 | `evidence/solver/via-demo/self-via-GND.detail.json` |

过孔落在 `(581.9, 850.6)` 与 `(1651.9, 850.6)`，均在 SMD 焊盘外（默认禁止 via-in-pad）；自研独立复验 `pass`。这条路径**超出官方 `route solve` 的明确能力范围**，是「自研求解器强于官方端点对求解器」的可复现实证。

## 4. 多网与集成验证

- `python3 scripts/solver.py batch --board evidence/phase1/board-case1.json --strategy evidence/phase1/case1-strategy.json --out evidence/solver/batch-case1.json` → `all_pass=True, routed=2/2, rounds=1`；
- 三案例离线模式 `run_case.py --case <案例> --project probe --board cases/<案例>/board.json --solver self` 全部 `ok=true`，各 11 步、3 个求解请求全部通过官方 `route check`；
- `scripts/test_solver.py --out evidence/solver/solver-tests.json`：**32 项断言全通过**（几何单测、无网络焊盘净距、双向复验、双层换孔、多网冲突 rip-up 收敛、4 个负例阻断、批量求解）；
- `scripts/test_pipeline.py --out evidence/phase1/pipeline-tests.json`：**429 项断言全通过**，未回归。

## 5. 真机写回与基线恢复（已完成）

2026-12-27 已在打开的 EDA 中把上述双层换孔路径写回真机并完整恢复基线，详见 `evidence/solver/live/REPORT.md`：5 段 track（含 BOTTOM 层一段）+ 2 个焊盘外过孔全部 `ok=true`，`save → doc reload → track-list` 回读 12 条铜，原生 DRC 仍仅 1 项既有 `Netlist Error`、零新增违规；随后 `unlock → rip-up → 按基线重写 → relock → save → reload`，几何与锁定状态逐条回到基线（7 条线、0 过孔、DRC 1 项）。

## 6. 当前尚未验证的边界（不得超范围宣传）

1. **rip-up 已由受控冲突夹具真实触发并 2 轮收敛**（`evidence/solver/ripup/REPORT.md`：P0 被 P2 抢占唯一通道 → 逆序拆 2 个 P2 网 → P0 优先重排 → 3/3 全通，官方 check 验 P0 路径 pass）；该夹具未做 EDA 真机写回；
3. **不承诺全局最优或通用整板布通率超过官方 `pcb autoroute`**：本求解器定位是「约束感知、确定性、可举证」，对照实验以 P0 约束满足率与人工返工轮次为主指标；
4. 受控阻抗、差分并行、等长蛇形仍属后续阶段，当前不支持。
