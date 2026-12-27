# 普遍性规则库（Rule Base）

本目录只存**跨项目通用**的规则，共 **127 条**，按工程生命周期分为 7 个域文件。每条规则均带可核对的 `source`（标准编号/文档名 + 章节/表号/页码 + 版本）、量化或可判定准则、适用条件、优先级、可执行层级与验证命令；字段与 `schema/constraint_spec.schema.json` 对齐，供规范表生成与编译流程直接消费。

**具体芯片型号的 datasheet 参数不写进本目录**，由 Skill 第 0 步在运行时按 BOM/料号收集；查不到权威资料时明确要求人工提供，禁止凭模型记忆编造。

## 目录与排布逻辑

编号 `01 → 07` 按「制造底线 → 电气安全 → 信号完整性 → 电源与热 → 器件类模板 → 可测试性 → 系统方法学」排列，先定不可突破的工艺与安规边界，再定性能与器件约束，最后定流程裁决方法。ID 前缀与文件名一一对应。

| 文件 | 工程域 | 条数 | 主要内容 |
| --- | --- | ---: | --- |
| [`01_fabrication.json`](01_fabrication.json) | 制造工艺与裸板验收 | 39 | 嘉立创制造能力底线、IPC-2221B 材料/镀层/阻焊/丝印/孔/焊环/机械、IPC-A-600H 量化验收 |
| [`02_electrical_safety.json`](02_electrical_safety.json) | 电气安全与导体间距 | 12 | IPC-2221B Table 6-1 全电压/全类别间距、>500 V 计算口径、电源分配与布线工艺 |
| [`03_signal_integrity.json`](03_signal_integrity.json) | 信号完整性与 EMI | 23 | Bogatin 附录 A/B 与正文：回流路径、串扰、端接、过孔、差分对、时序、EMI |
| [`04_power_thermal.json`](04_power_thermal.json) | 电源分配与热管理 | 18 | PDN 目标阻抗、去耦自谐振、电源/地平面、载流、寄生电感、散热过孔 |
| [`05_device_templates.json`](05_device_templates.json) | 器件类通用模板 | 20 | ADI/TI 应用笔记（去耦、混合信号接地、开关电源）与 IPC-SM-782A 焊盘图形 |
| [`06_testability.json`](06_testability.json) | 可测试性（DFT） | 5 | IPC-2221B §3.6.5.1 与 IPC-SM-782A §5.3：探针焊盘、净空、网格、边界扫描 |
| [`07_system_method.json`](07_system_method.json) | 系统级分级与方法学 | 10 | 分级、冲突裁决、A/B/C 分类、硬门禁、严格回读、迭代边界、资料分工 |

辅助文件：

- [`INDEX.md`](INDEX.md)：全量速查表（ID / 主题 / 优先级 / 层级 / 适用条件 / 要点 / 出处）与统计矩阵，**自动生成，不要手改**。
- [`sources.json`](sources.json)：资料总表（版本、本地路径、引用规则 ID 范围）。

## 规则条目字段契约

| 字段 | 含义 |
| --- | --- |
| `id` | 全局唯一，前缀与域文件对应（如 `FAB-013`、`SI-011`） |
| `title` / `topic` | 短标题与主题标签，便于按 BOM/场景检索 |
| `source` | 标准编号或文档名 + 章节/表号/页码 + 版本 |
| `scope` | 约束对象 |
| `applicability` | **适用条件**（板层、铜厚、电压、速度、产品等级等）——防止把特定场景数值硬套到别的板子 |
| `quantified_rule` | 量化数值或可判定准则；A/B 类必须含可测量数值 |
| `priority` | `P0` / `P1` / `P2` |
| `enforce_layer` | `A` = EDA 原生规则可注入并严格回读；`B` = 脚本/CLI 可测量；`C` = 布局/拓扑/环境类人工复核签核 |
| `verify_command` | 建议的验证命令或复核动作 |
| `confidence` | 来源确定性（0–1）；规范表硬门禁要求 ≥0.85 |
| `human_confirmed` | 是否已人工核对出处与数值 |

统计：P0 46 条 / P1 62 条 / P2 19 条；A 类 8 条 / B 类 55 条 / C 类 64 条。A/B 类占 63 条，可进入机器举证链路；C 类明确不冒充机器通过。

## 使用方式

1. 按需求与 BOM 确定适用的 `applicability` 子集（例如两层 1 oz 板、0–15 V、中低速），不要整库无差别套用。
2. 与 Skill 第 0 步运行时收集的项目专属器件资料合并，生成规范表（`schema/constraint_spec.schema.json`）。
3. 由 `scripts/validate_spec.py` 执行硬门禁；A 类由 `scripts/compile_plan.py` 编译为实测支持的 CLI 白名单命令；B/C 类分别走测量与人工复核。
4. 规则冲突按 `SYS-002` 裁决（P0 > P1 > P2），降级必须留痕，不得静默。

## 资料来源与版权边界

完整资料版本与引用范围见 [`sources.json`](sources.json)。核心来源：嘉立创工艺能力/制造工艺要求、IPC-2221B（2012-11）、IPC-A-600H（2010-04）、IPC-SM-782A（1999-12，IPC-7351 前身）、Bogatin《Signal and Power Integrity - Simplified》第 3 版、ADI MT-101/MT-031、TI SNVA021C/SNVA054C、Saturn PCB Toolkit（IPC-2152）与嘉立创阻抗计算器。

两本中文 EDA 教材（《电路设计与制作实用教程——基于立创EDA》、《嘉立创EDA专业版电子设计速成实战宝典》）为扫描图像版，仅用于测试案例设计与答辩背景，不作为量化约束出处。

**公开仓库只保留「标准编号/文档名 + 章节/页码 + 版本」引用，不收录任何第三方电子书、标准全文、应用笔记 PDF/JPG/EPUB**。上述文件均保留在用户本机，通过 `.gitignore` 排除；规则库条目为中文归纳与参数化表述，不大段摘抄原文。

## 维护与自检

```bash
# 规则库字段、ID 唯一性、量化与适用条件校验，并重新生成 INDEX.md
python3 scripts/check_rules.py --write-index

# 离线流水线自检（含规则库与四组负例阻断）
python3 scripts/test_pipeline.py --out evidence/phase1/pipeline-tests.json
```

拿到新通用资料后：核对版本与章节/页码 → 按域追加规则条目（含 `applicability`）→ 更新 `sources.json` 的 `used_by` → 运行 `check_rules.py --write-index` → 单独 Commit 推送。
