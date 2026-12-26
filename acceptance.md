# 目标验收表

| 编号 | 验收项 | 目标值 | 验证方式 | 证据路径 | 状态 |
| --- | --- | --- | --- | --- | --- |
| A1 | EDA 窗口与 CLI 连通 | health status=found，versionGate=ok | `easyeda health` | `evidence/phase0/probe.json` | 通过 |
| A2 | 原始规则基线读取 | 成功导出完整 config-before.json | `easyeda pcb config get` | `evidence/phase0/config-before.json` | 通过 |
| A3 | A 类规则写入与严格回读 | verified:true，未指定字段逐字段不变 | `pcb config` + `save → doc reload → config get` | `evidence/phase0/REPORT.md` | 部分通过（首次预设转自定义复现 bug #258 浮点尾差，严格判定失败；需专用夹具初始化） |
| A4 | 板快照导出 | 含焊盘、已有铜、禁线区、开槽与规则 | `pcb dump --include-copper` | `evidence/phase0/board-fixture.json` | 通过 |
| A5 | 离线求解与独立复验 | 指定端点对得到 pass=true 的候选路径 | `pcb route solve` + `pcb route check` | `evidence/phase0/plan.json`、`check.json` | 通过 |
| A6 | 候选路径写回与持久化 | save → reload 后 fresh readback 一致 | `scripts/apply_plan.py` + `pcb net-path` + `pcb drc --json` | `evidence/phase0/apply-summary.json` | 通过（net-path PASS，长度 1270.4163mil / 2 转折与 plan 一致；DRC 仅剩未布网络与空原理图网表告警） |
| A7 | 规范表门禁 | 100% 条目带来源/量化值/优先级/置信度/验证命令 | Schema 校验 | `schema/` | 待实现 |
| A8 | P0 约束逐项举证 | 每条 P0 约束有对应机器验证报告与实测值 | drc/check/report/net-path | `evidence/cases/` | 待实现 |
| A9 | 3 个可运行测试案例 | 输入、命令、预期结果齐备且可复现 | 按 README 运行 | `cases/` | 待实现 |
| A10 | 对照实验 | 2×2 析因 + 官方自动布线基线，各跑 3 次取均值 | 原始日志与统计表 | `evidence/benchmark/` | 待实现 |

> 本表随项目推进逐项更新，所有状态仅以真实运行证据为准，不使用预设结果。
