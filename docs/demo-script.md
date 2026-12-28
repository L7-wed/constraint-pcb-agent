# 演示视频脚本

赛事要求：须展示**真实输入、操作过程、可验证结果**，并**演示条件变化或异常时如何处理**。
建议时长 6–8 分钟，全程实拍 CLI 与 EDA 工程窗口，不用动画或预设截图冒充运行结果。

## 拍摄前准备

1. 打开嘉立创 EDA 专业版，载入测试工程 `嘉立创skills专用测试01` 的 `PCB1` 页。
2. 终端进入仓库根目录，先执行 `easyeda health` 拍到 `status=found`、`connectorVersionOk=true`。
3. 把 `easyeda` 与 `python3` 都调到可清晰录屏的字号；准备两个窗口左右分屏（终端 + EDA 工程）。

## 分段脚本

### 0:00–0:40 问题与定位（口播，不操作）
- 一句话：「AI 直接画 PCB 容易把工程约束丢掉；我们把约束做成可编译、可举证的规范表。」
- 镜头给 `README.md` 的三层架构表与 `rules/README.md`、`rules/INDEX.md`，说明 127 条规则按七大工程域排布，每条都带标准编号/章节/版本与适用条件。
- 明确说清边界：Solver 算几何，AI 只做策略，项目不声称「零错误」。

### 0:40–1:40 真实输入与硬门禁（操作）
```bash
python3 scripts/run_case.py --case case1_mcu_min --project <工程UUID> --doc PCB1
```
- 拍到 `run-report.json` 中 `ok=true`、编译 3 条、求解请求与独立复验全绿。
- 打开 `cases/case1_mcu_min/constraints.json`，指给评审看每条的 `source` / `quantified_rule` / `confidence` / `verify_command`。

### 1:40–3:00 规则注入与严格回读（操作，核心举证）
```bash
python3 scripts/apply_rules.py --plan cases/case1_mcu_min/compile-plan.json \
  --project <工程UUID> --doc PCB1 --out evidence/phase1/case1-apply.json --execute
```
- 现场打开 `case1-apply.json`，展示 5 项检查全 `true` 与 `diffs` 只有 1 个预期字段 `0.10199878 → 0.127 mm`。
- 口播强调：`save → doc reload → fresh readback`，容差固定 1e-9，不放宽去消除 `verified:false`（bug #258）。

### 3:00–4:30 AI 策略 → 求解器 → 独立复验（操作）
```bash
python3 scripts/strategy.py --spec cases/case1_mcu_min/constraints.json \
  --board evidence/phase1/board-case1.json \
  --out evidence/phase1/case1-strategy.json --emit-requests evidence/phase1/requests
python3 scripts/solver.py solve --board evidence/phase1/board-case1.json \
  --from evidence/phase1/requests/REQ-001.json --out evidence/solver/solver-GND.json
easyeda pcb route check --board evidence/phase1/board-case1.json \
  --from evidence/phase1/requests/REQ-001.json \
  --plan evidence/solver/solver-GND.json --out evidence/solver/official-check-GND.json
```
- 打开 `case1-strategy.json`，指出 `no_coordinate_leak=true`：AI 只出顺序（GND 因 P0 回流约束排第 1）和请求参数，不出坐标。
- 展示 `solver-GND.json` 里的 `boardSha256` / `requestSha256` 与 `official-check-GND.json` 的 `planSha256`，说明**自研求解出的路径由官方 `route check` 独立判 pass**，三方哈希绑定、可复现。
- 打开 `solver-GND.svg` 预览，让评审看到路径是真实算出来的。
- 加分镜头（约 30 秒）：打开 `evidence/solver/via-demo/`，说明 TOP 层被贯穿阻挡时官方 `route solve` 返回 `incomplete`，而自研 `solver.py --allow-vias` 用 2 个焊盘外过孔换到 BOTTOM 层绕通，点出「自研求解器超越官方端点对求解器」的实证；再打开 `evidence/solver/live/REPORT.md`，展示这条双层路径已真机写回 5 段 track + 2 个过孔、原生 DRC 零新增违规、随后完整恢复基线。
- 加分镜头（约 30 秒）：打开 `evidence/solver/ripup/REPORT.md` 与 `batch-contention.json`，展示真实多网冲突：第 1 轮 P2 抢先占据唯一通道导致 P0 回流网失败 → 逆序 rip-up 2 个 P2 网（11 个障碍）→ 第 2 轮 P0 优先重排、3/3 全通；再点出 `independent-check.json` 与 `REQ-GND-official-check.json`，说明官方 `route check` 还曾抓出「无网络散热焊盘漏判」的缺陷并已修复。

### 4:30–5:40 写回、连通与 DRC 收敛（操作，最有说服力的对比）
```bash
# 写回前 DRC
easyeda pcb drc --json --project <工程UUID> --doc PCB1
# 写回 GND/VIN（见 run_case.py --execute 档）
# 写回后 DRC
easyeda pcb drc --json --project <工程UUID> --doc PCB1
```
- 拍到写回前 `total=5`（4× Connection Error），写回后 `total=1`（仅 Netlist Error）。
- 打开 `apply-GND.json` / `apply-VIN.json` 的 `net-path` 段，展示两条 `PASS`。
- 现场打开 `case1-verification.json`，展示 8 条约束逐条状态、P0 机器证据率 83.33%，并**主动指出** 1 条 C 类标为 `human_review_required`、剩余 Netlist Error 属夹具局限。

### 5:40–7:00 异常场景（赛事明确要求，必拍）
按顺序演示两个真实异常，展示系统如何阻断/迭代，而不是一路绿灯：

**异常 1：低置信度约束阻断**
```bash
python3 scripts/validate_spec.py --spec docs/demo/low-confidence-spec.json
```
- 演示把某条 `confidence` 改成 0.6，拍到 `exit 2` 与错误「置信度 0.6 < 0.85，强制阻断转人工复核」。
- 口播：「查不到权威资料的器件，Skill 明确要求人工提供 datasheet，禁止凭模型记忆编参数。」

**异常 2：条件变化 / 依赖型失败如实标注**
```bash
python3 scripts/run_case.py --case case3_smartcar_camera \
  --project <工程UUID> --board cases/case3_smartcar_camera/board.json
```
- 打开 `cases/case3_smartcar_camera/compile-plan.json`，指出两条如实记录：
  - `net-class create` 无 `--dry-run` → 标 `help-probe`，不伪造 dry-run 结果；
  - `config bind` 依赖前序类创建 → 标 `dependent-dry-run`，失败不隐藏。
- 再打开 `case1-strategy.json` 的 `rip_up_order` 与 `iteration_policy`，说明「失败按优先级逆序重排、不拆已锁定 P0 铜、最多 4 轮、不收敛输出人工介入清单」。

### 7:00–7:30 收尾
- 跑 `python3 scripts/check_rules.py --write-index`、`python3 scripts/test_pipeline.py` 与 `python3 scripts/test_solver.py && python3 scripts/test_layout.py`，拍到 127 条规则校验通过、440 + 34 + 73 项断言全通过。
- 口播总结：规范表可编译、求解可独立复验、写回可严格回读、违规可量化收敛、异常可阻断留痕。
- 给出仓库地址与连续 Commit 记录（画面切到 GitHub 提交历史）。

## 录制注意事项

- 不要剪辑掉失败与报错：异常演示恰恰是得分点。
- 每个结论都让评审看到原始 JSON 文件，而不是 PPT 上的总结表格。
- 视频简介按赛事页面要求填写统一参赛话题。
