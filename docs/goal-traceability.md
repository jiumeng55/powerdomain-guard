# 立项目标逐句追溯表（简述承诺 → 代码实现 → 可复现测试）

#嘉立创EDA AI生态热身赛

本表把报名立项提交的「项目目标简述」原文中的关键承诺逐条拆开，给出**对应代码模块/函数**与**验证测试编号**，便于官方「AI 逐项比对立项目标与运行证据」或人工审核直接定位核验。

## 1. 功能与工程承诺追溯

| 立项简述原文承诺 | 对应代码实现 | 验证测试 / 证据 | 当前状态与实测指标 |
| --- | --- | --- | --- |
| **① 电源域建模**：「从原理图识别 USB VBUS、电池、LDO/DC-DC、充电与保护 IC、肖特基二极管、串联电阻与上拉网络，构建网络-电源轨-负载域有向图」 | `device_kb.py`（`DeviceKB._classify`，支持 TP4056 充电、XB7608A 保护、ME6211 LDO、MT3608 Boost、开关、电感、二极管/LED、阻容与 IC）；`power_graph.py`（`build_power_graph` 构建 `Branch` 有向支路与上拉/桥接标记） | TC-01、C2（`tests/test_power_graph.py`）、TC-09 | 达成：A–E 五个真实 `.eprj3` 工程器件角色与支路全部按预期建模 |
| **② 多工况倒灌搜索**：「模拟 USB 单供电、电池单供电、双电源同插、单路稳压器未使能/掉电、上下电时序偏移等工况，追踪经上拉电阻、推挽输出、保护二极管通路的跨域电流路径，结合串联阻抗与二极管压降估算风险电流并分级」 | `scenarios.py`（`build_scenarios` 5 类基础工况，`compute_energized_rails` 不动点充能，欠压按 dropout 计算）；`analyzer.py`（`_find_paths` 方向约束路径枚举、二极管压降扣除、R_total 保守电流估算、Critical/High/Warn 分级） | TC-02、TC-03、C3（`tests/test_backfeed_cases.py`） | 达成：ground_truth 正样本 **8/8 = 100%**（要求 ≥90%），负样本 C 5 工况 **0 误报**（要求 ≤10%） |
| **③ 上电时序与 EN 约束核查（分压阈值、PG 级联与下游依赖）**：简述原文「检查 EN 分压阈值、PG 级联与下游电源依赖」 | `scenarios.py`（`compute_en_voltage` 节点导纳方程精确计算分压、使能门限 `EN_VIH_SIM_V=1.2V`、上游轨失电导致下游 EN 失压级联关断）；`analyzer.py`（`_check_en_constraints`：`FLOATING_ENABLE`、`EN_DIVIDER_THRESHOLD_LOW`、`EN_CROSS_DOMAIN_USB_DEPENDENCY`） | **TC-08**、C6（`tests/test_en_and_boost.py`）；夹具 D（官方 CLI 生成的真实 `.eprj3`） | **2026-12-31 补齐达成**（此前仅做了悬空 EN 检查，本次审计发现后已补全）：100k/10k 分压实测计算 `V_EN=0.455V` 并定位上拉电阻 `R5`；USB 在位 `+3V3_BAT` 零倒灌 vs 拔 USB 级联掉电倒灌动态反事实成立 |
| **④ 证据化报告与闭环修复**：「经用户确认后自动生成修复（跨域上拉改接目标电源轨、电源入口插入隔离二极管或限流电阻），修复后自动复验目标倒灌消除且正常供电连通性不受损」 | `fixer.py`（`plan_fixes` 安全规划、`verify_offline_fix` 离线重读网表复验与供电连通校验、`run_live_cli_fix_verification` 在线 Source API 改网/去桥、`snapshot_project`/`restore_snapshot` 哈希回滚） | TC-04、TC-05、TC-06、C4；`eval_results/live_cli_fix_verification.json` | 达成：`retarget_pullup` 与 `remove_bridge` 自动目标消除率 **100%**；在线桌面客户端 DRC error/fatal 前/后 **0/0**；快照恢复 SHA256 一致。<br>**诚实边界**：简述举例的「插入隔离二极管/限流电阻」未做成盲目自动插器件，对非改轨可解的推挽电平问题统一给人工电平转换/限流建议（`auto_supported=False`），不冒充自动插器件。 |
| **⑤ `.eprj3` + CLI 双路径实质接入** | `esch_parser.py`（离线 `.esch2` 墓碑/ticket/内嵌符号/DEVICE 继承解析）与 `cli_bridge.py`（`lceda-pro` `open/invoke/session`，`Source` 图元写入、`waitForPersistReady`、`getNetlistFile`、`sch_Drc`） | TC-01、C1、`scripts/live_verify.py` | 达成：5 个工程共 **319 个连接引脚**离线解析与官方 `getNetlistFile` 网表 **0 差异**；在线改网后重读官方网表复验一致。 |

## 2. 正常与异常验收样例承诺追溯（简述第 5 节）

| 简述验收指标 | 对应测试编号与运行命令 | 实测结果 | 达标判定 |
| --- | --- | --- | --- |
| 「负样本工程 C 在全部 5 种供电工况下跨域倒灌路径数为 0，工具不误报，且所有负载域正常供电连通性 100% 保持」 | TC-02（`python scripts/run_case_suite.py`） | C 5 工况 `finding_total=0`；正常工况负载供电建立 | ✅ 达成 |
| 「核心缺陷检出率 ≥90%、负样本误报率 ≤10%，并准确报告涉事电阻位号」 | TC-03、C3 | 正样本检出 8/8 = **100%**；负样本误报 **0%**；位号由 `key_component` 精确给出 | ✅ 达成 |
| 「目标倒灌消除率达 100%，不新增 error/fatalError 级 DRC 违规，原工程可随时从快照回滚」 | TC-04、TC-06、在线 `scripts/live_verify.py` | 可自动修复目标消除率 **100%**、DRC error/fatal **0/0**、SHA256 回滚一致 | ✅ 达成 |
| 「全部验收由统一命令一键执行并输出 JSON 与中文报告」 | `python scripts/run_case_suite.py` | 输出 `case_suite_report.json` 与 `case_suite_report_zh.md` | ✅ 达成 |

## 3. 交付物与模型兼容承诺追溯

| 承诺交付项 | 位置 / 证据 | 状态 |
| --- | --- | --- |
| 中文 README、带权重目标验收表、≥3 个可运行测试案例 | `README.md`、`docs/acceptance.md`、9 个 TC 案例 + 25 个单测 | ✅ 达成（另附 `ci/github-actions-ci.yml` 工作流模板与 `verify_integrity.py` 门禁，全部步骤已在本地干净克隆实测通过） |
| WorkBuddy / Claude Code 兼容 Skill | `skills/powerdomain-guard/SKILL.md`（支持 A–E 工程白名单与安全规则） | ✅ 达成 |
| 至少接入 1 家模型并实测，多厂商同测试集同版本实测 | `docs/model-compatibility.md`；盲测 v2 全通过厂商 **DeepSeek、月之暗面**（均 `full_pass` 8/8）；阿里 Qwen 与 Google Gemma 在 v2 如实记录为 `partial_pass`（1/8） | ✅ 达成（超过至少 1 家要求；v1 中 Qwen 的 5/5 如实标注其提示词泄题局限） |
| 项目演示视频（含话题 `#嘉立创EDA AI生态热身赛`） | `docs/video-script.md` 分镜脚本已备；**视频文件录制与上传尚未完成** | ⏳ **未完成**（作品提交前必须完成，不在代码验收 100% 内虚报） |

## 4. 对评分口径的重要说明

`python scripts/run_case_suite.py` 计算的「加权完成度 100%」衡量的是**上述 G1–G6 离线/在线代码工程目标**的完成度；演示视频属于平台作品提交材料，不纳入该代码验收脚本的权重。本仓库在 README 与本表中均明确区分「代码工程目标完成度 100%」与「演示视频待录制」，避免向评审传达“所有参赛材料已 100% 齐全”的误导信息。
