# 目标验收表

| 编号 | 验收项 | 目标值 | 验证方式 | 证据路径 | 状态 |
| --- | --- | --- | --- | --- | --- |
| A1 | EDA 窗口与 CLI 连通 | health status=found，connectorVersionOk=true | `easyeda health` | `evidence/phase0/probe.json` | 通过 |
| A2 | 原始规则基线读取 | 成功导出完整 config-before.json | `easyeda pcb config get` | `evidence/phase0/config-before.json` | 通过 |
| A3 | A 类规则写入与严格回读 | verified 非 false，未指定字段逐字段不变 | `scripts/apply_rules.py --execute` | `evidence/phase1/case1-apply.json` | **通过**（3 条命令 ok=true；5 项检查全 true；仅 1 个预期字段变化 0.10199878→0.127 mm）。注：首次系统预设转自定义曾复现 bug #258 浮点尾差，见 `evidence/phase0/REPORT.md`，现已在专用自定义基线上初始化 |
| A4 | 板快照导出 | 含焊盘、已有铜、禁线区、开槽与规则 | `pcb dump --include-copper` | `evidence/phase0/board-fixture.json`、`evidence/phase1/board-case1.json` | 通过 |
| A5 | 离线求解与独立复验 | 候选路径 pass=true，board/request/plan 三方 SHA256 绑定 | `pcb route solve` + `pcb route check` | `evidence/phase0/plan.json`、`evidence/phase1/solve-GND.json`、`check-GND.json` | 通过 |
| A6 | 候选路径写回与持久化 | save → reload 后 net-path PASS | `scripts/apply_plan.py` + `pcb net-path` + `pcb drc --json` | `evidence/phase0/apply-summary.json`、`evidence/phase1/apply-GND.json`、`apply-VIN.json` | 通过（GND/VIN 两条 net-path 均 PASS） |
| A7 | 规范表门禁 | 100% 条目带来源/量化值/优先级/置信度/验证命令 | `scripts/validate_spec.py` | `cases/*/validation.json`、`schema/constraint_spec.schema.json` | **通过**（3 案例 31 条全通过硬门禁；4 个负例阻断测试） |
| A8 | P0 约束逐项举证 | 每条 P0 约束有对应机器证据或明确标人工复核 | `scripts/verify_evidence.py` | `evidence/phase1/case1-verification.json` | **通过**（8 条：3 machine_verified / 4 machine_measured / 1 human_review_required / 0 evidence_missing；P0 机器证据率 83.33%） |
| A9 | 3 个可运行测试案例 | 输入、命令、预期结果齐备且可复现 | `scripts/run_case.py` | `cases/*/README.md`、`evidence/<case>/run-report.json` | **通过**（3 案例各 11 步、3 个求解请求全部 solve+check 通过；在线与离线两档） |
| A10 | 离线流水线自检 | 全绿、含负例阻断 | `scripts/test_pipeline.py` + `scripts/test_solver.py` + `scripts/test_layout.py` | `evidence/phase1/pipeline-tests.json`、`evidence/solver/solver-tests.json` | **通过**（440 + 34 + 73 项断言全通过） |
| A11 | AI 策略层坐标红线 | 策略产物不含任何坐标字段 | `scripts/strategy.py` 自检 | `evidence/phase1/case1-strategy.json` | **通过**（`no_coordinate_leak=true`） |
| A12 | DRC 违规可量化收敛 | 写回前后原始 DRC 日志可比对 | `pcb drc --json` | `evidence/phase1/case1-drc.json`、`case1-drc-final.json` | **通过**（5 项 → 1 项，Connection Error 4 → 0；剩余 Netlist Error 属夹具局限） |
| A15 | 自研求解器与官方交叉复验 | 同板同请求与官方几何等价、双向 check 通过；并具备官方不支持的双层换孔能力，且可真机写回 | `scripts/solver.py`、`scripts/compare_solver.py`、`scripts/test_solver.py`、`scripts/apply_plan.py --detail` | `evidence/solver/REPORT.md`、`evidence/solver/comparison/comparison.json`、`evidence/solver/via-demo/official-GND.json`、`self-via-GND.detail.json`、`evidence/solver/live/REPORT.md` | **通过**（GND/VIN 双向 check 全 pass；TOP 层贯穿阻挡下官方 `incomplete`、自研双层 2 过孔 `pass`；真机写回 5 段 track + 2 via 全部 ok、重载回读 12 条铜、DRC 零新增违规并完整恢复基线；真实多网冲突 2 轮收敛、1 次 rip-up、官方 check 验 P0 路径 pass；34 项求解器断言全通过） |
| A16 | 约束驱动自动布局最小验证 | layout 字段硬门禁、离线合法化+局部搜索、官方基线对比、`modify --center`+lock+save/reload 写回、不覆盖锁定器件、实验前工程备份 | `scripts/layout_opt.py`、`scripts/apply_layout.py`、`scripts/run_layout_experiment.py` | `evidence/layout/REPORT.md`、`evidence/layout/comparison.json`、`evidence/layout/arms/03_self/apply/apply-report.json` | **通过**（B4 子集 8/8 满足，去耦均值 3423.2→125.0 mil、回路均值 6963.0→705.4 mil；`modify --center` 回读误差 0.0 mil、锁定与非目标器件零漂移；官方 `layout-score.protection` 5.9→23.2；实验在原工程独立副本上完成且原 B4 零改动，`.epro2` 备份不入库） |
| A13 | 对照实验 | 2×2 析因 + 官方自动布线基线，各跑 3 次取均值 | 原始日志与统计表 | `docs/experiment.md`、`evidence/benchmark/` | 设计已定稿，**待执行** |
| A14 | 演示视频 | 真实输入/过程/结果 + 异常场景 | 按脚本录制 | `docs/demo-script.md` | 脚本已定稿，**待用户录制** |

> 本表随项目推进逐项更新，所有状态仅以真实运行证据为准，不使用预设结果。
