# 约束驱动的 PCB 自动布局与布线 Agent

[![CI](https://github.com/L7-wed/constraint-pcb-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/L7-wed/constraint-pcb-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20stdlib-blue.svg)](.github/workflows/ci.yml)

面向嘉立创 EDA 专业版：给定原理图/网表 + 板框尺寸 + 固定插孔位置等要求，**先做可行性评估，再自动（或辅助）完成布局与布线**，用官方 DRC 与量化指标闭环验收（AI Agent 赛道 / Agent Skill + Workflow）。

## 解决什么问题

把「需求输入 → 可行性评估 → 工程师先验推断 → 分级规范表 → 布局/布线 → 阻抗与等长后处理 → 官方验收」串成**可编译、可执行、可举证**的工程闭环：

- **可行性评估 Gate**（`scripts/feasibility_gate.py`）：布局前量化判定板框面积、器件封装可放入性、指定孔位与板边硬约束冲突、布线层数估算、阻抗叠构可达性；不可行时明确给出「需扩板 / 需改孔位 / 需加层 / 需改叠构」结论，而不是硬跑翻车。
- **工程师先验推断**（`scripts/infer_placement_priors.py`）：从真实焊盘网表自动还原去耦电容贴身、LED 限流/按键上拉/接口 ESD 元件组与功能模块分区，对应「先模块化设计后调整」。
- **AI 策略层**只做顺序、拓扑、冲突仲裁与失败重排，不让大模型直接输出毫米级坐标；
- **布局优化与确定性求解**（`scripts/layout_opt.py`、`scripts/solver.py`）：模拟退火 + 硬约束合法化、自研布线求解器，兼容官方 `pcb route check` 独立复验；
- **官方引擎与规则闭环**：`easyeda CLI` 负责阻抗规则写入、原生多层自动布线、蛇形等长补偿与官方 DRC 回读。实测 50/50 网络布通、Connection/Clearance/Differential Pair Error 全 0，详见 `evidence/` 与实验报告。

规范表每条约束带来源、量化值、优先级、可执行层级、置信度与验证命令；所有结论附原始 JSON 日志，不以预设结果代替实际运行。

## 安装步骤

1. 安装并打开最新版嘉立创 EDA 专业版（保持窗口在前台，打开一个含 PCB 页的工程）。
2. 确认 easyeda CLI：`easyeda --version` 返回 `v1.16.0` 或更高版本。
3. 启动 daemon 并确认连接：`easyeda daemon start`，再运行 `easyeda health`，确认 `status=found`、`connectorVersionOk=true`、capabilities 含 `pcb.v1`。
4. 本仓库仅依赖 Python 3 标准库，无需 pip 安装；把本目录作为 Agent Skill 挂载到 Agent 工作区即可。
5. 离线复现（无需 EDA 窗口）只需 Python 3 + easyeda CLI 可执行文件，因为自研 `scripts/solver.py` 与 `pcb route solve / route check` 均为离线命令，输入是真实板快照 JSON。

## 运行命令

### A. 一键运行案例（推荐，赛事运行命令）

```bash
# 离线复现：使用仓库内的真实板快照，不需要打开 EDA 窗口
python3 scripts/run_case.py --case case1_mcu_min \
  --project <工程UUID> --board cases/case1_mcu_min/board.json

# 在线实测：实时从当前工程导出板快照（需 EDA 窗口打开 PCB 页）
python3 scripts/run_case.py --case case1_mcu_min \
  --project <工程UUID> --doc PCB1

# 在线实测 + 真实写回工程（演示视频用；不可与 --board 同时用）
python3 scripts/run_case.py --case case1_mcu_min \
  --project <工程UUID> --doc PCB1 --execute
```

`run_case.py` 串联：规范表硬门禁 → 规则编译与 dry-run 预检 → 板快照 → AI 策略调度 → 逐网求解与独立复验 →（可选）写回 → DRC → 逐条举证聚合，产出 `evidence/<case>/run-report.json`。

### B. 分步命令（便于逐段验证）

```bash
# 规范表硬门禁（低置信度 / 模糊词 / 来源缺失 / 重复 ID / 非法命令一律阻断）
python3 scripts/validate_spec.py --spec cases/case1_mcu_min/constraints.json \
  --out cases/case1_mcu_min/validation.json

# A 类约束 → CLI 规则注入计划（默认只出 dry-run，绝不从中文猜参数）
python3 scripts/compile_plan.py --spec cases/case1_mcu_min/constraints.json \
  --out cases/case1_mcu_min/compile-plan.json --project <工程UUID> --doc PCB1 \
  --execute-dry-run

# 按编译计划写入规则，并做 save → reload → 严格逐字段回读举证
python3 scripts/apply_rules.py --plan cases/case1_mcu_min/compile-plan.json \
  --project <工程UUID> --doc PCB1 --out evidence/phase1/case1-apply.json --execute

# AI 策略调度（只出顺序/拓扑/请求序列，不出坐标）
python3 scripts/strategy.py --spec cases/case1_mcu_min/constraints.json \
  --board evidence/phase1/board-case1.json \
  --out evidence/phase1/case1-strategy.json \
  --emit-requests evidence/phase1/requests

# 自研求解器（单层零过孔，输出兼容官方 check）
python3 scripts/solver.py solve --board evidence/phase1/board-case1.json \
  --from evidence/phase1/requests/REQ-001.json --out evidence/solver/solver-GND.json
easyeda pcb route check --board evidence/phase1/board-case1.json \
  --from evidence/phase1/requests/REQ-001.json --plan evidence/solver/solver-GND.json \
  --out evidence/solver/official-check-GND.json
# 自研双层换孔（官方 route solve 不支持，能力边界实证见 evidence/solver/REPORT.md）
python3 scripts/solver.py solve --board evidence/solver/via-demo/blocked-board.json \
  --from evidence/phase1/requests/REQ-001.json --out evidence/solver/via-demo/self-via-GND.json --allow-vias
# 官方基线对照与双向独立复验（完整报告见 evidence/solver/REPORT.md）
python3 scripts/compare_solver.py \
  --board evidence/phase1/board-case1.json \
  --requests evidence/phase1/requests/REQ-001.json evidence/phase1/requests/REQ-002.json \
  --out-dir evidence/solver/comparison

# 逐条约束举证聚合
python3 scripts/verify_evidence.py --spec cases/case1_mcu_min/constraints.json \
  --plan cases/case1_mcu_min/compile-plan.json \
  --apply evidence/phase1/case1-apply.json \
  --drc-before evidence/phase1/case1-drc.json \
  --drc-after evidence/phase1/case1-drc-final.json \
  --net-path evidence/phase1/apply-GND.json \
  --net-path evidence/phase1/apply-VIN.json \
  --out evidence/phase1/case1-verification.json

# 规则库完整性与索引生成（127 条 / 7 域）
python3 scripts/check_rules.py --write-index

# 离线自检：流水线 440 + 求解器 34 + 布局 73 + 先验 30 + 可行性 50 + epcb2 解析 21 + 跨板泛化 16 + 沙盒构造 18 + 固定避让提取 19 + 飞线质量 14 + 两阶段布局 9 = 724 项
python3 scripts/test_pipeline.py --out evidence/phase1/pipeline-tests.json
python3 scripts/test_solver.py --out evidence/solver/solver-tests.json
python3 scripts/test_layout.py --out evidence/layout/layout-tests.json
python3 scripts/test_placement_priors.py --out evidence/placement-priors/priors-tests.json
python3 scripts/test_feasibility_gate.py --out evidence/feasibility/feasibility-tests.json
python3 scripts/test_epcb2_reader.py --out evidence/cross-board/epcb2-reader-tests.json
python3 scripts/test_cross_board.py --out evidence/cross-board/cross-board-tests.json
python3 scripts/test_eprj3_sandbox.py --out evidence/cross-board/eprj3-sandbox-tests.json

# 布局前可行性评估（可传用户要求：板框尺寸 / 固定孔位 / 层数上限 / 阻抗目标）
python3 scripts/feasibility_gate.py \
  --board evidence/placement-priors/esp32-netlist.json \
  --constraints cases/case_esp32_fullboard/constraints.json \
  --out out/feasibility.json

# 从真实 pcb dump 网表自动推断元件组与功能模块（无需人工逐条手写 proximity/decoupling）
python3 scripts/infer_placement_priors.py \
  --board evidence/placement-priors/esp32-netlist.json \
  --out out/placement-priors.json
```

以上离线自检与 5 个案例规范表硬门禁（`validate_spec.py`）已由 GitHub Actions CI（`.github/workflows/ci.yml`）在 Python 3.10–3.13 矩阵上自动运行，并附带开源许可证与版权/隐私文件红线检查（禁止 PDF/EPUB/工程归档/交接日志入库），无需嘉立创 EDA 客户端或 `easyeda` 可执行文件即可复现全部 724 项断言。

```bash

# layout 布局最小验证（离线优化 → placement.json / placement.svg / 逐条约束报告）
python3 scripts/validate_spec.py --spec cases/case_b4_layout/constraints.json
python3 scripts/layout_opt.py --board evidence/layout/board-copy-initial.json \
  --spec cases/case_b4_layout/constraints.json --out-dir out/layout-self --stem placement
# 真机写回（仅在实验副本工程上执行；写前实时拒绝移动 locked=true 器件，exit 2）
python3 scripts/apply_layout.py --mode apply --placement out/layout-self/placement.json \
  --project <实验副本UUID> --doc PCB1 --out-dir out/layout-apply
```

## 测试案例与预期结果

三个案例复用第 0 阶段的**真实双层测试夹具**（`pcb dump --include-copper` 导出的板快照，2000×1500 mil、2 个 AMS1117-3.3 真实器件、VIN/VOUT/GND 三网），叠加不同的规范表，验证跨场景的约束覆盖能力。

| 案例 | 输入 | 运行命令 | 实测预期结果 |
| --- | --- | --- | --- |
| 案例 1：MCU 最小系统板 `cases/case1_mcu_min/` | `constraints.json`（8 条：A3/B4/C1，P0=6）、`board.json` | `python3 scripts/run_case.py --case case1_mcu_min --project <UUID> --board cases/case1_mcu_min/board.json` | `ok=true`；编译 3 条 A 类命令（track / via / clearance）；3 个求解请求全部 `route solve` + `route check` 退出码 0；`no_coordinate_leak=true`；11 步执行记录写入 `evidence/case1_mcu_min/run-report.json` |
| 案例 2：DC-DC 电源 + 传感器接口 `cases/case2_dcdc_sensor/` | `constraints.json`（11 条：A4/B5/C2）、`board.json` | `python3 scripts/run_case.py --case case2_dcdc_sensor --project <UUID> --board cases/case2_dcdc_sensor/board.json` | `ok=true`；编译 4 条（含 `net-class create`，其无 `--dry-run`，如实改用 `--help` 能力探测）；3 个求解请求全部通过；报告含依赖型 dry-run 的如实标注 |
| 案例 3：智能车摄像头主控板 `cases/case3_smartcar_camera/` | `constraints.json`（12 条：A5/B5/C2）、`board.json` | `python3 scripts/run_case.py --case case3_smartcar_camera --project <UUID> --board cases/case3_smartcar_camera/board.json` | `ok=true`；编译 5 条（含 `config bind`，其 dry-run 依赖前序类创建，如实标注为 `dependent-dry-run`）；3 个求解请求全部通过 |

**案例 1 在线实测完整闭环**（`--execute` 档，证据在 `evidence/phase1/`）：

| 指标 | 实测结果 |
| --- | --- |
| A 类规则注入 | 3 条命令 `ok=true`、`verified` 非 false；严格回读仅 1 个预期字段变化（`0.10199878 → 0.127 mm`），无未声明改动 |
| 求解与复验 | GND/VIN 两条请求 `route solve`=pass、`route check`=pass，board/request/plan 三方 SHA256 绑定 |
| 写回与连通 | `net-path` 对 GND（U1.3→U2.3）与 VIN（U1.1→U2.1）均 PASS |
| DRC 收敛 | 写回前 5 项违规（4× Connection Error + 1× Netlist Error）→ 写回后 1 项（仅 Netlist Error），**4 个断连违规全部消除** |
| 逐条举证 | 8 条约束：3 `machine_verified`、4 `machine_measured`、1 `human_review_required`、0 `evidence_missing`；P0 机器证据率 83.33% |
| 离线自检 | 440 项流水线 + 34 项求解器 + 73 项布局优化 + 30 项工程师先验 + 50 项可行性评估 + 21 项原生 `.epcb2` 解析 + 16 项跨板泛化 + 18 项隔离沙盒构造 + 19 项固定避让提取 + 14 项飞线质量 + 9 项两阶段布局 = **724 项断言**全通过，含负例阻断测试 |
| 跨板实战验证 | 纯离线解析 13 块真实产品板（2724 器件 / 12682 焊盘 / 2285 网），推断 103 个去耦组、1075 条贴身对、121 个功能模块；贴身对实测中位距离 **195.9 mil** vs 同板随机基线 **949.3 mil**（4.84×）；可行性 Gate 11/13 判可自动布局，X86 主板正确判「需加层」 |

## 布局前可行性评估 Gate（`scripts/feasibility_gate.py`）

输入 `pcb dump` / 网表快照 + 可选用户要求 JSON（`board_width_mil`/`board_height_mil`、`fixed_holes`、`locked_refs`、`layers_max`、`min_gap_mil`、`clearance_mil`、`track_width_mil`、`impedance_targets`、`edge_constraints`），纯离线输出 `verdict` 与逐项量化证据：

| 检查项 | 判定内容 |
| --- | --- |
| `outline_valid` / `component_fit` / `component_area_density` | 板框合法性、每个器件 0°/90° 是否放得下（含板边裕量）、元件包围盒占用率（>55% 提醒，>75% 阻断） |
| `fixed_hole_edge_clearance` / `fixed_hole_spacing` / `fixed_hole_vs_locked_parts` | 指定插孔到板边铜皮距离、孔间净距、与锁定器件冲突 |
| `edge_constraint_window` | `board_edge` 硬约束窗口与板内可达区间是否有交集（支持连接器允许悬出板边的负距离窗口） |
| `routing_capacity` | 按每网欧氏 MST 总长 × 走线节距与可用铜面积 × 利用率（0.22）估算所需信号层数；**明确为保守启发式，最终以自动布线器实测为准** |
| `impedance_reachability` | 对照嘉立创官方 SI9000 在线反算实测真值表（3313 50Ω=14.37mil、7628 50Ω=39.67mil、7628 共面 50Ω=17.83mil、3313 差分 90Ω=9.16mil、7628 差分共面 90Ω=18.20mil）；未实测组合如实标记需在线 SI9000 反算 |

`verdict` 分为 `feasible` / `feasible_with_warnings` / `needs_more_layers` / `need_hole_or_outline_change` / `need_smaller_parts` / `need_stackup_or_coplanar_change` / `infeasible`，并附整改建议；`--strict` 在不可自动布局时返回退出码 2，便于编排流水线截断。

模型校准：在 37 器件 ESP32 真板（1968.5×1968.5 mil、180 焊盘、33 信号网）上判为 `feasible_with_warnings`（仅 59.2% 占用率提醒），估算 1 层信号 / 2 层可用；该板后续原生 `autoroute` 实测 50/50 网络布通、Connection Error=0，与评估结论一致。

## 13 块真实产品板跨板验证（不是合成样例）

官方 `blocks` 库给出了 38 个电路块的连接拓扑（其中 12 个 verified 来自真实开源板），但**不含布局坐标与布局质量证据**。为把先验从「一块 ESP32 板」推广到真实产品，`scripts/epcb2_reader.py` 实现了嘉立创原生 `.epcb2` 纯文本记录流的**离线只读解析**（`COMPONENT → ATTR(Designator/Footprint/Device) → FOOTPRINT.PAD → PAD_NET`，支持 v3/v4 两种记录形态、矩形与分段 L/ARC 板框），无需启动 EDA 客户端即可把完整工程还原为规范化网表。

在 6 个完整下载项目、13 块真实产品板（合计 **2724 器件 / 12682 焊盘 / 2285 网**，含 X86 主板 1066 器件/1103 网、RK3576 开发板 947 器件/667 网、USB 电源监测、三版 RF 对讲机、COM 集线器、隔离 485/UART、CAN 车载终端）上实测：

| 维度 | 结果 |
| --- | --- |
| 先验推断泛化 | 103 个去耦组、1075 条贴身元件对、121 个功能模块，13/13 板全部无异常 |
| 真实布局反证 | 贴身对实测焊盘距离中位 **195.9 mil**，同板随机元件对基线 **949.3 mil**（近 5 倍）；LED 限流电阻 86.9 mil（80% ≤200）、ESD/滤波电容 87.3 mil（70.3% ≤200）、上拉/串联电阻 148.4 mil（55.8% ≤200） |
| 分层校准 | 数据表明「接口信号贴身」（307.3 mil）与「接口保护/分压」（426.4 mil）属**模块级关联**而非物理贴身，不可与去耦/限流同等施加 ≤200 mil 硬约束——该阈值分层由真实板数据反哺，而非照搬书本 |
| 可行性 Gate | 11/13 判可自动布局；X86 主板（1103 网 / 2 层）正确判 `needs_more_layers`；RK3576 高密度板暴露了 MST 面积启发式在超高密度多层板上的保守性偏差，已如实标注为筛查估计 |

脱敏与版权边界：仓储只保留中性命名的轻量网表夹具 `evidence/cross-board/boards/board_00..12.json`（约 1.8 MB，仅含位号/器件值/焊盘坐标与网络/板框），**不入库原始 `.epcb2`/`.epro2` 工程包、作者信息或第三方文档**；项目名在 `summary.json` 中统一映射为 `proj_00..proj_05`。

> 剩余 1 项 Netlist Error 来自测试夹具直接在 PCB 上加器件、未同步原理图，属夹具局限，如实保留不做掩盖。

### 零侵入隔离沙盒：`scripts/eprj3_sandbox.py`

当用户提供的是本地完整下载的 `.eprj3` 工程目录（含 `pcb/*.epcb2`、`sch/*/*.esch2`、`.ecfg`）时，本工具以**只读**方式把记录流重打包为带全新 UUID 的 `.epro2` 归档，再交给官方 `easyeda project import` 生成独立副本工程；原工程全程不打开、不修改，输出前自动校验源目录 SHA-256 集合零变化。已在 COM 集线器 174 器件/146 网真板验证：导入后 `pcb dump` 完整回读 174 器件 / 539 焊盘 / 146 网，具备全部封装、板框与 DRC 规则，可直接用于自动布局/布线/DRC 闭环。

```bash
python3 scripts/eprj3_sandbox.py \
  --project-dir "<下载的 .eprj3 工程目录>" --out sandbox.epro2 --name case_sandbox
easyeda project import --window <windowId> --file sandbox.epro2 --name case_sandbox
```

### 固定槽孔与固定铜皮避让：`scripts/extract_keepouts.py`

COM 集线器真板闭环暴露出一个只靠「焊盘 + 板框」建模看不到的工程现实：板上的机械槽孔（`.epcb2` `layerId=12` 的 `CIRCLE`/`R` 填充）和既有网络绑定铜皮（`layerId=1/2` 且 `netName` 非空的 `FILL`）都是固定几何。自动布局器若不知道它们的存在，会把器件挪到槽孔或异网铜皮上，产生布线阶段无法修复的 `SMD Pad to Slot Region` / `Fill Region to SMD Pad` 净距错误。本模块只读解析这些图元，输出归一化 `slots` / `fixed_copper` 避让清单，并提供 `check_keepouts(components, keepouts, clearance_mil)` 做布局后净距核验；纯标准库、19 项合成夹具断言。

```bash
python3 scripts/extract_keepouts.py --epcb2 "<只读原板>.epcb2" --board board_dump.json --out keepouts.json
```

### 飞线交叉与密集扇出诊断：`scripts/wiring_heatmap.py`

针对「布局后飞线交叉混乱」的反馈，本模块提供**多指标飞线质量度量 + 可视化热区**，回答「乱在哪里、谁造成的」：

- `layout_core._wiring_quality()` 输出四类指标：**严格穿越交叉数**（`_seg_proper_cross`，线段真相交）、**近邻接触数**（`_seg_near_touch`，`gap` 内贴边/相切未真穿的杂乱飞线）、**扇出方向熵**（`_fanout_entropy`，同器件飞线方向发散度）与**模块簇引力**（`clusters` 内器件到簇质心距离）。`evaluate(include_wiring=True)` 惰性计算，仅在最终输出时触发，不拖慢 SA 每步。
- `layoutOptions.clusters` 支持从 `infer_placement_priors` 的去耦组 + 贴身对 + 二级锚定派生「功能簇」，作为簇引力软约束把 MCU+去耦+上拉电阻+按键聚成功能岛。
- `scripts/wiring_heatmap.py` 读 `placement.json` 的 `wiring.cross_points` / `wiring.dense_fanout_refs`，叠加器件轮廓与板框输出 SVG 热区图（红点=交叉位置、橙→红=密集扇出器件），定位交叉热点。

**实测结论（COMHUB_V5 174 器件 / 2 层，2026-12-30）**：交叉高度集中在少数高扇出器件（U2/U1/TFT1/U13 占 ~90%）；单纯调 `crossingPenalty` 权重或对热点器件做 8 方向×4 旋转定向微调均无法再降交叉（217→231、贪心消除 0 处可降），说明交叉数已接近网络互连拓扑下界。故**飞线交叉的治本是「模块紧凑聚类」而非全局交叉惩罚**，剩余交叉多由信号互连关系决定，属正常；扇出方向熵经随机对照验证无法区分好坏布局，已弃用为优化目标、仅保留诊断。

### 两阶段布局：先聚类聚拢、后 SA 精修（`layoutOptions.twoStage`）

针对「布局时飞线交叉混乱」的治本方案——**让 SA 从一个「功能簇已聚拢」的起点出发**，而非从散乱初始位置硬搜：

- `layoutOptions.twoStage: true` 时，`layout_opt.optimize()` 先调 `_cluster_seed()`（阶段一）：把 `layoutOptions.clusters` 内每个功能簇的器件从 `initial_centers` 向簇质心（簇内可动件初始中心均值）轻拉聚拢，落点经 `box_bounds` 投影与 `move_is_legal` 合法性校验，仅采纳合法位移，其余器件保持原位；随后把该聚拢解作为 `positions_start` 交给既有 SA（阶段二）精修。
- **关键设计取舍**：不重新发明全局摆岛（真实板有 keepout / 机械槽 / 硬 `board_edge` 锚点，纯构造式摆岛极易把器件甩出板外或卡死——COMHUB_V5 实测 `_constructive_place` 在该板即失败）；簇质心取簇内器件初始中心均值，天然在板内、反映真实功能分布，聚拢只做「原地向心收敛」，由 SA 承担簇间摆开与线长优化。
- **验证**：`scripts/test_two_stage.py` 9 项断言（无簇退化、簇内聚拢收缩、簇内器件全部落板内、种子硬可行、`twoStage`/`cluster_seed_ok` 标记、单件+多件簇混用、两阶段收敛硬可行）。`optimize()` 返回的 `stats` 新增 `two_stage` 与 `cluster_seed_ok` 字段，供回归确认阶段一确实生效。

```bash
python3 scripts/wiring_heatmap.py --placement placement.json --board board_dump.json --out wiring_heatmap.svg
```

## B4 子集约束驱动自动布局最小验证（2026-12-28 实测）

- **规范表扩展**：约束条目新增 `kind: "layout"` 与 `layout` 对象（6 类：`decoupling_distance` / `loop_perimeter` / `board_edge` / `min_spacing` / `proximity_distance` / `keepout_zone`），仅允许 B/C 层、禁止 `eda_action`，字段与阈值合法性由 `validate_spec.py` 与 `constraint_spec.schema.json` 双重约束。其中 `board_edge` 支持 `min_distance_mil >= -100`（插接外壳微凸出板框平齐），`proximity_distance` 量化保险丝/ESD 到被保护端口的距离，`keepout_zone` 建模插拔通道等锚定跟随式禁布矩形。
- **工程师布局先验自动推断（`scripts/infer_placement_priors.py`）**：规则库只回答「怎么算、底线是什么」，本模块从 `pcb dump` 的真实焊盘网表自动推断「老工程师会怎么分组」——去耦电容↔同电源网 IC 绑定、LED 限流电阻/按键上拉/接口 ESD 电容贴身组、按键上拉到主控引脚的二级锚定、连接器↔保险丝输入保护链、电源链，以及按专属信号网聚类的功能模块（对应「先模块化设计后调整」），并直接生成 `decoupling_distance` / `proximity_distance` / `keepout_zone` 约束草案。以人工手写 29 条 ESP32 布局约束为金标准，**19/19 经验类约束 100% 复现、25/25 含接口锚点识别 100% 复现**，且额外发现 3 条人工遗漏的贴身先验（USB CC 脚 ESD 电容、CH340 自动下载三极管基极电阻）；推断结果与器件具体坐标解耦，是布局前即可获得的设计先验。主控精确板边窗口与机械方位仍如实保留为人工决策。
- **离线优化器**：`scripts/layout_opt.py`（纯标准库，60k 迭代在 37 器件整板约 5 s）在 `pcb dump` 快照上做硬约束合法化（锁定/非子集器件位置与角度不动、板框与 bbox 净距、硬板边窗口、硬禁布区清空）+ 模拟退火软约束搜索（支持 90° 整数倍旋转 `rotationAngles`/`rotationByRef`/`fixedRotationRefs` 与非 GND 网络 HPWL 线长目标），输出 `placement.json`（bbox 中心平移+旋转语义）、`placement.svg` 预览与逐条满足报告。
- **安全与写回**：实验前用 `project export-source` 备份 `.epro2`（已 `.gitignore` 排除）并导入**独立副本工程**执行全部在线基线与写回，原 B4 工程实验后只读复核 60/60 器件与 820 走线零变化；`apply_layout.py` 分步 `modify --center` → `pcb lock` → `save` → `doc reload`，写前实时检查 `locked=true` 拒绝移动，写后回读位置并跑 `layout-lint` / `layout-score` / `pcb check` / `drc`。
- **B4 子集实测结果**（详见 `evidence/layout/REPORT.md`）：8 条 B 类布局约束满足率从初始 25%（官方 `place-constrained` 25%、`auto-place` 12.5%）提升到 **100%**；去耦平均距离 **3423.2 → 125.0 mil**，回路平均周长 **6963.0 → 705.4 mil**，CN3 右侧板边距保持 **100.788 mil**（窗口 60–130）；锁定器件与 50 个非子集器件零位移、零重叠；官方 `layout-score` 的 `protection` 维度 **5.9 → 23.2**、总分 **55.5 → 58.5**，`layout-lint` 重叠为 0（`auto-place` 为 7 处重叠 / `verdict=short`）。已布线板上因只移器件不重布旧走线导致的 DRC 增量（12→27，对比 `auto-place` 12→246）已在报告中如实分析。

## ESP32 整板自动布局改进实测（2026-12-28，对照作者参考板）

- **针对反馈的根因修复**：旧版把 H1/H2 旋转锁死为 `[90]` 且仅用 HPWL 线长目标，导致排针姿态未反转、飞线交叉 276 条（官方 `layout-score` 71.0）。现放开 `H1/H2` 为 `[90, 270]`，引入 `padLevelMst`（与官方 `layout-lint` 完全一致的 46 条信号网、排除 `GND/3V3/+5V/UVCC`、逐焊盘节点 MST 线长与异网交叉口径，离线复算与官方在四块板上逐位相等），优化器自主选择 **H1=270°、H2=270°**（与作者板 `-90°` 等价）。
- **新能力与参数**：`decoupling_distance`/`loop_perimeter` 支持 `ic_refs`（多候选 IC 取最近距离，贴合官方去耦评分口径）；`layoutOptions` 新增 `pushMoveRate`/`pushMaxBlockers`（推挤非锚点邻居的成组移动）、`topologyInit`（拓扑引导初始落位）、`padLevelMst`、`originGridSnap`（器件原点 5 mil 网格代价精修）。`ic_refs` 与新增 `layoutOptions` 字段均通过 schema 与 `validate_spec.py` 严格校验，并由 73 项布局自检（含增量跟踪回滚、网格对齐、暖启动保持、板框线宽缝隙带一致性）覆盖。
- **真机官方工具实测**（PCB1 沙盒 `save` + `doc reload` 后，作者板全程只读）：
  - 单次冷启动（仓库 `cases/case_esp32_fullboard/constraints.json` 直接跑 CLI，seed 559）：官方 `layout-score` **84.6（good）**、交叉 29、飞线长 **25,254.16 mil**（短于作者 26,579.42）、F1001→USB `UVCC` 199.8 mil、DRC `Clearance Error=0`。
  - 三阶段精修最终版（PCB1 当前已保存状态）：官方 `layout-score` **96.0（excellent）**（作者 **81.7 good**），partition 100（作者 40）、protection 89.1（作者 78.6）、tidy 77.3（作者 54.4）、routable 94.2（作者 83.4），交叉 **12**（作者 27、旧 v2 276），`layout-lint` 0 重叠 / 0 出界，DRC `Clearance Error=0`（未布线板剩余 168 条 Connection Error 与 1 条已知夹具 Netlist Error）。
  - 已知弱项与边界（未隐藏）：飞线总长 27,162.45 mil 比作者略长 2.2%；C1 在 15 mil bbox 间距下距 U1 几何下限约 115 mil（作者同为 115.6 mil），官方 100 mil 去耦口径下 `decapSubscore=78.1`；96.0 为三阶段退火接力精修而非单次冷启动；全板原生 `autoroute` 在该 `add-component` 工程上超时，本轮 PCB1 保持干净的未布线状态。
  - 完整证据、对比图、三阶段配置与复现命令见 `evidence/esp32_fullboard/SUMMARY.md`。

## 目录与证据索引

| 路径 | 内容 |
| --- | --- |
| `SKILL.md` | Skill 入口与完整 Workflow（含运行时资料收集第 0 步） |
| `schema/constraint_spec.schema.json` | 规范表数据契约 |
| `rules/` | 七域普遍性规则库 127 条，每条带出处与适用条件；`rules/README.md` 为结构说明，`rules/INDEX.md` 为全量速查表，`rules/sources.json` 为资料总表 |
| `scripts/` | 规则库校验、校验（含 layout 硬门禁）、编译、策略、自研布线求解器、对比、布线写回、布局前可行性评估、工程师布局先验自动推断、**原生 `.epcb2` 离线只读解析器**、**`.eprj3` 只读隔离沙盒构造器**、布局优化/测量/写回与实验、自检、一键运行共 31 个脚本 |
| `evidence/placement-priors/` | ESP32 全板网表最小夹具（37 器件）与 30 项先验推断自检证据 |
| `evidence/solver/` | 自研求解器实测报告、官方双向复验、双层换孔与真机写回、多网冲突 rip-up 收敛举证与 34 项自检 |
| `evidence/layout/` | 布局最小验证报告、四臂对比 `comparison.json`、备份 SHA256、各臂官方 lint/score/check/DRC 原始证据、SVG 预览与 73 项自检 |
| `evidence/esp32_fullboard/` | ESP32 整板对照作者参考板的改进实测报告、四联对比图、单次冷启动与三阶段精修各阶段配置、PCB1 保存重开后的官方 lint/score/check/DRC 原始 JSON |
| `cases/` | 5 个可运行案例目录（case1–3 布线规范表案例、`case_b4_layout` B4 布局子集规范表、`case_esp32_fullboard` ESP32 整板布局+布线规范表） |
| `evidence/phase0/` | 第 0 阶段真机能力验证与 `REPORT.md` |
| `evidence/phase1/` | 案例 1 在线实测完整举证（规则注入、策略、求解、写回、DRC 收敛、逐条举证） |
| `evidence/<case>/` | 三案例离线复现报告与求解证据 |
| `acceptance.md` | 目标验收表 |
| `docs/demo-script.md` | 演示视频脚本（含异常场景） |
| `docs/experiment.md` | 2×2 对照实验设计 |
| `evidence/cross-board/` | 13 块真实产品板脱敏网表夹具（2724 器件 / 12682 焊盘）、跨板先验距离验证与 16 项泛化断言证据，以及 18 项隔离沙盒构造断言、19 项固定避让提取断言 |
| `.github/workflows/ci.yml` | GitHub Actions CI：开源许可证与版权卫生门禁 + 127 条规则库校验 + 5 案例硬门禁 + 724 项离线断言（Python 3.10–3.13） |
| `LICENSE` | MIT 开源许可证 |

## 现有限制

- 自研求解器限定 TOP/BOTTOM 两层、单网最多 2 个过孔；四层板仅开放规则注入与校验。
- 自研 `scripts/solver.py` 已支持双层换孔与多网 rip-up；差分并行、等长蛇形、受控阻抗仍属第二阶段扩展。
- 双层换孔路径已完成真机写回与基线恢复举证（5 段 track + 2 个焊盘外过孔、原生 DRC 零新增违规，见 `evidence/solver/live/REPORT.md`）；但多层路径下原生 `pcb net-path` 只证明单层连通，改用保存重载回读 + 原生 DRC + 自研独立几何复验组合举证。
- 交互式智能布线（推挤、避让、差分布线、蛇形等长、扇出）无开放 `eda.*` API。
- 受控阻抗不能从平台数据推导，需外部阻抗计算（嘉立创阻抗计算器 / IPC-2152 载流用 Saturn PCB Toolkit）并实板验证。
- 布局优化器支持平移与 90° 整数倍旋转（含硬禁布区、插接外壳微凸出），但未把已布铜线作为移动避障；在已布线板上移动器件而不重布线会产生 DRC 增量，整板流程应在未布线 PCB 上先布局再布线（见 `evidence/esp32_fullboard/`）。
- C 类约束只能人工复核，项目明确不冒充机器通过。
- 本项目为辅助设计工具，生成的工程需人工复核签核后才具备打样条件。

## 版权、许可证与原创声明

本作品为参赛者原创开发，代码、脚本、工作流与自有文档采用 **MIT 开源许可证**发布（见根目录 [`LICENSE`](LICENSE)）。

第三方标准、教材与应用笔记 PDF/EPUB/JPG **不进入公开仓库**（`.gitignore` 排除并由 CI 门禁强制检查），仅以「标准编号 + 章节/页码 + 版本」形式引用；规则库不大段摘抄原文。所有指标均附原始 JSON 日志与命令出处，不使用预设结果代替实际运行。

## 参赛话题

README 与演示视频发布简介须按赛事页面要求保留统一参赛话题（提交前按页面原文填写）。
