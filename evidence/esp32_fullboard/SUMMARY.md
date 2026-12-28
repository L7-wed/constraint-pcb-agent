# ESP32 整板自动布局改进实测报告（2026-12-28）

## 1. 背景与用户反馈

用户在 `SCH-esp32` 工程测试中明确指出上一轮自动布局问题很大：H1、H2 完全可以反转以减少飞线交叉，但优化器没有发现；随后用户把**原作者做的 PCB**（`PCB_New-PCB-copy_2026-12-28`）导入工程作为参考。

本轮针对该反馈做根因修复，并在沙盒 **PCB1**（UUID `bd57b7c051fd49b7`）上完成多轮真机写回、保存、重开复核。作者参考板（UUID `fb5a96d3ef844714`）全程只读，从未写回。

## 2. 根因与修复内容

1. **H1/H2 被锁死在 90° + 纯 HPWL 目标**：
   - 旧 v2 规范 `rotationByRef: {"H1": [90], "H2": [90]}` 直接禁止旋转到反面姿态，且优化目标只看包围盒半周长（HPWL），对飞线交叉几乎没有感知。
   - 修复：放开 `H1/H2` 角度为 `[90, 270]`（`USB1001/U1/H3` 仍按接口方向约束固定角度），引入信号网飞线总长 + 异网交叉惩罚。优化器随后**每次自主选择 H1=270°、H2=270°**（作者板 EDA 中角度为 `-90°`，模 360° 即 `270°`）。
2. **内部飞线口径与官方不一致（本轮关键突破）**：
   - 官方 `layout-lint` 只统计 **46 条信号网络**（非 GND 且跨 ≥2 器件的网络中排除 `3V3`、`+5V`、`UVCC`），且对网络内**每个独立焊盘**（不是同器件同网络均值）求欧氏 MST。
   - 新增 `layoutOptions.padLevelMst: true` 后，离线复算的 `mst_len_mil` / `mst_crossings` 与官方 `ratsnestLenMil` / `crossingCount` 在初始板、旧 v2、作者板、新布局四块板上**逐位相等**（如作者 26,579.42 / 27、旧 v2 43,370.79 / 276、新布局 27,162.45 / 12）。优化目标与官方评分由此对齐。
3. **去耦与保护件指标对齐官方口径**：
   - 官方 `layout-score` 的 `protection = 0.5*decapSubscore + 0.5*protectionSubscore`：去耦预算 100 mil，取电容电源焊盘到**同网络任一 IC 电源焊盘的最近距离**；保护件（F1001）预算 250 mil。
   - `decoupling_distance` / `loop_perimeter` 新增可选 `ic_refs`（候选 IC 列表，取最近值），配合 `pushMoveRate`（推挤非保护邻居的成组移动）与 `topologyInit`（拓扑引导初始落位），把原本卡死在 780 mil 的保险丝 F1001 稳定推到距 USB `UVCC` 焊盘 **184.7 mil**（`protectionSubscore=100`）。
4. **网格与 tidy 口径**：官方 `onGridRatio` 检测的是**器件原点 anchor** 而非 bbox 中心，且嘉立创封装原点与 bbox 中心存在非整数 mil 偏移。新增 `originGridSnap`（`origin_grid_polish`）在原点网格上做严格软代价下降的坐标/旋转精修，`onGridRatio` 达到 0.933（tidy 77.3，远高于作者 54.4）。
5. **USB 板边窗口与线间距 DRC 收敛**：
   - Type-C 外壳通孔焊盘 `USB1001_3/4` 官方 DRC 要求距板框底边 ≥11.8 mil。早期 `C-LAY-001` 允许 `-60` 过深外伸导致 2 条 `Board Outline to TH Pad`（实测 11.6 mil，差 0.2 mil）。
   - 收紧 `C-LAY-001` 窗口为 **`[-40, 20] mil`** 后，所有最终候选 DRC **`Clearance Error = 0`**。
6. **顺带修复的模型一致性缺陷（有单元测试覆盖）**：
   - `legalize` 原先在 `topologyInit: true` 时无视显式传入的暖启动 `positions_start` 重新撒点；现改为显式暖启动时保留初始位置做推开合法化（`allow_topology_init=not positions_start`）。
   - `move_is_legal` 原先漏查 `_bbox_inside_outline`，且 `outline_bbox`（含 5 mil 线宽外扩）与多边形边界之间存在缝隙带判定漏洞，导致极个别冷启动候选末尾出现 `outside_outline` 残留。现已统一以 `outline_bbox` 为基准并接入 `move_is_legal`，新增随机/边界回归测试保证一致性。

## 3. 真机官方工具实测对比（PCB1 写回 → `pcb save` → `doc reload` 后测量）

| 方案 | 官方 overall | verdict | partition | protection | tidy | compact | routable | edge-io | clearance | 官方交叉数 | 官方飞线总长 (mil) | H1 / H2 | 重叠 / 出界 | DRC Clearance Error |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 初始导入（未优化） | 57.4 | fair | — | — | — | — | — | — | — | 390 | 63,110.08 | 90° / 90° | 初始散乱 | — |
| 旧版自动布局 v2（锁 H1/H2=90°） | 71.0 | — | 40 | 84.4 | 38.9 | 100 | 29.7 | — | — | 276 | 43,370.79 | 90° / 90° | — | 0 |
| 单次冷启动（seed 559，仓库 `constraints.json` 直接 CLI 可复现） | 84.6 | good | 40 | 89.0 | 79.7 | 100 | 82.8 | 100 | 100 | 29 | **25,254.16** | **270° / 270°** | 0 / 0 | **0** |
| **三阶段精修最终版（PCB1 当前状态）** | **96.0** | **excellent** | **100** | **89.1** | **77.3** | **100** | **94.2** | **100** | **100** | **12** | 27,162.45 | **270° / 270°** | **0 / 0** | **0** |
| 原作者参考板（只读导入，已布线） | 81.7 | good | 40 | 78.6 | 54.4 | 100 | 83.4 | 100 | 100 | 27 | 26,579.42 | 270° / 270°（EDA 显示 -90°） | 已布线板 | 见说明① |

> ① 作者参考板已完成布线，DRC 口径与未布线板不同，故不对其 DRC 违规数做横向比较；其余维度均为同一官方 `layout-score` / `layout-lint` 工具输出。
>
> ② 最终版 `tidy=77.3` 为执行官方 `silk-align --side top` 后的保存重开值（`silkscreenFlipped` 从 25 降为 0，`pcb check` 总 warnings 从 57 降为 34）；未做 `silk-align` 前 `layout-score` 同样为 **96.0**（tidy 78.1、routable 94.2），原始 JSON 已一并保留（`layout-score-before-silk-align.json`）。

### 对比图

见 `layout_comparison_4panel.png`（四联图：初始导入 / 旧版 v2 / 作者参考板 / PCB1 新布局，彩色细线为按官方口径计算的 46 信号网焊盘级 MST 飞线）。

## 4. 电源链与物理约束核验

- H1=270°、H2=270°（与作者选择一致）；U1=0°、USB1001=0°、H3=0°。
- F1001 → USB1001（`UVCC`）焊盘间距：**184.7 mil**（官方保护预算 250 mil，余量充足）。
- 保险丝 F1001 → LDO U1002（`+5V`）焊盘间距：**234.7 mil**（电源链路紧凑）。
- C1 → U1（`3V3`）最近焊盘间距：**115.8 mil**。诚实说明：官方去耦预算为 100 mil，但在 15 mil 器件 bbox 间距约束下，C1 紧贴 U1 电源脚的几何下限实测约 **114~116 mil**（作者板实测同为 115.6 mil 并被官方标记 `decap-too-far`）。因此最终 `decapSubscore=78.1`（3 个电容略超 100 mil），未通过把电容摆到别的同名网络 IC 旁边去「钻最近 IC 口径空子」的方式刷分。

## 5. 复现方式与诚实边界

### 5.1 单次冷启动（开箱即用）

仓库 `cases/case_esp32_fullboard/constraints.json` 的 `layoutOptions` 已设为单次冷启动可复现配置（`seed=559, saStartTemp=2000, saEndTemp=0.5, crossingPenalty=2000, mstWeight=1.2, iterations=80000`）：

```bash
python3 scripts/validate_spec.py --spec cases/case_esp32_fullboard/constraints.json
python3 scripts/layout_opt.py \
  --board output/esp32/v3_pcb1/cleaned-board.json \
  --spec cases/case_esp32_fullboard/constraints.json \
  --out-dir out/esp32-cold
```

本机实测 CLI 输出 `mst_len_mil=25253.701`、`mst_crossings=29`、`hard_violations=0`，与真机测得 **84.6（good）** 的候选逐位一致（位置最大误差 `0.0 mil`）。

### 5.2 96.0 最终版的三阶段精修来源（如实说明，非单次冷启动）

最终 96.0 布局不是一次冷启动直接跑出的，而是三次模拟退火接力精修（每阶段规范与输入/输出 `placement.json` 均保存在 `refinement-stages/`）：

1. 阶段 1：冷启动 `saStartTemp=2000, crossingPenalty=800, seed=555, iterations=80000`，`topologyInit=true`（当时 `C-LAY-001` 窗口为 `[-60,20]`），产物 `stage1-placement.json`（真机曾测 93.7，但有 2 条 USB 板边 DRC）。
2. 阶段 2：把 `C-LAY-001` 窗口收紧为 `[-40,20]`，以阶段 1 结果为 `positions_start/angles_start` 暖启动 `saStartTemp=400, crossingPenalty=1500, seed=605, iterations=50000`，产物 `stage2-placement.json`（真机 95.6）。
3. 阶段 3：以阶段 2 结果为暖启动 `saStartTemp=150, saEndTemp=0.2, crossingPenalty=2000, mstWeight=1.5, seed=707, iterations=40000`，产物 `stage3-placement.json`（即最终 96.0 布局）。
4. 写回 PCB1 保存重开后执行一次官方 `pcb silk-align --side top`（仅调整位号丝印，不移动器件）并再次保存重开。

注意：阶段 1~3 执行时 `move_is_legal` 尚未加入 `_bbox_inside_outline` 检查；加入后已用最终 `hard_violations` 重新校验 `stage3-placement.json` 为 `[]`（零硬违规），并通过官方 `layout-lint`（0 overlap / 0 off-board）与 `drc`（0 Clearance Error）验证。

### 5.3 未布线状态与已知限制（不回避）

- 最终交付给用户查看的 PCB1 是**干净的未布线布局状态**：`pcb drc` 剩余 `Connection Error: 168`（未布线预期）与 `Netlist Error: 1`（前期用 `add-component` 直接加器件导致的封装元数据差异，属工程夹具局限），**线间距/短路类 `Clearance Error` 为 0**。
- `pcb check` 剩余 warnings 34 条（主要为 `silkOverPad: 25`、铺铜/基准点类提示），`errors: 0`，`silkscreenFlipped: 0`。
- 飞线总长 27,162.45 mil 比作者板 26,579.42 mil 略长约 **2.2%**（但交叉数 12 远低于作者 27；单次冷启动版本飞线长 25,254.16 mil 则短于作者，只是 partition=40 拉低总分）。
- 整板原生 `autoroute` 在该 `add-component` 拼装的实验板上 358 s 超时未完成；单网 `autoroute --net IO23` 实测约 479 ms 可行。自动布线闭环（按网分批原生布线或自研 `solver.py` + 过孔 + GND 铺铜）作为后续阶段继续推进，本轮不强行在未布线板上留下半成品走线。
