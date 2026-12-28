# 约束驱动自动布局最小验证实测报告（layout 子系统）

> 日期：2026-12-28 · 实验板：B4「校赛镜头B4_主板__自动修复前备份_20261126」（60 器件、294 焊盘、49 网络、7310×4910 mil、2 铜层）
> 数据来源：全部数值来自真实 CLI 执行与 `pcb dump` 新鲜快照；自研臂指标由 `layout_metrics.py` 在**真机写回并 save/reload 后的 `after-board.json`** 上计算，不使用离线理想坐标冒充实测。

## 1. 实验安全与工程备份（实验前完成）

| 项目 | 值 |
|---|---|
| 原工程（全程零修改） | `校赛镜头B4_主板__自动修复前备份_20261126`（UUID `8a84f8b5…4f88`） |
| 原工程备份 `.epro2` | `C:\Users\lqw42\Desktop\jlcskill大赛资料\layout-backup\B4-original-before-layout-20261228.epro2`（609,726 B，SHA256 `15bce9c25eee7e598230590a80f8ac0d79b8fa54abacdf749d954be937fceacd`） |
| 实验副本工程（导入自上述备份） | `B4布局约束验证副本_20261228`（UUID `f7a3bd8e…bdc92`） |
| 副本实验前备份 `.epro2` | `C:\Users\lqw42\Desktop\jlcskill大赛资料\layout-backup\B4-layout-copy-before-experiment.epro2`（609,659 B，SHA256 `cfc39f886715b6c56ecbfeee040422374c4f5352a9c95185ecd74b2ebc647dca`） |
| 备份策略 | `.epro2` 已加入 `.gitignore`（含完整原理图/PCB，严禁上传公开仓库），仅备份 SHA256 与路径写入证据 |
| 原工程未污染验证 | 实验结束后切换回原 B4 做只读 `pcb dump`（`board-original-verified-after.json`）：60/60 器件位置与角度、820 条走线、90 个过孔与实验前完全一致 |

## 2. B4 子集与约束集（`cases/case_b4_layout/constraints.json`）

- **锁定锚点 `lockedRefs`**：`U4`（AMS1117 稳压器）、`LQ-TC264-SYSVC-S`（127 引脚核心板模块）、`SCREW1`（安装孔）、`CN2`（右侧电源端子）——实验前通过 `pcb lock` 真实加锁。
- **可动子集 `movableRefs`**：`C4, C6, C14, C15, C19, CN3`（6 个器件；其中 CN3 承担硬板边约束，自研最终仅需微调 5 个电容，CN3 保持原边距）。
- **固定非子集器件**：其余 50 个器件——自研优化器视为固定障碍、坐标与旋转完全不动；同时校验 EDA 锁定器件位置零漂移。
- **8 条 B 类约束**：3 条去耦距离（≤800 mil）、3 条去耦回路周长（≤2600/2800 mil）、1 条指定右侧板边硬窗口（CN3 右边距 60–130 mil）、1 条全局 bbox 净距硬约束（≥12 mil）。

### 指标定义（四臂共用 `layout_core.py` / `layout_metrics.py`）

- 去耦距离：电容 `power_net` 焊盘到目标 IC 同 `power_net` 引脚的最小欧氏焊盘间距；
- 回路周长：`IC电源 → 电容电源 → 电容地 → IC地 → IC电源` 四段欧氏长度之和（两端各自匹配网络的所有焊盘组合取最小）；
- 板边距离：器件 bbox 外侧边到板框 bbox 对应边的向内正距离；
- 写回坐标语义：**bbox 几何中心平移**（仅平移不改 rotation，与 `modify --center` 精确对应）。

## 3. 四臂真机对照总表

执行协议：初始加锁（`00_initial`）→ 官方 `place-constrained`（`01`）→ 恢复干净初始快照（位置与 rotation 最大误差均 ≤0.0001 mil / 0°）→ 官方 `auto-place`（`02`）→ 再恢复干净初始快照 → 自研离线优化（0.9 s，12000 次局部搜索迭代，seed=42 确定性可复现）+ `apply_layout.py`（分步 `modify --center` → `pcb lock` → `save` → `doc reload`）写回并取证（`03`）。

| 指标（真机重载后测量） | 00 初始（带锁） | 01 官方 place-constrained | 02 官方 auto-place | 03 自研优化+写回 |
|---|---|---|---|---|
| **B 类布局约束满足** | 2/8（25%） | 2/8（25%） | 1/8（12.5%，变差） | **8/8（100%）** |
| **去耦平均距离 (mil)** | 3423.213 | 3423.213 | 3525.164（变差） | **125.016**（↓96.3%） |
| **去耦最大距离 (mil)** | 3677.455 | 3677.455 | 3677.455 | **178.200** |
| **回路平均周长 (mil)** | 6962.973 | 6962.973 | 7108.031（变差） | **705.424**（↓89.9%） |
| **回路最大周长 (mil)** | 7072.971 | 7072.971 | 7205.373 | **833.188** |
| **CN3 指定右侧板边距离 (mil)**（窗口 60–130） | 100.788 ✅ | 100.788 ✅ | 100.788 ✅ | **100.788 ✅** |
| **最小同层 bbox 净距 (mil)**（≥12） | 27.766 | 28.347 | **-267.241（重叠）** | **12.002** |
| **重叠对数 / 出板数**（自研口径） | 0 / 0 | 0 / 0 | **17 / 0** | **0 / 0** |
| **已锁定器件移动数 / 最大漂移 (mil)** | —（加锁起点） | 0 / 0.0 | 0 / 0.0 | **0 / 0.0** |
| **非子集固定件被移动 / 旋转数** | 0 / 0 | 1 / 0 | **19 / 1** | **0 / 0** |
| **官方 `layout-lint` overlaps / offBoard / tight** | 0 / 0 / 0 | 0 / 0 / 0 | **7（verdict=`short`）/ 0 / 0** | **0 / 0 / 0** |
| **官方 `layout-lint` ratsnest / 交叉数** | 89882 mil / 175 | 89882 mil / 175 | 78016 mil / 128 | 89915 mil / **173** |
| **官方 `layout-lint` 标量分** | 0 (`very-hard`) | 0 (`very-hard`) | 0 (`short`) | 0 (`very-hard`，注1) |
| **官方 `layout-score` overall** | 55.5 (`fair`) | 55.5 (`fair`) | 55.5 (**`blocked`**) | **58.5 (`fair`)** |
| **官方 `layout-score` protection（去耦/保护就近）** | **5.9** | **5.9** | **5.9** | **23.2**（↑约 3.9 倍） |
| **官方 `layout-score` tidy / compact / clearance** | 51.1 / 85.3 / 100 | 51.1 / 85.3 / 100 | 42.8 / 85.3 / 100 | **62.3 / 85.3 / 100** |
| **官方 `pcb check` errors / warnings / total** | 1 / 187 / 188 | 4 / 189 / 190 | 30 / 255 / 256 | 4 / 189 / 190 |
| **官方 `pcb check` decapTooFar** | 14 | 14 | 14 | **12** |
| **原生 `DRC` total（Clearance / Connection）** | **12（10 / 2）** | 17（15 / 2） | **246（188 / 58）** | 27（17 / 10）（注2） |

注 1：`layout-lint` 的 0–100 标量在本板被 ratline 交叉数压到 0（初始即 175 处交叉），四臂标量均为 0，因此应以 `overlaps/outsideOutline/tightSpacing` 子项与 `layout-score` 九维区分布局质量，不隐瞒该标量未拉开差距的事实。

注 2：**DRC 上升的真实机制**：B4 是一块已布线板（820 段已有走线、90 个过孔、铺铜）。本轮只做**布局最小验证**——按用户指定路径用 `modify --center` 移动器件，不拆除也不重布原有走线，因此移动约 3500 mil 的电容会脱离/跨过原位旧铜。任何移动了器件的方案都会产生这类增量违规：`auto-place` 12→246，`place-constrained` 12→17，自研 12→27（自研增量远小于 `auto-place`，高于仅动 1 个器件的 `place-constrained`）。后续若接 `rip-up` + 自研求解器重新布线 + `pour-rebuild`，才能验证布局对最终布线 DRC 的真实贡献，本次不提前宣称。

### 逐条约束明细（自研写回后实测值 vs 阈值）

| 约束 | 初始实测 | 官方 place-constrained | 官方 auto-place | 自研实测 | 阈值 | 自研判定 |
|---|---|---|---|---|---|---|
| C-LAY-001 去耦距离 | C6=3453.7 / C19=3677.5 | 不变 | 不变 | **C6=126.7 / C19=93.3** | ≤800 mil | ✅ |
| C-LAY-002 去耦距离 | C14=3216.5 / C15=3259.9 | 不变 | C14=3465.9 / C15=3520.2（更差） | **C14=130.5 / C15=178.2** | ≤800 mil | ✅ |
| C-LAY-003 去耦距离 | C4=3508.6 | 不变 | 不变 | **C4=96.4** | ≤800 mil | ✅ |
| C-LAY-004 回路周长 | C6 回路 7045.7 | 不变 | 不变 | **736.2** | ≤2600 mil | ✅ |
| C-LAY-005 回路周长 | C14 回路 6770.2 | 不变 | 7205.4（更差） | **833.2** | ≤2800 mil | ✅ |
| C-LAY-006 回路周长 | C4 回路 7073.0 | 不变 | 不变 | **546.9** | ≤2600 mil | ✅ |
| C-LAY-007 板边窗口 | CN3 右距 100.788 | 100.788 | 100.788 | **100.788** | 60–130 mil | ✅ |
| C-LAY-008 全局净距 | 27.766 | 28.347 | -267.241（15 对违例） | **12.002** | ≥12 mil | ✅ |

## 4. 结论与边界（诚实版）

1. **约束真正驱动布局**：官方 `place-constrained` / `auto-place` 是面向无布线板的通用启发式种子工具，不读取我们的规范表。在「电容归属 U4/U3 特定电源引脚」这一工程意图上，两者都没有把 C6/C19/C4 拉近（`place-constrained` 原样保留；`auto-place` 把小电容拉向主芯片模块，反而把 C14/C15 拉离 U4 并造成器件 bbox 重叠——重叠同时被我们脚本测得 17 对与官方 `layout-lint` 报 7 处重叠、`layout-score` 判 `blocked` 交叉验证）。
2. **锁定器件三方都遵守**：本次给 4 个锚点加锁后，官方两个基线也没有移动已锁定器件（`lockedMaxDisp=0`）；自研写回额外有**实时 `locked` 二次门禁**（`apply_layout.py` 在写前检查 `pcb list` 的 `locked`，若目标要求移动已锁定件直接 exit 2 且 0 条 modify），并有 29 项离线断言覆盖该拒绝分支。我们不宣称「官方会覆盖锁定件」这种未被数据支持的说法。
3. **写回链路精确可复现**：自研臂真机写回 `modify --center` 目标位置最大回读误差 **0.0 mil**，锁定器件漂移为空、非目标器件漂移为 0，`lock` / `save` / `doc reload` 全部成功；离线优化同 seed 两次运行 `finalPositions` 完全一致。
4. **明确边界**：
   - 首版仅平移（不改 rotation，避免锚点旋转偏移），在导入的 B4 副本上验证；原工程不动。
   - 布局优化目前只约束**同层 bbox 几何与指定去耦/回路/板边指标**，未把已有走线铜皮作为移动后避障区（所以已布线板上的旧铜产生 DRC 增量，见注 2）。
   - `layout-score` 的 `protection` 由 5.9 提升到 23.2，但仍非满分——官方该维度看的是全板保护/去耦配对（本板 B 类约束只覆盖子集 6 个器件），其余未入子集的去耦问题（如 `pcb check` 仍报 `decapTooFar=12`）仍留作后续扩大子集的空间。

## 5. 证据索引

- 总表数据：`evidence/layout/comparison.json`
- 各臂原始快照与官方报告：`evidence/layout/arms/{00_initial,01_place_constrained,02_auto_place,03_self}/`（含 `board.json`、`layout-lint.json`、`layout-score.json`、`pcb-check.json`、`pcb-drc.json`、`metrics.json`、`layout.svg`）
- 自研写回明细（含每条 `modify --center`、`lock`、`save`、`doc reload` 原始输出与回读误差）：`evidence/layout/arms/03_self/apply/apply-report.json`
- 恢复证明：`evidence/layout/arms/restore-after01/`、`restore-after02/`（位置与旋转均恢复至初始）
- 离线布局自检（29 项）：`evidence/layout/layout-tests.json`
