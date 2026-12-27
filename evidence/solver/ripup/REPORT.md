# 真实多网冲突轮次触发与 rip-up 收敛举证

> 日期：2026-12-27｜证据目录：`evidence/solver/ripup/`
> 目的：验证自研求解器的多网冲突归因、rip-up 拆除、优先级重排与重解收敛不是纸面逻辑，而是真实计算出的迭代轮次。

## 1. 夹具与边界（诚实说明）

- 底板 `contention-board.json` 取自**真实 PCB1 板快照** `evidence/solver/live/baseline.json`：保留 2 个 AMS1117 器件的 8 个真实焊盘、真实板框 `2000×1500 mil`、真实规则（`clearanceMil=5.98`、`trackWidthMil=10`、`viaDrill=12.01/24.02`），并移除原有 7 条铜线以模拟待布状态。
- 为制造可复现的争用，在 TOP 层 `x=1100` 添加两段 `BLOCK` 实铜（`y=0..687.5`、`812.5..1500`，线宽 100 mil），圆帽之间仅留约 25 mil 净通道——**只允许 1 条 10 mil 走线通过**；BOTTOM 层不受阻挡，P2 网可换层绕行。
- 这是与 `via-demo/blocked-board.json` 同类的**受控冲突压力夹具**，用于验证 rip-up 轮次机制，**不宣称是真实板的布线需求**，也未写回 EDA 真机。
- 策略 `contention-strategy.json` 首轮按次优顺序 `VIN(P2) → VOUT(P2) → GND(P0)` 排列（模拟先来先服务），其中 GND 为 P0 且 `lock_after_write=true`，P0 与 locked 网禁止 rip-up。

## 2. 真实触发的迭代轮次

命令：
```bash
python3 scripts/solver.py batch \
  --board evidence/solver/ripup/contention-board.json \
  --strategy evidence/solver/ripup/contention-strategy.json \
  --out evidence/solver/ripup/batch-contention.json --max-rounds 4
```

原始日志 `batch-contention.json`：

| 轮 | 尝试顺序 | 结果 | 冲突归因 / rip-up |
| --- | --- | --- | --- |
| 1 | REQ-VIN, REQ-VOUT, REQ-GND | VIN、VOUT 通过；**P0 GND 失败**（`max_states_exhausted`） | `suspected_blockers=[REQ-VIN, REQ-VOUT]`；按优先级逆序拆 `REQ-VOUT`（7 个障碍）、`REQ-VIN`（4 个障碍），共 11 个 |
| 2 | REQ-GND, REQ-VIN, REQ-VOUT（P0 优先重排） | **3/3 全通**，收敛 | 无；GND 占唯一通道并锁定，VIN/VOUT 各用 2 个焊盘外过孔换到 BOTTOM 层绕开 |

最终路径：

| 请求 | 网 | 优先级 | 长度（mil） | 折点 | 过孔 | 层 | 锁定 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| REQ-GND | GND | P0 | 1274.558441 | 3 | 0 | TOP | true |
| REQ-VIN | VIN | P2 | 1200.0 | 0 | 2 | TOP→BOTTOM→TOP | false |
| REQ-VOUT | VOUT | P2 | 1216.568542 | 2 | 2 | TOP→BOTTOM→TOP | false |

## 3. 独立复验（不靠自证）

`python3 scripts/check_contention.py --board ... --batch ... --out-dir evidence/solver/ripup` → `independent-check.json`：

- 把三网最终路径**全部叠加到同一板快照**后逐网重新验端点、45°、逐段净距与过孔净距：3/3 `pass`，0 错误，0 非 45° 段；
- 单层零过孔的 GND 路径交官方 `pcb route check`：`status=pass`，退出码 0；同一请求下官方 `pcb route solve` 独立求出的路径长度同为 **1274.558441 mil**，两者几何一致；
- VIN/VOUT 为双层换孔，超出官方 `route check` 兼容范围，故由三网共存独立几何复验举证，不伪造官方 PASS。

## 4. 过程中修掉的真实缺陷

1. **算法缺陷（原 `cmd_batch`）**：rip-up 拆掉所有未锁定网后只重解失败请求，被拆的网不会重入队列，导致永远无法收敛；且缺冲突归因与重复轮次检测。已修为：按优先级逆序拆未锁定 P2/P1 网 → 记录 `suspected_blockers` 与 `removed_obstacles` → 被拆网与失败网一起按 P0 优先重排重解 → 相同轮次签名重复时提前终止并输出 `human_intervention` 清单（不假装成功、不死循环）。
2. **几何漏判（官方 `route check` 抓出）**：`Board._load_pads` 原先只把有网络的焊盘加入障碍，无网络散热焊盘 `U2.4` 未参与净距，导致自研 GND 路径直接穿过它；官方 `route check` 判 `path segment 1 violates clearance`。修复后所有焊盘（含无网络焊盘）均进入障碍集，自研 GND 路径自动改为绕开 U2.4 并与官方路径完全一致。已加 2 项回归单测（`netless_pad:is_obstacle`、`netless_pad:blocks_route`）。

## 5. 自检与证据清单

- `scripts/test_solver.py`：**32 项断言全通过**（新增 7 项：无网络焊盘净距 2 项、rip-up 触发/收敛/归因/共存复验/官方复验 5 项）；
- `scripts/test_pipeline.py`：**429 项断言全通过**，修复无回归；
- 原始证据：`contention-board.json`、`contention-strategy.json`、`batch-contention.json`、`independent-check.json`、`REQ-GND-official-check.json`、`REQ-GND-official-solve.json`、`REQ-GND-official-solve-check.json`、`REQ-*.svg` 与各网预览 SVG。
