# 第 0 阶段能力验证报告（真实运行证据）

- 日期：2026-12-26
- 工程：`嘉立创skills专用测试01`（eprj3，projectUuid `35ad6b3e5896a1919bbbd606c227ade8351c2106d543c80dc9e3cbb4d6f852df`）
- 环境：easyeda CLI `v1.16.0`，嘉立创 EDA 专业版 `4.1.60`，connector `1.16.0`，`versionGate=ok`，能力 `schematic.v1` / `pcb.v1`

## 1. 规则基线读取（通过）

`pcb config get` → `config-before.json`：原始配置名 `JLCPCB Capability(Two Layers Board)`，2 层铜，规则名 `copperThickness1oz`、`viaSize` 等均真实存在，网络类与 netRules 为空。

## 2. A 类规则注入与严格回读（部分通过，发现平台缺陷）

- `clearance --name copperThickness1oz --track-to-track 6 --dry-run` → `clearance-dryrun.json`，正确算出变更 `Track→Track: 0.10199878 → 0.1524 mm`（6 mil）。
- 实际写入 → `clearance-write.json`，CLI 返回 `ok:true, verified:true`。
- `save → doc reload → config get` → `config-after.json`，配置名变为 `自定义配置`。
- **严格逐字段差分发现 26 处差异**，其中关键未请求变更：`Spacing.Other Spacing.otherClearance.form.hole2Hole: 0.3 → 0.29999939999999997 mm`（绝对差约 6e-7 mm，远超 `8×Number.EPSILON` 容差），复现了官方 bug #258。按「不放宽容差消除红灯」原则，**首次系统预设转自定义配置的严格回读判定为失败**。
- `drc-rules-set --from config-before.json` → `restore.json`：规则数值可完整恢复，但配置名仍为「自定义配置」，无法还原为系统预设名。

**结论**：规则注入入口可用，但必须在专用测试板上建立自定义配置夹具并冻结基线后，再做正式规则回归；不得在要求严格还原的原板上做首次初始化写入。

## 3. 板快照与最小求解夹具（通过）

- `pcb outline-set` 建立 2000×1500 mil 矩形板框 → `outline.json`（`allInside:true`）。
- `lib by-lcsc --lcsc C6186` 解析出真实器件 AMS1117-3.3（SOT-223-3，libraryUuid `0819f05c...`，uuid `9f9c6cb4...`）→ `lcsc-c6186.json`。
- `pcb add-component` 放置 U1、U2 各 4 焊盘，3 个网络（VIN/VOUT/GND）分配成功且 `bindingVerified:true` → `add-u1.json`、`add-u2.json`。
- `save → doc reload → pcb dump --include-copper` → `board-fixture.json`（2 器件、板框 polygon、规则与铜清单完整）。
- `pcb list --include-pads` → `components.json`，确认焊盘 `RECT` 形状与 `padNumber`/`net` 可读。

## 4. 离线求解器与独立复验（通过）

- 请求：`route-request.json`（`VOUT` 网、TOP 层、10 mil 线宽、`U1.2 → U2.2`、step 5 mil、maxDetour 200 mil、maxStates 100000）。
- `pcb route solve` → `plan.json` + `plan.svg`：**pass**，退出码 0。
- `pcb route check` → `check.json` + `check.svg`：**pass**，退出码 0，独立复验端点、网、层、线宽、45° 转向与整段净距。

这说明「真实板快照 → 离线求解 → 独立复验」的求解器主链路在当前环境真实可用，可作为 AI 策略层之下的数据契约基础。

## 5. 新发现：外部路由引擎通道

`pcb autoroute --help` 显示支持 `--router '<dsn→ses command> {in} {out}'`（或 `FREEROUTING_CMD`），即官方导出 Specctra DSN、运行外部引擎、导入 SES 并执行 DRC。已知限制：`getDsnFile` 会丢弃禁布区，因此该通道适合作为第二阶段可选落地路径，首版仍以 `route solve/check` + typed action 写回为准。

## 6. 第 0 阶段结论

| 能力 | 结论 |
| --- | --- |
| 环境与连接 | 通过 |
| 规则基线读取与严格回读 | 通过（基线已冻结） |
| 系统预设转自定义配置 | **严格判定失败**（bug #258 浮点尾差），需在专用夹具上初始化 |
| 规则恢复 | 数值通过，配置名不可还原 |
| 板快照与求解器链路 | 通过 |
| 候选路径 typed 写回与持久化 | 待第 0.5 阶段验证 |

下一步：把 `plan.json` 候选路径转成 typed action 写回测试板，执行 `save → doc reload → fresh readback → pcb drc --json`，验证写回与持久化闭环。
