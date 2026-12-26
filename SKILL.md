---
name: constraint-pcb-agent
description: 面向嘉立创 EDA Pro 的约束驱动型 PCB 质量管控 Agent Skill。从自然语言需求与器件资料提取分级约束，生成可追溯规范表，编译为 EDA 原生规则与分阶段求解计划，逐项回读校验并输出质量证据链。
---

# 约束驱动型 PCB 设计 Agent（Constraint-Driven PCB Agent）

## 定位

面向学生、硬件入门者与小批量打样开发者，解决「打样翻车、返工耗时、专业门槛高」的问题。核心不是让大模型直接画板，而是把工程师经验转化为可量化、可编译、可举证的约束体系，由 AI 做策略调度、确定性求解器算几何、easyeda CLI 写回并验收。

## 触发条件

用户需求中出现：PCB 约束提取、分级规范表、DFM 规则注入、关键网分级布线、PCB 质量校验、打样前复核等意图时使用本 Skill。

## 资料来源的两层分工

| 来源 | 内容 | 何时获取 | 存放位置 |
| --- | --- | --- | --- |
| 普遍性规则库（Skill 内置） | 嘉立创 DFM 工艺底线、IPC 通用标准、载流/阻抗/间距公式、器件类与系统类通用模板 | 随 Skill 一次沉淀，跨项目复用 | `rules/` |
| 项目专属资料（运行时收集） | 本次 BOM 中每颗具体芯片的 datasheet、参考设计、应用笔记、板级机械与接口要求 | 每次任务运行时按器件清单动态获取 | 仅本次任务的约束来源记录，不写入 `rules/` |

规则库存「怎么算、底线是什么」，运行时收集「这块板子上这颗器件要求什么」。具体型号的资料绝不预先写死进规则库，否则 Skill 换项目即失效。

## 工作流（Workflow）

0. **运行时资料收集（项目专属）**：从需求或 BOM 识别本次用到的器件与 LCSC 料号，用 `easyeda lib by-lcsc` / `lib search` 核实真实库身份与封装；针对不熟悉的器件主动收集其 datasheet、官方参考设计与应用笔记，记录文档名、版本、章节/页码。若某关键器件查不到权威资料，明确报「资料不足，需人工提供 datasheet」，禁止凭模型记忆编造电气参数。
1. **资料与需求输入**：接收自然语言需求与第 0 步收集的器件资料，叠加 `rules/` 中的普遍性规则库；所有来源均记录文件、章节/页码与版本。
2. **约束提取与分级**：按 `schema/constraint_spec.schema.json` 输出 JSON 规范表，每条约束必带来源、量化值、优先级（P0/P1/P2）、可执行层级（A/B/C）、置信度与验证命令。低置信度（<0.85）或来源缺失的条目强制阻断并转人工复核。
3. **规则注入（A 类）**：由 `scripts/compile_plan.py` 把 A 类约束编译为 easyeda CLI 命令（`pcb config` / `net-class` / `diff-pair` / `eq-group` / `region`），执行 `--dry-run` 后写入，并做 `save → doc reload → 严格回读`。
4. **AI 策略调度**：AI 依据规范表决定 P0 关键网拓扑与出线约束、P1/P2 布线顺序、冲突仲裁与失败重排顺序；不直接输出走线坐标。
5. **确定性求解（几何）**：`pcb dump --include-copper` 导出真实板快照 → `pcb route solve` 计算候选路径 → `pcb route check` 按独立需求复验端点、网、层、线宽、45° 转向与整段净距。首版限定 TOP/BOTTOM 两层、单网最多 2 过孔。
6. **写回与举证**：复验通过的路径经 typed action 批量写入 track/via，对 P0 关键网执行 `pcb track-lock`；每轮 `save → doc reload → fresh readback`，再运行 `pcb drc --json`、`pcb check --strict`、`pcb report`、`pcb net-path --through` 逐项对照规范表。
7. **迭代与边界**：失败网由 AI 调整顺序后调用 `pcb route.rip_up` 按网拆除未锁定铜并重解；最多 3–5 轮，不收敛时输出人工介入清单与当前最佳快照，不静默降级 P0。

## 求解器与 Skill 的关系

求解器是 Skill 内部调用的代码模块，不是 Skill 本身。Skill 定义流程、约束契约与验收门禁；求解器负责在真实板快照上计算满足规则的几何路径。当前首版使用官方 CLI 自带的 `pcb route solve / route check`（单层零过孔），后续扩展多层换孔、差分并行与等长蛇形。

## 硬门禁（不得跳过）

- 不使用预设结果代替真实运行；所有指标附原始日志路径与命令出处。
- 规则写入必须严格回读，不放宽数值容差来消除 `verified:false`。
- 写铜后的即时读取可能带 `staleRisk`，最终证据必须来自 `save → doc reload → fresh readback`。
- 官方 `autoroute` 仅作为对照基线，不作为主力；不以命令 `success:true` 代替布通与 DRC 通过。
- 项目文档与答辩不使用「全自动」「零错误」「可直接下单打样」等绝对表述。

## 目录

- `schema/` 约束规范表 JSON Schema
- `rules/` 分层规则库（通用层 / 器件层 / 系统层）
- `scripts/` 探针、编译器、校验脚本
- `cases/` 3 个可运行测试案例
- `evidence/` 真实运行日志与原始 JSON
- `acceptance.md` 目标验收表
