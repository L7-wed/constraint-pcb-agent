# 案例：B4 子集约束驱动自动布局最小验证（case_b4_layout）

- **目标**：在真实双层板 B4（「校赛镜头B4_主板__自动修复前备份_20261126」，60 器件 / 294 焊盘 / 49 网络）上选定电源去耦与右侧接口子集，验证「layout 类约束 → 离线硬约束合法化 + 软约束局部搜索 → `modify --center` 分步写回 → 官方指标与 DFM 举证」闭环。
- **安全前提**：实验全程在从 `.epro2` 备份导入的**独立副本工程**上进行，原 B4 工程不被任何写命令触碰；每次实验前先做工程备份并记录 SHA256（`.epro2` 已加入 `.gitignore`，不进公开仓库）。

## 子集划分

| 类别 | 器件 | 说明 |
| --- | --- | --- |
| 锁定锚点 `lockedRefs` | `U4`、`LQ-TC264-SYSVC-S`、`SCREW1`、`CN2` | 实验前用 `pcb lock` 加锁，优化器与写回器绝不移动；用于检验官方基线与自研链路是否覆盖已锁定器件 |
| 可动子集 `movableRefs` | `C4`、`C6`、`C14`、`C15`、`C19`、`CN3` | 允许移动；其中 CN3 承担指定右侧板边硬窗口约束 |
| 非子集固定件 `fixedRefs` | 其余 50 个器件 | 不锁定但在自研链路中一律视为固定障碍，坐标与初始完全一致 |

## 8 条 layout 约束（全部 B 类、可机器测量）

1. `C-LAY-001` 去耦距离：C6、C19 → U4 `5V`（pad 3）≤ 800 mil；
2. `C-LAY-002` 去耦距离：C14、C15 → U4 `3.3V`（pad 4）≤ 800 mil；
3. `C-LAY-003` 去耦距离：C4 → U3 `5V`（pad 3）≤ 800 mil；
4. `C-LAY-004` 回路周长：U4.5V–C6–GND 回路 ≤ 2600 mil；
5. `C-LAY-005` 回路周长：U4.3.3V–C14–GND 回路 ≤ 2800 mil；
6. `C-LAY-006` 回路周长：U3.5V–C4–GND 回路 ≤ 2600 mil；
7. `C-LAY-007` 指定板边（硬）：CN3 bbox 右边距板框右边 60–130 mil；
8. `C-LAY-008` 全局装配间距（硬）：全部同层器件 bbox 净距 ≥ 12 mil。

## 运行方式

```bash
python3 scripts/validate_spec.py --spec cases/case_b4_layout/constraints.json
python3 scripts/layout_opt.py --board <pcb dump json> --spec cases/case_b4_layout/constraints.json \
  --out-dir out/layout-self --stem placement
python3 scripts/apply_layout.py --mode apply --placement out/layout-self/placement.json \
  --project <实验副本UUID> --doc PCB1 --out-dir out/layout-apply
python3 scripts/test_layout.py
```

实验完整证据见 `evidence/layout/REPORT.md` 与 `evidence/layout/comparison.json`。
