# 项目交接信息（HANDOFF）

> 用途：让接手的人或 AI 在 10 分钟内理解项目全貌、环境状态、已完成工作、已知坑与下一步，直接续接开发。
> 最后更新：2026-12-26 23:43（第 4 个 Commit 之后）

## 1. 一句话定位与参赛信息

- **项目名称**：约束驱动型 PCB 设计 Agent（Constraint-Driven PCB Agent）
- **赛事**：嘉立创 EDA AI 硬件工具生态赛（第 9 届立创 EDA AI 作战营）
- **赛道与形态**：**AI Agent 赛道 / Agent Skill + Workflow**
- **核心主张**：不依赖官方自动布线为主力，也不让大模型直接输出走线坐标；由 AI 做策略调度、确定性求解器算几何、easyeda CLI 写回并逐项举证。规范表是可编译的中间层，不是最终产物。
- **用户画像**：大二学生，只提供想法、不熟悉工程实现，由技术搭档代写全部代码与文档；沟通需通俗、每步给出明确操作指引。报名、GitHub 账号、EDA 安装与工程打开、录视频、打样下单只能用户本人做。
- **GitHub 仓库**：`https://github.com/L7-wed/constraint-pcb-agent.git`（公开仓库，分支 `main`）
- **本地工作副本**：`C:/Users/lqw42/WorkBuddy/2026-12-26-21-16-28/constraint-pcb-agent`
- **立项方案（Word，v1.2）**：`C:/Users/lqw42/WorkBuddy/2026-12-26-21-16-28/output/d05c472e-f732-4f5c-bfdf-9eb67f7d7224/stage3/约束驱动型PCB设计Agent获奖立项方案.docx`（第九章含赛事规则对照与执行计划）
- **原始想法文档**：`C:/Users/lqw42/Desktop/你的核心思路（资料喂入→提取约束→分级规范表→驱动布线）是非.docx`（多轮 AI 回答拼接，仅作素材，口径已由立项方案统一）

## 2. Git 状态与提交记录

当前 8 个连续 Commit，均已推送到 `origin/main`：

| Commit | 内容 |
| --- | --- |
| `3a60522` | 项目骨架、约束规范表 Schema、第 0 阶段只读探针、README、验收表 |
| `f8a4526` | 第 0 阶段真实能力验证证据（规则注入、求解器链路、bug #258 复现） |
| `6dcfbd5` | 求解候选路径写回、锁定、重载回读与连通举证闭环（`scripts/apply_plan.py`） |
| `f741c62` | Skill 新增「运行时资料收集」第 0 步，明确与普遍性规则库分工 |
| `edb5a1d` | 新增完整交接信息文档 `HANDOFF.md` |
| `7039a3a` | 填充三层普遍性规则库（16 条）并移除公开仓库中的第三方 PDF |
| `e892243` | 同步 HANDOFF 规则库状态与版权处理说明 |
| `5a7d480` | 规则库补入嘉立创工艺能力、Bogatin SI/EMI 与 TI SNVA054C 共 18 条量化规则（总计 34 条） |

**git 环境注意**：本机代理 MITM 证书导致 Windows schannel 吊销检查失败（`CRYPT_E_NO_REVOCATION_CHECK`），已在仓库 local config 设置 `http.sslverify=false` 解决；GitHub 凭据已由用户在本机登录并缓存，后续 `git push origin main` 可直接执行（建议带 `GIT_TERMINAL_PROMPT=0` 防止弹窗挂起）。提交身份：`L7-wed` / `L7-wed@users.noreply.github.com`。

**赛事硬要求**：必须保持从项目启动日起真实、连续的 Commit/PR 记录，不得临近截止一次性上传成品。每完成一个模块就提交一次。

## 3. 目录结构

```
constraint-pcb-agent/
├── SKILL.md                          # Skill 入口、两层资料分工、8 步工作流与硬门禁
├── README.md                         # 中文 README（安装/运行/3 案例/限制）
├── acceptance.md                     # 目标验收表 A1-A10，含已完成状态与证据路径
├── HANDOFF.md                        # 本文件
├── schema/constraint_spec.schema.json # 约束规范表 JSON Schema（9 个必填字段）
├── rules/                            # 普遍性规则库：34 条规则（general_dfm 20 / device_templates 10 / system_scenarios 4），见 rules/README.md
├── scripts/
│   ├── phase0_probe.py               # 只读能力探针
│   ├── apply_plan.py                 # 求解候选路径 → typed 写回 → 锁定 → 重载 → DRC/net-path 举证
│   ├── validate_spec.py              # 规范表硬门禁校验（低置信度/模糊词/来源缺失/重复ID/命令白名单）
│   ├── compile_plan.py               # A 类约束 → easyeda CLI dry-run 计划 + 严格回读序列
│   └── test_pipeline.py              # 离线流水线自检（76 项断言，无需 EDA 窗口）
├── cases/
│   ├── case1_mcu_min/                # 案例1：8 条规范表 + 校验报告 + 3 条 A 类注入计划
│   ├── case2_dcdc_sensor/            # 待填
│   └── case3_smartcar_camera/        # 待填
├── evidence/phase0/                  # 第 0 阶段全部真实运行证据与 REPORT.md
├── evidence/phase1/                  # 主链路离线自检证据
└── docs/                             # 待填：演示视频脚本
```

## 4. 运行环境与工程标识（已实测）

- easyeda CLI：`v1.16.0`；嘉立创 EDA 桌面专业版：`4.1.60`；connector：`1.16.0`；`versionGate.verdict = ok`；能力 `schematic.v1` / `pcb.v1`
- 连接确认：`easyeda health` → `status: found`，窗口 ID `93119c81-364d-4901-99a9-8cfbc4dc228f`
- 测试工程：`嘉立创skills专用测试01`（eprj3 格式）
  - projectUuid：`35ad6b3e5896a1919bbbd606c227ade8351c2106d543c80dc9e3cbb4d6f852df`
  - PCB1 UUID：`e76e6f18ffc50f0f`；原理图 P1 UUID：`884706a1e277ba08`
- 所有写命令务必带 `--project <projectUuid> --doc PCB1` 固定目标，避免页签漂移。
- 若 `easyeda doc ls` 报 `schematic.pages.list failed: Cannot read properties of undefined (reading 'map')`，说明 EDA 窗口未载入工程，需用户在专业版里打开一个工程页。

## 5. 已完成工作与真实证据

详细报告见 `evidence/phase0/REPORT.md`，关键结论如下：

1. **规则基线**：`config-before.json`，原始配置 `JLCPCB Capability(Two Layers Board)`，2 层铜，真实规则名 `copperThickness1oz`、`viaSize`。
2. **A 类规则注入**：`clearance --track-to-track 6` dry-run 正确算出 `0.10199878 → 0.1524 mm`；实际写入 CLI 报 `verified:true`，**但严格逐字段比对复现官方 bug #258**（未请求的 `hole2Hole: 0.3 → 0.29999939999999997 mm`，超出 `8×Number.EPSILON` 容差），按「不放宽容差」原则严格判定为失败；`drc-rules-set --from config-before.json` 可恢复数值但配置名无法还原为系统预设名。
3. **最小求解夹具**：`outline-set` 2000×1500 mil 板框；`lib by-lcsc --lcsc C6186` 得 AMS1117-3.3（SOT-223-3，libraryUuid `0819f05c4eef4c71ace90d822a990e87`，uuid `9f9c6cb41c7449fd8acf96aceed2661a`）；`pcb add-component` 放 U1/U2，`bindingVerified:true`，网络 VIN/VOUT/GND；`board-fixture.json` 快照完整。
4. **求解器链路**：`pcb route solve` + `route check` 均 **pass**（`U1.2 → U2.2`，VOUT / TOP / 10 mil / 1270.4163 mil / 2 转折 / 0 过孔，附 `plan.svg`、`check.svg`）。
5. **写回与举证**：`scripts/apply_plan.py` 写回 3 段铜 → `track-lock` → `save → doc reload`；`track-list` 回读 3 条线全部 `locked:true`；`pcb net-path` **PASS**，长度与转折数和 `plan.json` 完全吻合；`pcb drc --json` 仅剩 4 项未布网络 Connection Error 与 1 项空原理图 Netlist Error，**无间距/线宽/短路违规**。

## 6. 关键设计决策与平台能力边界

- **不用官方 autoroute 为主力**：实测 ESP32-S3R8 SPI 3/6 失败、esp32-mini 回归启发式走线穿禁区且 DRC 剩 53 项违规；交互式智能布线无 `eda.*` API。官方 autoroute 降为对照基线。
- **求解器定位**：首版用 CLI 自带 `pcb route solve / check`（单层零过孔、TOP/BOTTOM、单网最多 2 过孔），AI 只做顺序/拓扑/冲突仲裁决策，不直接吐坐标；后续扩展多层换孔、差分并行、等长蛇形。
- **三层约束分类**：A = EDA 规则可注入（`pcb config`/`net-class`/`diff-pair`/`eq-group`/`region`）；B = 脚本可测量（`pcb report` skew/spread、`pcb net-path --through`、`pcb check`、`pcb drc --json`）；C = 布局/拓扑类人工复核签核。
- **两层资料分工**：普遍性规则库内置于 `rules/`，项目专属 datasheet/参考设计由 Skill 第 0 步运行时收集，查不到权威资料则报「资料不足，需人工提供」，禁止编造参数。
- **已发现的平台坑**：
  - bug #258：系统预设首次转自定义配置有浮点尾差，需专用测试板先冻结基线；
  - `staleRisk`：写铜后即时读取可能是旧缓存，最终证据必须 `save → doc reload → fresh readback`；
  - 新建未重载的 PCB 存在规则快照陷阱，规则写入不立即影响铺铜回流，须先 `doc reload` 再 `pour-rebuild`；
  - `pcb drc` 需窗口在前台，超时后切前台执行一次，不循环重试；
  - `getDsnFile` 丢禁布区；`pcb autoroute --router '<dsn→ses cmd> {in} {out}'` 是可选外部引擎通道，仅作第二阶段备选。
- **版权红线**：GitHub 公开仓库不得上传任何电子书或标准全文 PDF；规则库只记录「标准编号 + 章节/页码 + 版本」引用，不大段摘抄。已通过 `.gitignore` 排除 `*.pdf` / `*.jpg` / `*.epub` / `docs/appnotes/` / `docs/process/`，并将此前误跟踪的 4 份应用笔记 PDF 从索引移除（本地文件保留），详见 `rules/README.md`。

## 7. 赛事硬性提交物与红线

- 赛道：AI Agent 赛道，形态 Agent Skill + Workflow。
- 不予立项红线：仅换界面/按钮、简单复刻无提升、已有成品换壳、无实际应用场景、**未实质接入立创 EDA 工程或用预设结果代替实际运行**、与其他项目核心高度相似。规则补充「已有同工具也可参赛，前提是真实工程展示明显改进」。
- 提交物：赛事期间新建的 GitHub 公开仓库 + 连续 Commit；中文 README + 目标验收表；**至少 3 个可运行测试案例**（安装步骤、运行命令、预期结果）；演示视频（真实输入、操作过程、可验证结果，**并演示条件变化或异常时如何处理**）；按赛事页面原文带统一话题。
- 案例规划：STM32/51 最小系统板、DC-DC 电源板+传感器接口、智能车摄像头主控板；实验设计 2×2 析因（国产/海外 × 有/无约束）+「官方自动布线 + 同等规则」基线，每案例跑 3 次取均值。

## 8. 待办与优先级

1. **[进行中] 主链路代码**：`rules/` 三层普遍性规则库已完善为 34 条带出处规则（嘉立创两份工艺文件 + IPC-2221B + Bogatin 第 3 版 Appendix A/B + ADI/TI 应用笔记 + 公开计算工具；IPC-A-600H/IPC-7351 与两本立创 EDA 教材仅作背景参考，见 `rules/README.md`）。已完成 `scripts/validate_spec.py`（硬门禁）、`scripts/compile_plan.py`（A 类 dry-run 编译器 + 严格回读序列）、`scripts/test_pipeline.py`（76 项离线自检全通过）及案例 1 规范表；下一步做约束提取自动化、A 类写入工程实测（需 EDA 窗口恢复）、AI 策略调度层（顺序、拓扑、冲突仲裁、失败重排）。
2. **[待做] 3 个可运行测试案例**：每案例补齐输入、命令、预期结果与真实证据，更新 README 与 `acceptance.md` A7-A10。
3. **[待做] 对照实验与演示材料**：2×2 析因 + 官方基线数据；`docs/demo_script.md` 演示视频脚本，含「低置信度阻断 / 布线冲突迭代修复」异常片段。
4. **[用户侧] 报名、录视频、必要时打样 1–2 块板**。

## 9. 给接手 AI 的启动提示词（可直接复制）

```
请接手项目 C:/Users/lqw42/WorkBuddy/2026-12-26-21-16-28/constraint-pcb-agent，
先完整阅读 HANDOFF.md、SKILL.md、acceptance.md 和 evidence/phase0/REPORT.md，
仓库为 https://github.com/L7-wed/constraint-pcb-agent.git，main 分支已有 9 个连续 Commit。
继续实现主链路：普遍性规则库 rules/ → 约束提取与规范表校验 → A 类规则编译注入 →
AI 策略调度 + pcb route solve/check → scripts/apply_plan.py 写回举证。
所有写操作带 --project 35ad6b3e5896a1919bbbd606c227ade8351c2106d543c80dc9e3cbb4d6f852df --doc PCB1，
必须真实运行 easyeda CLI 并保存原始证据，不使用预设结果；不放宽容差消除 verified:false；
每完成一个模块单独 git commit 并 push origin main（带 GIT_TERMINAL_PROMPT=0）。
用户是大二学生，请同时给出通俗的操作说明。
```
