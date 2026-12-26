# 约束驱动型 PCB 设计 Agent

面向嘉立创 EDA 专业版的约束驱动型 PCB 质量管控 Agent Skill（AI Agent 赛道 / Agent Skill + Workflow）。

## 解决什么问题

把「资料喂入 → 提取约束 → 分级规范表 → 驱动布线」从单点想法升级为可编译、可执行、可举证的工程闭环：AI 负责从资料中提取量化约束并做策略调度，确定性求解器在真实板快照上计算走线几何，easyeda CLI 负责写回工程与原生校验。不依赖官方自动布线作为主力，也不让大模型直接输出走线坐标。

## 安装步骤

1. 安装并打开最新版嘉立创 EDA 专业版（保持窗口在前台）。
2. 安装 easyeda CLI：`easyeda --version` 应返回 `v1.16.0` 或更高版本。
3. 启动 daemon 并确认连接：`easyeda daemon start`，再运行 `easyeda health`，确认 `status` 为 `found` 且 `versionGate.verdict` 为 `ok`。
4. 将本目录作为 Agent Skill 安装或挂载到你的 Agent 工作区。

## 运行命令

```bash
# 第 0 阶段：只读能力探针，输出真实证据 JSON
python3 scripts/phase0_probe.py --out evidence/phase0/probe.json

# 求解候选路径写回工程并采集持久化与连通证据
python3 scripts/apply_plan.py --plan evidence/phase0/plan.json \
  --project <工程UUID> --doc PCB1 --from U1.2 --to U2.2 \
  --out evidence/phase0/apply-summary.json

# 约束规范表硬门禁校验（置信度 <0.85 / 模糊词 / 来源缺失 / 重复 ID 阻断）
python3 scripts/validate_spec.py --spec cases/case1_mcu_min/constraints.json \
  --out cases/case1_mcu_min/validation.json

# A 类约束 → easyeda CLI 规则注入计划（默认只生成 dry-run 命令，不写工程）
python3 scripts/compile_plan.py --spec cases/case1_mcu_min/constraints.json \
  --out cases/case1_mcu_min/compile-plan.json --project <工程UUID> --doc PCB1

# 离线流水线自检（无需 EDA 窗口，76 项断言）
python3 scripts/test_pipeline.py --out evidence/phase1/pipeline-tests.json
```

## 测试案例与预期结果

| 案例 | 目录 | 输入 | 运行命令 | 预期结果 |
| --- | --- | --- | --- | --- |
| 案例 1：STM32/51 最小系统板 | `cases/case1_mcu_min/` | `cases/case1_mcu_min/constraints.json`（8 条，含 34 条规则库出处） | `python3 scripts/validate_spec.py --spec cases/case1_mcu_min/constraints.json` → `python3 scripts/compile_plan.py --spec cases/case1_mcu_min/constraints.json --out cases/case1_mcu_min/compile-plan.json --project <工程UUID> --doc PCB1` | 校验 ok=true、编译 3 条 A 类命令（track/via/clearance）并附严格回读序列；`test_pipeline.py` 76 项断言全通过；A 类写入工程后的 reload 严格回读与 DRC 待主链路接入后补齐 |
| 案例 2：DC-DC 电源板 + 传感器接口 | `cases/case2_dcdc_sensor/` | 需求描述 + 电源与接口资料 | 【待填：接入主链路后补充】 | 电源主干线宽、分区与回流约束满足率 100%；与官方自动布线基线对比有实测数据 |
| 案例 3：智能车摄像头主控板 | `cases/case3_smartcar_camera/` | 需求描述 + 摄像头与主控资料 | 【待填：接入主链路后补充】 | P0 关键网逐条有 `route check` 独立复验报告；不收敛时输出人工介入清单 |

> 以上命令与预期结果将在主链路接入后补齐为可直接复现的完整命令，不使用预设结果替代实际运行。

## 现有限制

- 首版求解器限定 TOP/BOTTOM 两层、单网最多 2 个过孔；四层板仅开放规则注入与校验。
- 交互式智能布线（推挤、避让、差分布线、蛇形等长、扇出）无开放 API，由自研求解器按真实快照计算路径替代。
- 受控阻抗不能从平台数据推导，需外部阻抗计算并实板验证。
- 本项目为辅助设计工具，生成的工程需人工复核签核后才具备打样条件。

## 参赛话题

README 与演示视频发布简介须按赛事页面要求保留统一参赛话题（提交前按页面原文填写）。
