# 约束驱动型 PCB 设计 Agent

[![CI](https://github.com/L7-wed/constraint-pcb-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/L7-wed/constraint-pcb-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20stdlib-blue.svg)](.github/workflows/ci.yml)

面向嘉立创 EDA 专业版的约束驱动型 PCB 质量管控 Agent Skill（AI Agent 赛道 / Agent Skill + Workflow）。

## 解决什么问题

把「资料喂入 → 提取约束 → 分级规范表 → 驱动布线」从单点想法升级为**可编译、可执行、可举证**的工程闭环：

- **AI 策略层**只做顺序、拓扑、冲突仲裁与失败重排，不输出走线坐标；
- **自研确定性求解器**（`scripts/solver.py`）在真实板快照上计算几何，单层零过孔输出兼容并由官方 `pcb route check` 独立复验；
- **easyeda CLI** 负责规则注入、写回工程与原生校验；
- **规范表**每条约束带来源、量化值、优先级、可执行层级、置信度与验证命令。

不以官方自动布线为主力（降为对照基线），也不让大模型直接输出毫米级坐标。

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

# 离线自检：流水线（440 项）+ 布线求解器（34 项）+ 布局约束与优化器（73 项）+ 工程师布局先验推断（30 项）
python3 scripts/test_pipeline.py --out evidence/phase1/pipeline-tests.json
python3 scripts/test_solver.py --out evidence/solver/solver-tests.json
python3 scripts/test_layout.py --out evidence/layout/layout-tests.json
python3 scripts/test_placement_priors.py --out evidence/placement-priors/priors-tests.json

# 从真实 pcb dump 网表自动推断元件组与功能模块（无需人工逐条手写 proximity/decoupling）
python3 scripts/infer_placement_priors.py \
  --board evidence/placement-priors/esp32-netlist.json \
  --out out/placement-priors.json
```

以上离线自检与 5 个案例规范表硬门禁（`validate_spec.py`）已由 GitHub Actions CI（`.github/workflows/ci.yml`）在 Python 3.10–3.13 矩阵上自动运行，并附带开源许可证与版权/隐私文件红线检查（禁止 PDF/EPUB/工程归档/交接日志入库），无需嘉立创 EDA 客户端或 `easyeda` 可执行文件即可复现全部 577 项断言。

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
| 离线自检 | 440 项流水线断言 + 34 项求解器断言 + 73 项布局约束/优化/写回保护断言 + 30 项工程师布局先验断言全通过，含负例阻断测试 |

> 剩余 1 项 Netlist Error 来自测试夹具直接在 PCB 上加器件、未同步原理图，属夹具局限，如实保留不做掩盖。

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
| `scripts/` | 规则库校验、校验（含 layout 硬门禁）、编译、策略、自研布线求解器、对比、布线写回、工程师布局先验自动推断、布局优化/测量/写回与实验、自检、一键运行共 22 个脚本 |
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
| `.github/workflows/ci.yml` | GitHub Actions CI：开源许可证与版权卫生门禁 + 127 条规则库校验 + 5 案例硬门禁 + 577 项离线断言（Python 3.10–3.13） |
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
