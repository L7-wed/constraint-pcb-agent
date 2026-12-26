# 案例 2：DC-DC 降压电源 + 传感器接口板

**场景**：两层 1oz，含 Buck 开关节点、输入去耦、反馈补偿与模拟测量地，观察电源主干与分区/回流约束。难度中。

## 输入文件

| 文件 | 说明 |
| --- | --- |
| `constraints.json` | 11 条规范表：A 类 4 / B 类 5 / C 类 2，P0=7 |
| `board.json` | 与案例 1 相同的真实双层测试夹具快照（叠加不同规范表，验证规则集跨场景覆盖） |
| `validation.json` / `compile-plan.json` | 校验报告与 4 条 A 类注入计划 |

新增来源：TI SNVA054C / AN1229（载流 1oz ≥12 mil/A、0.1–0.47 µF 输入旁路、FR4 <120°C）、TI SNVA021C、ADI MT-031（AGND/DGND 单点星型）、Bogatin Appendix A.34。

## 运行命令

```bash
python3 scripts/run_case.py --case case2_dcdc_sensor \
  --project <工程UUID> --board cases/case2_dcdc_sensor/board.json
```

## 预期结果

- `run-report.json` 中 `ok=true`、`compiled_constraints=4`、`solve_requests=3`、`no_coordinate_leak=true`；11 步执行记录。
- 3 个求解请求的 `route solve` 与 `route check` 退出码均为 0。
- `compile-plan.json` 中 `net-class create` 因 CLI 无 `--dry-run`，被如实标为 `help-probe`（只读能力探测），不伪造 dry-run 结果；见 `dry_run_notes.unsupported_commands`。
- 注意：`--execute` 写回档要求实时板快照，不可与 `--board` 同时使用。
