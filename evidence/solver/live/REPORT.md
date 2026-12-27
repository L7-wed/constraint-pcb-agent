# 自研双层换孔路径 · EDA 真机写回与基线恢复举证

> 日期：2026-12-27｜环境：easyeda CLI v1.16.0 + 已打开 PCB1 的嘉立创 EDA 专业版
> 目的：把 `evidence/solver/via-demo/` 中「超出官方 `pcb route solve` 能力」的双层换孔路径真正写回工程，验证 typed action 写 track/via、保存、重载回读与原生 DRC，随后完整恢复基线，不留下实验痕迹。

## 1. 写回前基线

| 项 | 值 | 证据 |
| --- | --- | --- |
| 铜线 | 7 条（VOUT 3 / GND 3 / VIN 1），其中 GND/VOUT 全部 `locked=true` | `baseline.json` |
| 过孔 | 0 | `baseline.json` |
| 原生 DRC | `total=1`，仅 1 项既有 `Netlist Error`（夹具直接在 PCB 加器件、未同步原理图，属已知局限） | `baseline-drc.json` |
| `semanticSha256` | `d1dfde6353faab7fe232f1c2c0019c1728fbc7e7b285510f11c551087b91aebf` | `baseline.json` |

## 2. 写回执行

命令（双层换孔路径必须带 `--detail`，`--no-lock` 保证后续可按网 rip-up 恢复）：

```bash
python3 scripts/apply_plan.py \
  --plan evidence/solver/via-demo/self-via-GND.json \
  --detail evidence/solver/via-demo/self-via-GND.detail.json \
  --hole 12 --diameter 24 \
  --project <工程UUID> --doc PCB1 \
  --from U1.2 --to U2.2 --no-lock \
  --out evidence/solver/live/apply-via-summary.json
```

结果（原始逐条命令与返回见 `apply-via-summary.json`）：

- 5 段 track 全部 `ok=true, exit_code=0`：TOP 层 4 段（含 2 段 45° 引出）+ BOTTOM 层 1 段（`(581.9,850.6) → (1651.9,850.6)`，10 mil）；
- 2 个 via 全部 `ok=true, exit_code=0`：`(581.9,850.6)`、`(1651.9,850.6)`，孔径 12 mil / 外径 24 mil（板规则 `viaDrillMil=12.01`、`viaDiameterMil=24.02`，差值为 0.01/0.02 mil，原生 DRC 未报违规）；两孔均在 SMD 焊盘外（无 via-in-pad）；
- `save → doc reload → track-list` 全部 `ok=true`，`track-list` 回读 `count=12`；
- fresh `pcb dump --include-copper` 导出 `after-via.json`：新增 5 段铜 + 2 个过孔，原 7 条锁定铜保留（EDA 自动在 `(526.9,850.6)` 对一条 45° 锁定铜做了共线 T 节点拆分，几何等价）。

**原生 DRC 未劣化**：写回后 `total=1`，仍仅 1 项既有 `Netlist Error`，零新增短路、间距、过孔或断线违规（`after-via-drc.json`）。

> 说明：多层路径下 `apply_plan.py` 主动跳过 `pcb net-path` 并标注原因——原生 `net-path` 只证明单层连通， multilayer 由 `save → doc reload → fresh dump → 原生 DRC → 自研独立几何复验` 组合举证，不伪造单层 PASS。

## 3. 基线恢复

清理步骤（真实执行，未使用编辑器撤销）：

1. `pcb track-lock --net GND --unlock`
2. `pcb rip-up --net GND`（删除本次新增的 5 段铜与 2 个过孔）
3. 按 `baseline.json` 精确重写 3 段 GND 铜（10 mil、TOP 层、端点逐一相同）
4. `pcb track-lock --net GND`
5. `pcb save → doc reload → pcb dump`

恢复结果（`restored-exact.json`、`restored-exact-drc.json`）：

- 铜线 **7 条**、过孔 **0 个**；
- 与基线逐条比对 `(net, layer, startX, startY, endX, endY, lineWidth, locked)` **全部一致**；
- 原生 DRC `total=1`，仍仅 1 项既有 `Netlist Error`。

诚实备注：重写使 `primitiveId` 重新生成，故 `semanticSha256` 由 `d1dfde63…` 变为 `3200f946…`；几何、网络、层、线宽与锁定状态均与基线等价，电气与 DRC 无差异。

## 4. 结论

自研双层换孔求解器产出的路径**可以在真实 EDA 工程中完整写回并持久化**，且原生 DRC 零新增违规；此前标记为「尚未验证」的边界已消除。至此 `evidence/solver/` 的证据链闭环：单层与官方双向独立复验 → 超出官方能力的双层换孔实证 → 真机写回 → 基线恢复。
