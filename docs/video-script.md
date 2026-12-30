# 项目演示视频脚本与录制清单（目标时长 4～6 分钟）

#嘉立创EDA AI生态热身赛

> 赛事要求对照：
> 1. **使用场景**：目标用户、场景与要解决的问题（赛段 1）。
> 2. **操作演示**：真实输入、操作过程、可核验结果，以及条件变化或异常时的处理（赛段 2～5，含工况变化、无风险边界、不可自动修复项）。
> 3. **完成情况**：对照立项目标说明已实现功能、现有限制及复现方法（赛段 6）。
> 4. **发布规范**：发布平台不限（推荐 B 站或哔哩哔哩/立创开源视频专区，需评审期间正常可访问、不要求露脸）；**视频发布话题或简介必须完整保留统一参赛话题：`#嘉立创EDA AI生态热身赛`**。

## 录制前准备

- 电脑已安装嘉立创EDA专业版桌面客户端（`lceda-pro` v4.1.148），Python 3.10+ 可用。
- 克隆仓库：`git clone https://github.com/jiumeng55/powerdomain-guard.git`，进入目录。
- 屏幕分辨率建议 1920×1080，终端字号调大到 18pt 以上方便评委看清 JSON 字段；打开嘉立创EDA专业版客户端与 VS Code/记事本各一窗。
- 若录屏需展示桌面客户端在线修复，运行 `python scripts/live_verify.py` 时窗口会自动弹出并执行（脚本结束会自动关闭该窗口并恢复快照）。

---

## 分镜脚本

### 赛段 1：用户场景与痛点（0:00–0:50）
- **画面**：展示 `README.md` 顶部与「场景痛点」段，随后切到立创开源活动页或自己手绘的电源域框图。
- **旁白（参考）**：
  > “大家好，我参加的是嘉立创EDA AI生态热身赛 AI Agent 赛道，项目是 PowerDomain Guard——电源域倒灌与时序安全 Agent。在做 USB 充电加锂电池、再加 3.3V LDO 给 MCU 供电的板子时，工程师最常踩的一个坑是：I²C 上拉电阻误接到了 5V，或者 USB 串口芯片的 5V 发送脚直连了 3.3V 单片机。芯片自带 ERC/DRC 只查短路和悬空，查不出‘3.3V 掉电、5V 还活着’这种动态工况下，电流经上拉电阻和芯片内部 ESD 二极管倒灌供电的问题。更危险的是如果把 0Ω 电阻误跨在 USB 5V 和电池正极之间，会直接绕过充电芯片。”

### 赛段 2：真实工程与离线分析演示（0:50–2:00）
- **画面**：
  1. 在嘉立创EDA专业版中打开 `fixtures/A_typec_liion_fault/.../*.eprj3`，展示原理图上的 USB-C、TP4056、XB7608A 保护、ME6211 LDO、ATtiny13A MCU 和 AT24C02 EEPROM，指出 `R5/R6` 上拉到 5V 与 `R7` 跨在 VBUS 和 BAT+ 之间。
  2. 切到终端，输入真实命令：
     ```bash
     python -m powerdomain_guard analyze fixtures/A_typec_liion_fault -o a_report.json
     ```
- **可核验结果**：打开 `a_report.json`（或屏幕滚动显示）中的 `summary`（5 工况、10 条风险记录）与 `findings` 里的 `R5/R6`（跨域上拉到 `+3V3`）、`R7`（`USB_TO_BATTERY_DIRECT` 与 `BATTERY_TO_USB_BACKFEED`），展示 `path` 路径数组与 `explanation_zh`。
- **旁白要点**：强调所有结论来自直接解析 EDA 的 `.esch2` 源文件并重建引脚网络，阻值（1kΩ、0Ω）读自器件库属性；可以展示 `fixtures/parser_verification.json`，说明离线解析与官方 CLI `getNetlistFile` 网表 158 个引脚 0 差异。

### 赛段 3：条件变化（多供电工况切换）与负样本零误报（2:00–2:50）
- **画面**：在终端运行：
  ```bash
  python scripts/run_case_suite.py
  ```
- **操作讲解（对照输出）**：
  - 展示 `TC-02`：负样本工程 C（上拉正确接 3.3V、无 USB-BAT 桥接）在 5 个工况下 **0 误报**。
  - 解释 5 个工况的具体含义：双电源正常上电、只插 USB 不装电池、只装电池拔掉 USB、后级 3.3V 稳压器关断未输出、USB VBUS 欠压到 3.2V。
  - 展示 `TC-03`：A/B 注入的 6 项核心缺陷全部检出（检出率 100%，超过立项指标 90%）。

### 赛段 4：闭环修复 + 异常/限制边界演示（2:50–4:20）
- **画面**：
  1. 运行离线修复 CLI 或展示一键套件 `TC-04`：自动修复目标消除率 **100%**、正常供电连通性保持 `True`；说明 `R5/R6` 被改接到 `+3V3`，`R7` 桥接被移除，改后再算一遍风险清零。
  2. **重点演示“正常供电不丢失”**：`supply_connectivity` 中 `BAT+`、`+3V3` 的 `powered_before` 与 `powered_after` 均为 `true`。
  3. **展示不可自动修复的异常边界（诚实能力范围）**：打开 `tests` 或运行 B 夹具的 Agent：
     ```bash
     python -m powerdomain_guard agent "检查 CH340 串口 B 板的倒灌并执行自动修复"
     ```
     展示输出中 `U1`（CH340 TXD 推挽）仍为 `auto_supported=false`，`remaining_manual_advice` 给出“需加电平转换器或限流电阻”的建议，而 `R3`（RESET 上拉）已被自动改轨消除。
  4. **演示真实桌面客户端在线 Source 修改与回滚**：运行
     ```bash
     python scripts/live_verify.py
     ```
     展示嘉立创EDA窗口自动打开工程、修改原理图引线网络/删除桥接器件、重新导出官方网表并跑 DRC（终端输出 0/0 错误、100% 消除、快照恢复 SHA256 哈希一致）。

### 赛段 5：Agent 宿主与模型兼容实测展示（4:20–5:10）
- **画面**：打开 `docs/model-compatibility.md` 和 `eval_results/model_eval_*.json` 文件。
- **讲解**：
  - 说明模型只做任务参数提取和中文报告解释，安全判定由确定性求解器完成，且有防幻觉校验（若模型编造不存在的 `R99` 位号会被 `verify_report_grounding` 拦截，演示单测 `tests.test_agent_workflow`）。
  - 展示同一 `scripts/eval_samples.json` 在同一 commit 上实测通过的厂商清单（月之暗面 Kimi、阿里通义千问 Qwen、Google Gemma 等以实际落盘 JSON 为准），包括每条样例的 `prompt`、模型原始 JSON 输出、`model_version_fingerprint` 与 `llm_call_records` 中的耗时和原始回复。

### 赛段 6：完成情况对照、现有限制与复现方法（5:10–5:50）
- **画面**：展示 `docs/acceptance.md` 目标验收表。
- **旁白总结要点**：
  - **已实现**：电源域图建模、5 工况倒灌与桥接求解、`.eprj3` 与 CLI 双接入、跨域上拉与桥接的闭环改网及 DRC 复验、快照回滚、WorkBuddy Skill 与多模型接入。
  - **现有限制**（如实说明）：推挽跨电平直连不会自动插芯片（只给选型与拓扑建议）；LDO 反向漏电按忽略处理；自动移除桥接仅限 ≤1Ω 跨接桥，避免误删限流电阻。
  - **复现方法**：观众只需克隆仓库，离线直接 `python scripts/run_case_suite.py`；装有嘉立创EDA专业版的电脑可再跑 `python scripts/live_verify.py` 与 `scripts/build_fixtures.py`。
  - **结尾口播/字幕**：附上话题 **`#嘉立创EDA AI生态热身赛`**，提醒观众检查视频发布简介中也包含完整话题。

---

## 发布后自检清单

- [ ] 视频链接在未登录状态下也可正常播放（评审期间持续可访问）。
- [ ] 视频简介/话题中包含完整字符串 **`#嘉立创EDA AI生态热身赛`**（注意“EDA”和“AI”之间有空格，与官方页面“复制话题”按钮一致）。
- [ ] 视频时长、清晰度足够评委看清终端中的位号（R5/R6/R7 等）与 `passed=True`。
- [ ] 如果作品提交平台有单独字段填写演示视频链接，提交前在浏览器中实测打开链接。
