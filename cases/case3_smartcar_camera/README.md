# 案例 3：智能车摄像头主控板

**场景**：两层 1oz，MCU + 并行摄像头接口 + 晶振 + 电机驱动干扰源，含并行信号间距、stub、换层回流与受控阻抗边界。本 Skill 首版难度上限案例。

## 输入文件

| 文件 | 说明 |
| --- | --- |
| `constraints.json` | 12 条规范表：A 类 5 / B 类 5 / C 类 2，P0=8 |
| `board.json` | 与案例 1 相同的真实双层测试夹具快照（叠加不同规范表） |
| `validation.json` / `compile-plan.json` | 校验报告与 5 条 A 类注入计划 |

主要来源：Bogatin 第 3 版 Appendix A.7/A.10/A.27/A.34/A.55/A.57/A.63/A.81 与 Appendix B.3、ADI MT-101、嘉立创工艺要求、嘉立创官方阻抗计算神器（JLC14161H-2313，±10%）。

## 运行命令

```bash
python3 scripts/run_case.py --case case3_smartcar_camera \
  --project <工程UUID> --board cases/case3_smartcar_camera/board.json
```

## 预期结果

- `run-report.json` 中 `ok=true`、`compiled_constraints=5`、`solve_requests=3`、`no_coordinate_leak=true`；11 步执行记录。
- 3 个求解请求的 `route solve` 与 `route check` 退出码均为 0。
- **异常场景举证**（演示视频用）：`compile-plan.json` 中 `config bind` 的 dry-run 依赖前序 `net-class create` 先创建类，被如实标为 `dependent-dry-run`，预检失败不隐藏、不作为编译失败；见 `dry_run_notes.dependent_commands`。
- P0 冲突裁决、rip-up 重排顺序与 4 轮迭代上限由 `strategy.py` 输出，C 类约束明确标 `human_review_required`。
