# 案例 1：MCU 最小系统板

**场景**：两层 1oz 单片机最小系统板，含电源去耦、晶振与地回流约束。难度低，用于检查基线能力与天花板效应。

## 输入文件

| 文件 | 说明 |
| --- | --- |
| `constraints.json` | 8 条规范表：A 类 3 / B 类 4 / C 类 1，P0=6；每条带 source、量化值、置信度与验证命令 |
| `board.json` | 真实板快照（`pcb dump --include-copper` 导出，来源 `evidence/phase0/board-fixture.json`）：2000×1500 mil、2 个 AMS1117-3.3、VIN/VOUT/GND 三网 |
| `validation.json` | 硬门禁校验报告 |
| `compile-plan.json` | 3 条 A 类规则注入命令 + dry-run 结果 + 严格回读序列 |

来源覆盖：嘉立创 PCB 板工艺要求、《嘉立创制造工艺要求》2022-03-03、IPC-2221B §6.3 Table 6-1、ADI MT-101、Bogatin 第 3 版 Appendix A.10/A.81。

## 运行命令

```bash
# 离线复现（无需 EDA 窗口）
python3 scripts/run_case.py --case case1_mcu_min \
  --project <工程UUID> --board cases/case1_mcu_min/board.json

# 在线实测（需 EDA 窗口打开 PCB1）
python3 scripts/run_case.py --case case1_mcu_min --project <工程UUID> --doc PCB1

# 在线实测 + 真实写回
python3 scripts/run_case.py --case case1_mcu_min --project <工程UUID> --doc PCB1 --execute
```

## 预期结果

- `run-report.json` 中 `ok=true`、`compiled_constraints=3`、`solve_requests=3`、`no_coordinate_leak=true`；11 步执行记录。
- 3 个求解请求的 `route solve` 与 `route check` 退出码均为 0。
- 在线 `--execute` 档：A 类严格回读 5 项检查全 true；`net-path` 对 GND、VIN 均 PASS；DRC 由 5 项收敛到 1 项（4 个断连违规全部消除）。
- 完整在线证据见 `evidence/phase1/case1-verification.json`：3 `machine_verified` / 4 `machine_measured` / 1 `human_review_required` / 0 `evidence_missing`，P0 机器证据率 83.33%。
