# 普遍性规则库说明

本目录只存**跨项目通用**的可量化规则，每条规则带 `source`（标准编号/文档名 + 章节/页码 + 版本）、`quantified_rule`、`priority`、`enforce_layer`、`verify_command`、`confidence` 与 `human_confirmed`，字段与 `schema/constraint_spec.schema.json` 对齐，供编译器直接消费。

## 三层文件

- `general_dfm.json`：通用层硬约束（嘉立创制造能力底线 + IPC-2221B 电气间距/阻焊/丝印）
- `device_templates.json`：器件类通用模板（去耦、混合信号接地、开关电源布局）
- `system_scenarios.json`：系统级分级标准、冲突裁决、阻抗与载流计算口径

**具体芯片型号的 datasheet 参数不写进本目录**，由 Skill 第 0 步在运行时按 BOM/料号收集。

## 已引用资料清单（本地学习，不进公开仓库）

| 资料 | 版本/日期 | 引用位置 |
| --- | --- | --- |
| JLCPCB Capability(Two Layers Board)（EDA 实测基线） | 4.1.60 / 2026-12-26 | G-DFM-001 |
| IPC-2221B Generic Standard on Printed Board Design | November 2012 | G-DFM-002 ~ 005, S-IMP-001 |
| IPC-A-600H Acceptability of Printed Boards | — | 待补：DFM 验收表依据 |
| Surface Mount Design and Land Pattern Standards (IPC-7351 系列) | — | 待补：焊盘与 courtyard 规则 |
| Signal and Power Integrity - Simplified (Bogatin) | — | 待补：回流路径与边界说明 |
| ADI MT-101 Decoupling Techniques (CN) | 公开应用笔记 | D-DEC-001, D-DEC-002 |
| ADI MT-031 Grounding Data Converters (CN) | 公开应用笔记 | D-DEC-003, D-GND-001 |
| TI SNVA021C Switching Supply Layout | 公开应用笔记 | D-PWR-001 ~ 003 |
| TI SNVA054C / AN1229 PCB Layout | 公开应用笔记 | 待补 |
| 嘉立创制造工艺要求.jpg / 嘉立创pcb工艺要求.jpg | 待读取 | 待补：通用层工艺底线 |
| 嘉立创阻抗计算神器 & JLCPCB Impedance Calculator User Guide | 2026-12-26 访问 | S-IMP-001 |
| Saturn PCB Toolkit | v8.48 / IPC-2152 | S-CUR-001 |

## 版权边界

GitHub 仓库为公开仓库，赛事要求原创且不得侵犯第三方知识产权。所有电子书、IPC 标准全文、厂商应用笔记 PDF/JPG 均只保留在用户本机，通过 `.gitignore` 排除；仓库内只记录「标准编号/文档名 + 章节/页码 + 版本」引用，不大段摘抄原文。

## 更新方式

拿到新通用资料后：提取可量化条款 → 核对章节/页码与版本 → 按 Schema 追加规则条目 → 更新本清单 → 单独 Commit 推送。
