---
name: constraint-pcb-agent
description: 面向嘉立创 EDA Pro 的约束驱动型 PCB 自动布局与布线 Agent Skill。给定原理图/网表、板框尺寸与固定插孔等要求，先做可行性评估，再从网表自动推断工程师布局先验、生成分级约束，驱动自动布局与布线并用官方 DRC 闭环验收。
---

# 约束驱动的 PCB 自动布局与布线 Agent（Constraint-Driven PCB Agent）

## 定位

面向学生、硬件入门者与小批量打样开发者，解决「打样翻车、返工耗时、专业门槛高」的问题。目标闭环是：**用户给原理图/网表 + 板框大小 + 固定插孔等要求 → 先评估可行性 → 尽量自动完成布局与布线（必要时转为辅助并给出人工介入清单）→ 官方 DRC 验收**。核心不是让大模型直接画板，而是把工程师经验转化为可量化、可编译、可举证的约束体系，由 AI 做策略调度、确定性求解与官方引擎编排、easyeda CLI 写回并验收。

## 触发条件

用户需求中出现：给原理图/网表自动布局布线、板框与固定插孔可行性评估、PCB 约束提取、分级规范表、DFM 规则注入、关键网分级布线、PCB 质量校验、打样前复核等意图时使用本 Skill。

## 资料来源的两层分工

| 来源 | 内容 | 何时获取 | 存放位置 |
| --- | --- | --- | --- |
| 普遍性规则库（Skill 内置） | 嘉立创 DFM 工艺底线、IPC 通用标准、载流/阻抗/间距公式、器件类与系统类通用模板 | 随 Skill 一次沉淀，跨项目复用 | `rules/` |
| 项目专属资料（运行时收集） | 本次 BOM 中每颗具体芯片的 datasheet、参考设计、应用笔记、板级机械与接口要求 | 每次任务运行时按器件清单动态获取 | 仅本次任务的约束来源记录，不写入 `rules/` |

规则库存「怎么算、底线是什么」，运行时收集「这块板子上这颗器件要求什么」。具体型号的资料绝不预先写死进规则库，否则 Skill 换项目即失效。

## 工作流（Workflow）

0. **运行时资料收集（项目专属）**：从需求或 BOM 识别本次用到的器件与 LCSC 料号，用 `easyeda lib by-lcsc` / `lib search` 核实真实库身份与封装；针对不熟悉的器件主动收集其 datasheet、官方参考设计与应用笔记，记录文档名、版本、章节/页码。若某关键器件查不到权威资料，明确报「资料不足，需人工提供 datasheet」，禁止凭模型记忆编造电气参数。
0.5. **可行性评估 Gate（动手布局前）**：`scripts/feasibility_gate.py --board <网表/板快照> [--requirements <用户要求>] [--constraints <规范表>]` 纯离线量化判定板框面积与器件封装可放入性、指定插孔到板边/孔间/锁定器件冲突、`board_edge` 硬约束窗口可达性、布线层数估算（MST 走线面积启发式）与阻抗叠构可达性（嘉立创官方 SI9000 实测真值表）。输出 `feasible` / `feasible_with_warnings` / `needs_more_layers` / `need_hole_or_outline_change` / `need_smaller_parts` / `need_stackup_or_coplanar_change` / `infeasible` 与整改建议；`--strict` 在不可自动布局时退出码 2，先向用户回报可行性结论，绝不硬跑翻车。层数估算明确标注为启发式，最终以自动布线器实测为准。
1. **资料与需求输入**：接收自然语言需求与第 0 步收集的器件资料，叠加 `rules/` 中的普遍性规则库；所有来源均记录文件、章节/页码与版本。
2. **约束提取与分级**：按 `schema/constraint_spec.schema.json` 输出 JSON 规范表，每条约束必带来源、量化值、优先级（P0/P1/P2）、可执行层级（A/B/C）、置信度与验证命令。低置信度（<0.85）或来源缺失的条目强制阻断并转人工复核。
3. **规范表硬门禁**：`scripts/validate_spec.py` 校验 Schema 与来源/置信度/模糊词/重复 ID/非法命令；任一失败即阻断，A 类未声明 `eda_action` 的条目显式跳过、绝不从中文猜参数。
4. **规则注入（A 类）**：`scripts/compile_plan.py` 把显式声明 `eda_action` 的 A 类约束编译为实测支持的 CLI 命令白名单（`pcb config track / via / clearance / bind`、`pcb net-class create`），默认只出 dry-run；`scripts/apply_rules.py --execute` 执行写入并做 `save → doc reload → 严格逐字段回读`（容差 1e-9），比对声明变更与实际 diff。
   - 已实测的平台差异如实标注：`net-class create` 无 `--dry-run`，改用只读 `--help` 能力探测；`config bind` 的 dry-run 依赖前序类创建，标为 `dependent-dry-run`，不隐藏失败。
5. **AI 策略调度**：`scripts/strategy.py` 依据规范表 scope 与优先级推导网络权重，输出布线顺序、拓扑要求、锁定策略、冲突裁决留痕字段、rip-up 重排候选与迭代上限；产物自检 `no_coordinate_leak=true`，**不直接输出走线坐标**。
   - **前置子流程 A：工程师布局先验自动推断（`scripts/infer_placement_priors.py`）**。规则库回答「怎么算、底线是什么」，本模块从 `pcb dump` 的真实焊盘网表直接推断「资深工程师会怎么分组」：去耦电容↔同电源网 IC 绑定、LED 限流电阻/按键上拉电阻/接口 ESD 电容贴身组、按键上拉到主控引脚的二级锚定、连接器↔输入保险丝保护链、电源链，以及按专属信号网连通分量聚类出的功能模块（「先模块化设计后调整」的可计算版本），并生成 `decoupling_distance` / `proximity_distance` / `keepout_zone` 约束草案供人工确认后并入规范表。**关键边界**：推断只依赖网表与器件类型、与具体坐标解耦，因此在布局前即可产出；主控精确板边窗口、机械方位与接口插拔方向仍保留人工决策，不冒称全自动。以人工手写 29 条 ESP32 布局约束作金标准，19/19 经验类约束与接口锚点 100% 复现，并额外发现 3 条人工遗漏贴身先验（见 `evidence/placement-priors/priors-tests.json`）。**跨板泛化已用 `scripts/epcb2_reader.py` 离线只读解析 13 块真实产品板（2724 器件 / 12664 焊盘 / 2285 网）验证**：推断出 103 个去耦组、1075 条贴身对、121 个功能模块，贴身对实测中位距离 195.9 mil vs 同板随机基线 949.3 mil（4.84×）；并据真实板反哺阈值分层——去耦/限流/ESD 属物理贴身（≤200 mil），接口信号与保护/分压属模块级关联，不可同等施加硬贴身约束（见 `evidence/cross-board/`）。
   - **前置子流程 B：layout 约束驱动自动布局（支持整板与 90° 旋转）**。规范表条目可声明 `kind="layout"` 与 `layout` 字段（6 类：`decoupling_distance` / `loop_perimeter` / `board_edge`（支持 -100~min 负值外壳微凸出）/ `min_spacing` / `proximity_distance`（保护件到端口距离）/ `keepout_zone`（插拔通道等锚定禁布矩形），仅允许 B/C 层、禁止 `eda_action`）。`layoutOptions` 支持 `rotationAngles` / `rotationByRef` / `fixedRotationRefs`（90° 整数倍，排针类器件非必要不锁死单角度，允许 `[90,270]` 让交叉优化自动选姿态）与 `wirelengthWeight`（HPWL 线长），以及 `mstWeight` / `crossingPenalty`（飞线长与交叉惩罚）、`padLevelMst`（与官方 `layout-lint` 一致的 46 信号网逐焊盘 MST 口径，排除 `GND/3V3/+5V/UVCC`）、`pushMoveRate` / `pushMaxBlockers`（拥挤板上推挤非保护邻居的成组移动）、`topologyInit`（拓扑引导初始落位）与 `originGridSnap`（器件原点网格代价精修，提升 tidy 的 `onGridRatio`）；`decoupling_distance`/`loop_perimeter` 可用可选 `ic_refs` 声明多个候选供电 IC 并按最近者计距（贴合官方 `layout-score` 去耦保护分口径，避免错误锁死到单一 IC 或因外凸窗口 `-60` 过深导致 Type-C 外壳 TH 焊盘板边 DRC 违规）。流程：实验前 `project export-source` 备份 `.epro2`（`.gitignore` 排除）→ 基于 `pcb dump` 离线用 `scripts/layout_opt.py` 做硬约束合法化（锁定/非子集器件位置与角度不动、板框与 bbox 间距、硬板边窗口、硬禁布区）+ 模拟退火位置与角度联合搜索 → 输出 `placement.json`、`placement.svg` 与逐条满足报告 → 用 `scripts/apply_layout.py`（只转不移目标按先 `rotation` 后 `--center` 顺序写回）做 `save → doc reload`（写前实时检查 `locked=true` 位置或角度变更即拒绝，exit 2），再跑 `layout-lint` / `layout-score` / `pcb check` / `drc` 举证；官方 `place-constrained` / `auto-place` 作对照基线。
6. **自研确定性求解（几何）**：`pcb dump --include-copper` 导出真实板快照（或离线复用 `cases/*/board.json`）→ `scripts/solver.py` 以八方向 45° A* + 精确几何净距计算候选路径（支持双层换孔、多网顺序与 rip-up）→ 单层零过孔输出兼容并由官方 `pcb route check` 按独立需求复验端点、网、层、线宽、45° 转向与整段净距；board/request/plan 三方 SHA256 绑定。官方 `pcb route solve` 保留为交叉校验基线。首版限定 TOP/BOTTOM 两层、单网最多 2 过孔。
7. **写回与举证**：`scripts/apply_plan.py`（双层路径附 `--detail <*.detail.json>`）将复验通过的路径经 typed action 写入 track/via，P0 关键网执行 `pcb track-lock`（非 P0 可用 `--no-lock` 保留重排余地）；每轮 `save → doc reload → fresh readback`，再运行 `pcb drc --json`、`pcb check`、`pcb report`、`pcb net-path --through` 逐项对照规范表。
8. **逐条举证聚合**：`scripts/verify_evidence.py` 把每条约束映射到机器证据：A 类须严格回读通过才记 `machine_verified`，B 类有原始校验输出记 `machine_measured`，C 类明确记 `human_review_required`，缺证据记 `evidence_missing`，绝不静默算通过。
9. **迭代与边界**：失败网由 AI 调整顺序后调用 `pcb route.rip_up` 按网拆除未锁定铜并重解；最多 4 轮，每轮记录违反项收敛曲线；不收敛时输出人工介入清单与当前最佳快照，不静默降级 P0。
10. **一键复现**：`scripts/run_case.py --case <案例名> --project <UUID> [--board <快照> | --doc PCB1] [--execute] [--solver official|self] [--allow-vias]` 串联以上全部阶段并产出 `run-report.json`；`--board` 为离线复现档（无需 EDA 窗口），`--execute` 为在线写回档（不可与 `--board` 同用），`--solver self` 切换自研求解器。

## 求解器与 Skill 的关系

求解器是 Skill 内部调用的代码模块，不是 Skill 本身。Skill 定义流程、约束契约与验收门禁；求解器负责在真实板快照上计算满足规则的几何路径。当前首版为自研 `scripts/solver.py`（双层换孔 + 精确净距 + 多网顺序/rip-up），单层零过孔 plan 与官方 `pcb route check` 严格兼容，官方 `pcb route solve` 保留为交叉校验基线；已实证在 TOP 层贯穿阻挡下官方单层无解而自研双层换孔可通（见 `evidence/solver/REPORT.md`）。差分并行、等长蛇形与受控阻抗仍属后续扩展。

## 硬门禁（不得跳过）

- 不使用预设结果代替真实运行；所有指标附原始日志路径与命令出处。
- 规则写入必须严格回读，不放宽数值容差来消除 `verified:false`。
- 写铜后的即时读取可能带 `staleRisk`，最终证据必须来自 `save → doc reload → fresh readback`。
- 单网求解对照中官方 `route solve`/`autoroute` 作为独立基线；整板分级布线流程采用「自研求解器先布 P0 电源/关键短边（铺铜前求解）→ 锁定 P0 → 官方原生 `autoroute` 补剩余非 GND 网 → GND 铺铜 + `pour-rebuild` → 剩余断连定向补线」并报告各阶段真实 DRC 收敛。任何场景都不以命令 `success:true` 代替布通与 DRC 实测。
- 项目文档与答辩不使用「全自动」「零错误」「可直接下单打样」等绝对表述。

## 目录

- `schema/` 约束规范表 JSON Schema
- `rules/` 七域普遍性规则库 127 条（制造/电气/SI/电源热/器件模板/DFT/系统方法），含 `INDEX.md` 速查表与 `sources.json` 资料总表
- `scripts/` 26 个脚本：规则库校验、探针、校验（含 layout 字段硬门禁）、编译、策略、自研布线求解器、双向对比、冲突轮次独立复验、布线写回、**布局前可行性评估 `feasibility_gate.py`**、**工程师布局先验自动推断 `infer_placement_priors.py`**、**原生 `.epcb2` 离线只读解析 `epcb2_reader.py`**、布局指标核心 `layout_core.py`、布局优化 `layout_opt.py`、布局测量 `layout_metrics.py`、布局写回与恢复 `apply_layout.py`、布局对照实验 `run_layout_experiment.py`、举证与七类自检、一键运行
- `cases/` 5 个可运行测试案例（case1–3 布线规范表案例 + `case_b4_layout` B4 子集布局约束案例 + `case_esp32_fullboard` ESP32 整板布局约束案例）
- `evidence/phase0`、`evidence/phase1`、`evidence/<case>/` 真实运行日志与原始 JSON
- `docs/demo-script.md` 演示视频脚本、`docs/experiment.md` 对照实验设计
- `acceptance.md` 目标验收表
