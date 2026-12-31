# 目标验收表（与立项目标一一对应）

#嘉立创EDA AI生态热身赛

本表对照报名立项提交的「项目目标简述」中的五项核心功能与第 5 节「正常与异常验收样例」制定。权重合计 **100%**（G1 15% + G2 17% + G2-EN 8% + G3 20% + G4 20% + G5 10% + G6 10% = 100%；另 `run_case_suite.py` 内部按 TC-01～TC-09 执行权重归一化到 100%，两套口径均独立成立）。所有验收项均有仓库内可复现命令与落盘证据文件，不以预设文字代替真实运行。

## 一键复现总入口

```bash
# 1) 离线验收套件（无需启动 EDA 客户端，运行 9 大场景案例 + 25 个单元测试）
python scripts/run_case_suite.py

# 2) 真实桌面客户端在线闭环修复验证（需已安装嘉立创EDA专业版桌面客户端 v4.1.118+）
python scripts/live_verify.py

# 3) 模型兼容实测（统一使用 scripts/eval_samples.json）
# 本地 Ollama HTTP API：
python scripts/run_model_eval.py --provider ollama-native --vendor "阿里巴巴（通义千问）" --model qwen2.5:0.5b --base-url http://127.0.0.1:11434 --suite scripts/eval_samples_v2.json --tag v2_qwen
# WorkBuddy Agent 宿主回放：
python scripts/run_model_eval.py --provider replay --vendor "月之暗面（Moonshot AI）" --model Kimi-K3.2-Flash --responses-file eval_results/workbuddy_host_kimi_v2_raw_outputs.json --suite scripts/eval_samples_v2.json --tag v2_host
# 4) 合规门禁：python scripts/verify_integrity.py
```

## 权重与验收明细表

| 编号 | 立项目标对应项 | 核心目标与验收标准 | 权重 | 实测结果 | 复现方式 / 证据文件 | 达标情况 |
| --- | --- | --- | --- | --- | --- | --- |
| G1 | **① 电源域建模**：识别 USB VBUS、电池、充电芯片、稳压器、保护 IC 与上拉/桥接电阻，构建电源轨有向图 | 对 A–E 真实 `.eprj3` 工程正确识别器件角色与电气支路；TP4056 反向阻断建模为单向支路；LDO 输出标称电压提取为 3.3V；跨域上拉电阻与 ≤1Ω 电源桥接电阻被正确标记 | 15% | 器件角色分类全部符合；`parse_resistance_ohm` 对 `0Ω/1kΩ/2kΩ/5.1kΩ/4R7` 解析准确；支路方向建模通过单测 | `python -m unittest tests.test_power_graph -v` | ✅ 达成 |
| G2 | **② 多工况倒灌搜索与量化分级**：覆盖 USB 单供电、电池单供电、双电源、后级轨关断、欠压 5 类工况，定位到具体电阻/芯片并分级 | 生成 5 个有明确物理含义的上下电工况；对每个未上电负载轨计算倒灌路径、扣除二极管压降后的抬升目标电压与保守注入电流估算，输出 Critical/High/Warn 分级及中文解释；关断的 LDO 不被误当作导通支路 | 17% | 5 工况全部按物理不动点计算；A 检出的跨域上拉估算约 3.383mA（RAIL_OFF 时 VBUS 经 1kΩ 上拉与 ESD 二极管向 +3V3），桥接路径与推挽驱动路径均给出完整路径链 | `python scripts/run_case_suite.py`（TC-03、TC-04），`eval_results/case_suite_report_zh.md` | ✅ 达成 |
| G2-EN | **③补充（简述 3 段承诺）上电时序与 EN 约束核查**：EN 分压阈值、PG/EN 级联与跨电源依赖 | EN 节点电压按导纳方程精确计算；分压低于 1.2V 报警；电池 LDO 的 EN 错拉 USB 触发依赖告警；上游掉电级联关闭下游 LDO | 8% | 夹具 D 分压实算 `0.455V` 告警命中；动态反事实（USB 在位零倒灌 vs 拔 USB 级联倒灌）成立 | `python -m unittest tests.test_en_and_boost -v`（TC-08） | ✅ 达成（2026-12-31 补齐） |
| G3 | **③ 嘉立创EDA 实质接入**：深度接入 `.eprj3` 与官方 CLI API，不以预设结果代替运行 | 离线解析原生 `.esch2`（ticket 覆盖与墓碑过滤、内嵌符号引脚类型、几何连通）与官方 `getNetlistFile` 网表 100% 一致；在线通过 `lceda-pro` `open/invoke` 调 `SCH_Source*` 修改真实工程并等待持久化 | 20% | A/B/C/D/E 五个工程离线解析与官方网表 **60/60、40/40、58/58、61/61、100/100 引脚（共 319 脚）0 差异**；在线修复后离线解析与重新导出的官方网表同样 **0 引脚差异** | `python -m unittest tests.test_eprj3_parser -v`；`python scripts/live_verify.py`；`eval_results/live_cli_fix_verification.json` | ✅ 达成 |
| G4 | **④ 闭环修复与复验**：自动修复后目标倒灌消除率 100%，正常供电连通性不受损，支持快照回滚 | 对可自动修复项执行改网/去桥后重读网表复验，目标消除率 =100%，不新增 error/fatalError 级 DRC 违规，负载正常供电来源 100% 保持；快照恢复 SHA256 一致 | 20% | 离线补丁与桌面客户端真实在线修复均达成：自动目标消除率 **100%**、正常供电连通保持 **True**、DRC error/fatal 前/后 **0/0**、快照回滚 SHA256 完全一致 | `python scripts/run_case_suite.py`（TC-04、TC-06）；`eval_results/live_cli_fix_verification.json` | ✅ 达成 |
| G5 | **⑤ 正常/异常验收样例准确性**：正样本核心缺陷检出率 ≥90%、负样本误报率 ≤10% | 对照 `fixtures/ground_truth.json` 中 8 项明确注入并核对位号的正样本缺陷（含 EN 级联引发的倒灌）统计检出率；对正确设计负样本 C 的全部 5 种工况统计误报率 | 10% | 正样本检出 **8/8 = 100%**（≥90%）；负样本 C 在全部 5 工况下 **0 条告警，误报率 0%**（≤10%） | `python -m unittest tests.test_backfeed_cases -v` 与 `eval_results/case_suite_report.json`（TC-02、TC-03） | ✅ 达成 |
| G6 | **Agent / Skill / 模型兼容交付**：中文 Skill、可复现模型运行记录、≥3 个可运行测试案例、≥1 家模型厂商实测通过 | 提供符合 `SKILL.md` 规范的 WorkBuddy/Claude Code 兼容 Skill；模型负责规划与解释且经防幻觉校验；同一任务集、同一 commit 实测 ≥1 家厂商并记录模型名称/版本/运行命令 | 10% | 提供 `skills/powerdomain-guard/SKILL.md`；单测 **25 个**（要求 ≥3）+ **9 个场景案例**（另加 EN 分压与 Boost 建模 TC-08/TC-09 和 CI）；按无泄题盲测 v2 全通过厂商为 **DeepSeek（v4-pro / flash 均 8/8）** 与 **月之暗面（Kimi-K3.2-Flash，8/8）**，阿里巴巴 Qwen 与 Google Gemma 在 v2 为 1/8（`partial_pass` 如实保留） | 见 `docs/model-compatibility.md` 与 `eval_results/model_eval_*.json` | ✅ 达成 |

## 诚实边界说明（评审核验提示）

1. **CH340 推挽 5V TXD 跨域倒灌**（B 夹具 `U1`）属于电平域不匹配驱动问题，本作品**只给出电平转换器/串联限流建议，明确 `auto_supported=False`**，没有把它包装成“一键改网修复成功”。立项目标承诺的“对可自动修复缺陷消除率 100%”仅针对我们的确定性自动修复类型（跨域上拉改轨 `retarget_pullup`、非预期低阻桥接隔离 `remove_bridge`）。
2. 离线 `BoardData` 补丁复验与在线桌面客户端 Source API 修改两条链路均真实执行并留有原始 JSON 证据，两者结论一致；在线验证默认在临时副本上进行并在结束后恢复快照，仓库内基准夹具保持原样以便评委随时复现。
