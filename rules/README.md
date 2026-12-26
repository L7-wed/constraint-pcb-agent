# 普遍性规则库说明

本目录只存**跨项目通用**的可量化规则，共 **34 条**（`general_dfm.json` 20 / `device_templates.json` 10 / `system_scenarios.json` 4）。每条规则带 `source`（标准编号/文档名 + 章节/页码 + 版本）、`quantified_rule`、`priority`、`enforce_layer`、`verify_command`、`confidence` 与 `human_confirmed`，字段与 `schema/constraint_spec.schema.json` 对齐，供编译器直接消费。

## 三层文件

- `general_dfm.json`：通用层硬约束（嘉立创制造能力底线与工艺要求 + IPC-2221B 电气/阻焊/丝印 + Bogatin 通用 SI/EMI 准则）
- `device_templates.json`：器件类通用模板（去耦、混合信号接地、开关电源布局与载流快速估算）
- `system_scenarios.json`：系统级分级标准、冲突裁决、阻抗与载流计算口径

**具体芯片型号的 datasheet 参数不写进本目录**，由 Skill 第 0 步在运行时按 BOM/料号收集。

## 已引用资料清单（本地学习，不进公开仓库）

| 资料 | 版本/日期 | 引用位置 |
| --- | --- | --- |
| JLCPCB Capability(Two Layers Board)（EDA 实测基线） | 4.1.60 / 2026-12-26 | G-DFM-001 |
| 《嘉立创制造工艺要求》 | 2022-03-03 嘉立创公告 | G-DFM-006 ~ 010, G-DFM-013 |
| 嘉立创 PCB 板工艺要求（制造能力表） | 下单平台现行能力表，2026-12-26 获取 | G-DFM-006 ~ 013 |
| IPC-2221B Generic Standard on Printed Board Design | November 2012 | G-DFM-002 ~ 005, S-IMP-001 |
| Signal and Power Integrity - Simplified (3rd Ed., Bogatin) | 第 3 版，EPUB 版解析（PDF 版同书备用） | G-SI-001 ~ 007（Appendix A.7/10/11/27/34/35/42/55/57/63/81；Appendix B.3） |
| ADI MT-101 Decoupling Techniques (CN) | 公开应用笔记 | D-DEC-001, D-DEC-002 |
| ADI MT-031 Grounding Data Converters (CN) | 公开应用笔记 | D-DEC-003, D-GND-001 |
| TI SNVA021C Switching Supply Layout | 公开应用笔记 | D-PWR-001 ~ 003 |
| TI SNVA054C / AN1229 PCB Layout Guidelines | June 2002, Revised April 2013 | D-PWR-004 ~ 006 |
| 嘉立创阻抗计算神器 & JLCPCB Impedance Calculator User Guide | 2026-12-26 访问 | S-IMP-001 |
| Saturn PCB Toolkit | v8.48 / IPC-2152 | S-CUR-001 |

## 参考资料（仅作背景，未提炼量化规则）

- **IPC-A-600H Acceptability of Printed Boards**：可接受性图册，作为 DFM 验收的图示依据；工厂实际执行底线已由嘉立创工艺表覆盖，不重复引用。
- **Surface Mount Design and Land Pattern Standards（IPC-7351 系列）**：焊盘图形与 courtyard 标准，作为封装库检查依据；具体封装尺寸由运行时库数据提供。
- **《电路设计与制作实用教程——基于立创EDA》**（唐许、韦然主编，电子工业出版社，ISBN 978-7-121-35977-2）与 **《嘉立创EDA专业版电子设计速成实战宝典》**：EDA 操作与案例流程教程，用于测试案例设计与答辩背景，不作为量化约束出处。

## 版权边界

GitHub 仓库为公开仓库，赛事要求原创且不得侵犯第三方知识产权。所有电子书、IPC 标准全文、厂商应用笔记 PDF/JPG/EPUB 均只保留在用户本机，通过 `.gitignore` 排除；仓库内只记录「标准编号/文档名 + 章节/页码 + 版本」引用，不大段摘抄原文。

## 更新方式

拿到新通用资料后：提取可量化条款 → 核对章节/页码与版本 → 按 Schema 追加规则条目 → 更新本清单 → 单独 Commit 推送。
