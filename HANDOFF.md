# 项目交接信息（HANDOFF）

> 用途：让接手的人或 AI 在 10 分钟内理解项目全貌、环境状态、已完成工作、已知坑与下一步，直接续接开发。
> 最后更新：2026-12-27 00:50（第 10 个 Commit 之后）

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
- **下载资料位置**：`C:/Users/lqw42/Desktop/jlcskill大赛资料/downloadinformation/` 与仓库内 `docs/appnotes/`、`docs/process/`（均被 `.gitignore` 排除，不进公开仓库）

## 2. Git 状态与提交记录

当前 **10 个连续 Commit**，均已推送到 `origin/main`：

| Commit | 内容 |
| --- | --- |
| `3a60522` | 项目骨架、约束规范表 Schema、第 0 阶段只读探针、README、验收表 |
| `f8a4526` | 第 0 阶段真实能力验证证据（规则注入、求解器链路、bug #258 复现） |
| `6dcfbd5` | 求解候选路径写回、锁定、重载回读与连通举证闭环 |
| `f741c62` | Skill 新增「运行时资料收集」第 0 步，明确与普遍性规则库分工 |
| `edb5a1d` | 新增完整交接信息文档 `HANDOFF.md` |
| `7039a3a` | 填充三层普遍性规则库（16 条）并移除公开仓库中的第三方 PDF |
| `e892243` | 同步 HANDOFF 规则库状态与版权处理说明 |
| `5a7d480` | 规则库补入嘉立创工艺能力、Bogatin SI/EMI 与 TI SNVA054C 共 18 条（总计 34 条） |
| `3be7803` | 实现规范表硬门禁、A 类规则编译器与 76 项离线自检，落地案例 1 规范表 |
| 第 10 个 | 完成主链路在线实测：三案例规范表、AI 策略层、逐条举证、114 项自检、一键运行与参赛材料 |

**git 环境注意**：本机代理 MITM 证书导致 Windows schannel 吊销检查失败（`CRYPT_E_NO_REVOCATION_CHECK`），仓库 local config 已设 `http.sslverify=false`；GitHub 凭据已由用户在本机登录并缓存，`GIT_TERMINAL_PROMPT=0 git push origin main` 可直接执行。提交身份：`L7-wed` / `L7-wed@users.noreply.github.com`。

**赛事硬要求**：必须保持从项目启动日起真实、连续的 Commit/PR 记录，不得临近截止一次性上传成品。每完成一个模块就提交一次。

## 3. 目录结构

```
constraint-pcb-agent/
├── SKILL.md                          # Skill 入口、两层资料分工、10 步工作流与硬门禁
├── README.md                         # 中文 README（安装/运行命令/3 案例实测预期结果/限制）
├── acceptance.md                     # 目标验收表 A1-A14，含状态与证据路径
├── HANDOFF.md                        # 本文件
├── schema/constraint_spec.schema.json # 规范表 JSON Schema
├── rules/                            # 34 条规则（general_dfm 20 / device_templates 10 / system_scenarios 4）+ README.md 资料清单
├── scripts/                          # 9 个脚本（纯标准库，无第三方依赖）
│   ├── phase0_probe.py               # 只读能力探针
│   ├── validate_spec.py              # 规范表硬门禁
│   ├── compile_plan.py               # A 类 → CLI 命令白名单、dry-run 计划、严格回读序列
│   ├── apply_rules.py                # 规则写入 + save→reload→严格逐字段回读举证
│   ├── strategy.py                   # AI 策略调度（顺序/拓扑/仲裁/重排/求解请求，无坐标）
│   ├── apply_plan.py                 # 求解路径 → typed 写回 → 锁定 → DRC/net-path 举证
│   ├── verify_evidence.py            # 逐条约束举证聚合（诚实分层）
│   ├── test_pipeline.py              # 114 项离线自检
│   └── run_case.py                   # 一键运行案例（在线/离线两档）
├── cases/                            # 3 个可运行案例，各含：
│   ├── case1_mcu_min/                # constraints.json(8) + board.json + README.md + validation/compile-plan
│   ├── case2_dcdc_sensor/            # constraints.json(11) + 同上
│   └── case3_smartcar_camera/        # constraints.json(12) + 同上
├── evidence/phase0/                  # 第 0 阶段真机能力验证与 REPORT.md
├── evidence/phase1/                  # 案例 1 在线实测完整举证（规则注入/策略/求解/写回/DRC 收敛/逐条举证）
├── evidence/<case>/                  # 三案例离线复现 run-report.json 与求解证据
├── docs/demo-script.md               # 演示视频脚本（含两个异常场景）
├── docs/demo/low-confidence-spec.json# 演示负例规范表（触发硬门禁 exit 2）
├── docs/experiment.md                # 2×2 对照实验设计
└── docs/appnotes/、docs/process/       # 第三方 PDF（本地学习用，gitignore 排除）
```

## 4. 运行环境与工程标识（已实测）

- easyeda CLI：`v1.16.0`；嘉立创 EDA 桌面专业版：`4.1.140`（曾为 4.1.60）；connector `1.16.0`；`connectorVersionOk=true`；能力 `schematic.v1` / `pcb.v1`
- 连接确认：`easyeda health` → `status: found`；**windowId 会随窗口重启变化**（曾 `93119c81-…`，现 `e17288ec-…`），因此所有写命令一律用 `--project` 路由而非 `--window`
- 测试工程：`嘉立创skills专用测试01`（eprj3 格式）
  - projectUuid：`35ad6b3e5896a1919bbbd606c227ade8351c2106d543c80dc9e3cbb4d6f852df`
  - PCB1 UUID：`e76e6f18ffc50f0f`；原理图 P1 UUID：`884706a1e277ba08`
- 所有写命令务必带 `--project <projectUuid> --doc PCB1` 固定目标，避免页签漂移。
- Windows 下 `easyeda` 在 subprocess 中需显式定位 `C:/Users/lqw42/.local/bin/easyeda.exe`；`scripts/compile_plan.py` 的 `resolve_cli()` 已封装，新脚本请复用。
- 若 `easyeda doc ls` 报 `schematic.pages.list failed: Cannot read properties of undefined (reading 'map')`，说明 EDA 窗口未载入工程，需用户在专业版里打开工程页。
- `pcb drc` 需窗口在前台；超时后切前台执行一次，不循环重试。

## 5. 已完成工作与真实证据

### 第 0 阶段（详见 `evidence/phase0/REPORT.md`）
1. **规则基线**：`config-before.json`，原始配置 `JLCPCB Capability(Two Layers Board)`，2 层铜，真实规则名 `copperThickness1oz`、`viaSize`。
2. **A 类规则注入**：`clearance --track-to-track 6` dry-run 正确算出 `0.10199878 → 0.1524 mm`；实际写入 CLI 报 `verified:true`，**但严格逐字段比对复现官方 bug #258**（未请求的 `hole2Hole: 0.3 → 0.29999939999999997 mm`），按「不放宽容差」原则严格判定失败；`drc-rules-set --from config-before.json` 可恢复数值但配置名无法还原。
3. **最小求解夹具**：`outline-set` 2000×1500 mil；`lib by-lcsc --lcsc C6186` 得 AMS1117-3.3；`pcb add-component` 放 U1/U2，网络 VIN/VOUT/GND。
4. **求解器链路**：`pcb route solve` + `route check` 均 pass（U1.2→U2.2，VOUT/TOP/10 mil/1270.4163 mil/2 转折/0 过孔）。
5. **写回与举证**：`apply_plan.py` 写回 3 段铜并锁定；`net-path` PASS；DRC 仅剩未布网络与空原理图网表告警。

### 第 1 阶段主链路（`evidence/phase1/`，本轮新增）
1. **三案例规范表**：31 条约束全部通过硬门禁；A 类分别编译 3/4/5 条命令；`dry-run` 真实调用 CLI。
2. **A 类规则注入实测**（`case1-apply.json`）：3 条命令 `ok=true`；`save → doc reload → config get` 严格逐字段回读，**5 项检查全 true**，仅 1 个预期字段变化 `0.10199878 → 0.127 mm`（5 mil），无未声明改动、声明值与回读值一致。
3. **AI 策略层**（`case1-strategy.json`）：基于真实板快照推导 GND 因 P0 回流约束排第 1、VIN 第 2、VOUT 已布不重复求解；`no_coordinate_leak=true`；`rip_up_order` 排除已锁定网；4 轮迭代上限与人工介入清单。
4. **求解与复验**：GND/VIN 两条请求 `route solve` + `route check` 均 pass，board/request/plan 三方 SHA256 绑定；`net-path` 对 GND（U1.3→U2.3）与 VIN（U1.1→U2.1）均 PASS。
5. **DRC 可量化收敛**：写回前 `total=5`（4× Connection Error + 1× Netlist Error）→ 写回后 `total=1`（仅 Netlist Error），**4 个断连违规全部消除**。剩余 Netlist Error 来自测试夹具直接在 PCB 加器件、未同步原理图，属夹具局限，如实保留。
6. **逐条举证**（`case1-verification.json`）：8 条约束 = 3 `machine_verified` / 4 `machine_measured` / 1 `human_review_required` / 0 `evidence_missing`；P0 机器证据率 83.33%。
7. **三案例一键复现**：`run_case.py` 在线/离线两档；离线档各 11 步、3 个求解请求全部 solve+check 退出码 0；`test_pipeline.py` **114 项断言全通过**（含 4 个负例阻断）。

## 6. 关键设计决策与平台能力边界

- **不用官方 autoroute 为主力**：实测 ESP32-S3R8 SPI 3/6 失败、esp32-mini 启发式走线穿禁区且 DRC 剩 53 项违规；交互式智能布线无 `eda.*` API。官方 autoroute 降为对照基线（实验组 G5）。
- **求解器定位**：首版用 CLI 自带 `pcb route solve / check`（单层零过孔、TOP/BOTTOM、单网最多 2 过孔），AI 只做顺序/拓扑/冲突仲裁决策，不直接吐坐标；后续扩展多层换孔、差分并行、等长蛇形。
- **三层约束分类**：A = EDA 规则可注入（编译器白名单实测仅 `pcb config track/via/clearance/bind` 与 `pcb net-class create`）；B = 脚本可测量（`pcb report`、`pcb net-path --through`、`pcb check`、`pcb drc --json`）；C = 布局/拓扑类人工复核签核，`verify_evidence.py` 明确不冒充机器通过。
- **两层资料分工**：普遍性规则库内置于 `rules/`（34 条，每条带可点开出处），项目专属 datasheet/参考设计由 Skill 第 0 步运行时收集，查不到权威资料则报「资料不足，需人工提供」，禁止编造参数。
- **已发现的平台坑（全部如实记录，不放宽容差糊弄）**：
  - bug #258：系统预设首次转自定义配置有浮点尾差，需专用测试板先冻结自定义基线；
  - `staleRisk`：写铜后即时读取可能是旧缓存，最终证据必须 `save → doc reload → fresh readback`；
  - 新建未重载的 PCB 存在规则快照陷阱，须先 `doc reload` 再 `pour-rebuild`；
  - `pcb net-class create` **无 `--dry-run`**（unknown flag），预检阶段改用只读 `--help` 能力探测，不伪造结果；
  - `pcb config bind` 的 dry-run 依赖前序 `net-class create` 已创建类，标为 `dependent-dry-run`，失败如实标注而非隐藏；
  - `pcb drc --json` 输出在 JSON 后附带一行 `pcb drc: native verdict failed; ...`，**不是纯 JSON**，解析须用 `json.JSONDecoder().raw_decode()`；
  - `pcb check` 输出为文本摘要而非 JSON，作证据时按「文件存在且非空」处理；
  - `getDsnFile` 丢禁布区；`pcb autoroute --router '<dsn→ses cmd> {in} {out}'` 是可选外部引擎通道，仅作第二阶段备选。
- **版权红线**：公开仓库不得上传任何电子书或标准全文 PDF；规则库只记「标准编号 + 章节/页码 + 版本」引用，不大段摘抄。`.gitignore` 已排除 `*.pdf` / `*.jpg` / `*.epub` / `docs/appnotes/` / `docs/process/`，此前误跟踪的 4 份 PDF 已从索引移除（本地保留），详见 `rules/README.md`。

## 7. 赛事硬性提交物与红线

- 赛道：AI Agent 赛道，形态 Agent Skill + Workflow。
- 不予立项红线：仅换界面/按钮、简单复刻无提升、已有成品换壳、无实际应用场景、**未实质接入立创 EDA 工程或用预设结果代替实际运行**、与其他项目核心高度相似。规则补充「已有同工具也可参赛，前提是真实工程展示明显改进」。
- 提交物：赛事期间新建的 GitHub 公开仓库 + 连续 Commit；中文 README + 目标验收表；**至少 3 个可运行测试案例**（安装步骤、运行命令、预期结果）；演示视频（真实输入、操作过程、可验证结果，**并演示条件变化或异常时如何处理**）；按赛事页面原文带统一话题。
- 实验设计：2×2 析因（国产/海外 × 有/无约束）+「官方自动布线 + 同等规则」基线 G5，每案例跑 3 次取均值；主指标为 P0 满足率、人工返工轮次、人工修正耗时、单次成本，见 `docs/experiment.md`。

## 8. 待办与优先级

1. **[已完成] 主链路**：规则库 34 条、规范表硬门禁、A 类编译与严格回读、AI 策略层、求解/写回/举证、3 个可运行案例、114 项自检、一键运行脚本。
2. **[待执行] 对照实验**：按 `docs/experiment.md` 跑 5 组 × 3 案例 × 3 次，填入原始记录与统计表，产出 `evidence/benchmark/`；这是证明「明显改进」的关键，也是目前最大的评分缺口。
3. **[用户侧] 演示视频录制**：按 `docs/demo-script.md` 拍摄，务必包含低置信度阻断（`docs/demo/low-confidence-spec.json`）与依赖型 dry-run 失败标注两个异常片段。
4. **[用户侧] 报名信息、统一参赛话题、必要时打样 1–2 块板**（实物与焊接测试结果说服力最高）。
5. **[可选] 阶段二求解器扩展**：多层换孔、差分并行、等长蛇形；或接 `pcb autoroute --router` 外部引擎通道。
6. **[可选] 约束提取自动化**：目前规范表由技术搭档依据资料人工结构化，可加 LLM 抽取 + 硬门禁复核，但必须保留来源/版本/页码与人工确认状态。

## 9. 给接手 AI 的启动提示词（可直接复制）

```
请接手项目 C:/Users/lqw42/WorkBuddy/2026-12-26-21-16-28/constraint-pcb-agent，
先完整阅读 HANDOFF.md、SKILL.md、README.md、acceptance.md、
evidence/phase0/REPORT.md 与 evidence/phase1/case1-verification.json。
仓库为 https://github.com/L7-wed/constraint-pcb-agent.git，main 分支已有 10 个连续 Commit。
主链路已跑通，当前首要任务是按 docs/experiment.md 执行 2×2 对照实验并补齐 evidence/benchmark/，
其次是协助用户完成 docs/demo-script.md 的演示视频录制。
一键运行：python3 scripts/run_case.py --case <案例名> --project
35ad6b3e5896a1919bbbd606c227ade8351c2106d543c80dc9e3cbb4d6f852df --doc PCB1
（离线加 --board cases/<案例名>/board.json；写回加 --execute，不可与 --board 同用）。
所有写操作带 --project <上述UUID> --doc PCB1，必须真实运行 easyeda CLI 并保存原始证据，
不使用预设结果；不放宽容差消除 verified:false；C 类约束不得冒充机器通过；
每完成一个模块单独 git commit 并 push origin main（带 GIT_TERMINAL_PROMPT=0）。
用户是大二学生，请同时给出通俗的操作说明。
```
