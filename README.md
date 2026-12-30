# PowerDomain Guard — 电源域倒灌与时序安全 Agent

#嘉立创EDA AI生态热身赛

> - **赛道**：AI Agent 赛道（Agent / Skill / Workflow）
> - **立项名称**：电源域倒灌与时序安全Agent(PowerGuard)
> - **GitHub 公开仓库**：<https://github.com/jiumeng55/powerdomain-guard>
> - **开源许可**：MIT License（作品知识产权归创作者所有；按参赛须知授权主办方用于赛事宣传与展示）
> - **统一参赛话题**：`#嘉立创EDA AI生态热身赛`（本 `README.md` 与项目演示视频简介均保留该完整话题）

---

## 1. 用户任务与要解决的问题

在「USB Type-C 5V + 1S 锂电池充电保护 + LDO/DC-DC 3.3V + MCU / I²C / USB 串口外设」这类多电源域板卡中，传统 EDA 的 ERC/DRC 只检查短路、悬空和静态引脚类型冲突，无法表达「**某电源轨在特定工况下未上电**」：

- **跨域信号上拉倒灌**：I²C 上拉电阻误接到 5V，当 3.3V LDO 未建立输出（关断、过流保护、欠压）时，电流经「5V → 上拉电阻 → SDA/SCL → MCU/EEPROM 引脚片内 ESD 二极管 → 未上电 +3V3 网络」流动，把未上电轨抬升并造成异常启动或闩锁风险。
- **推挽跨电平倒灌**：CH340 等 5V USB 串口芯片的 `TXD` 推挽高电平直连 3.3V MCU 输入脚，当 MCU 电源未上电而 USB 串口芯片带电时向 MCU 电源域倒灌。
- **USB VBUS 与电池非预期桥接**：0Ω 电阻误跨在 USB 5V 与电池正极 `BAT+` 之间，既在插 USB 时绕过 TP4056 充电管理直充电池（过压风险），又在拔 USB 时让电池反灌 VBUS 网络。
- **EN 使能与上电时序隐患**：稳压器 `EN`/`CE` 脚悬空导致后级间歇半上电。

**目标用户**：使用嘉立创EDA专业版设计电源与嵌入式控制板的硬件工程师、创客与教学团队。

## 2. 核心功能与差异点（为什么不是已有工具的简单复刻）

| 维度 | 嘉立创EDA 原生 ERC/DRC / 通用 DFM 审查 | PowerDomain Guard |
| --- | --- | --- |
| 关注对象 | 静态连接、短路、悬空、几何间距 | **动态上下电工况下电源域之间的有向电流路径** |
| 工况概念 | 无 | 内置 5 种供电状态（双电源正常、USB 单供电、电池单供电、后级 3.3V 轨关断、USB VBUS 欠压），充能状态由不动点实时求解 |
| 电气模型 | 引脚类型规则 | 建模 TP4056 反向阻断、LDO 关断通路断开/dropout 压差、二极管 `Vf`、电阻阻值、片内 IO ESD 二极管与推挽驱动内阻 |
| 归因粒度 | 引脚冲突提示 | 沿路径精确定位到**肇事上拉电阻位号**或**推挽源芯片**，给出抬升目标电压与保守电流估算 |
| 闭环能力 | 只报告，不改工程 | 支持两类确定性修复（跨域上拉改轨、≤1Ω 非预期桥接隔离）并在**重读网表**后复验消除率与正常供电保持；不可自动修复项只给诚实人工建议 |

> 生态调研说明：立项前我们检索了公开标注 `#嘉立创EDA AI生态热身赛` 的仓库（约 599 个），避开了拥挤的「通用一句话画板 Agent」「通用 DFM/审查 Agent」「.eprj3 diff 对比」「Gerber 生产包核验」「器件替代 PinFit」等方向；据我们检索前 150 个仓库描述，「电源域动态上下电工况倒灌与回路定位」几乎无同类申报（0 关键词命中）。本仓库也是**赛事期间（2026-12-03～2027-02-12）从零新立项、全新编写并连续提交 Git commit 的作品**，未使用任何赛前成品换壳。

## 3. 嘉立创EDA 实质接入方案

本作品通过**两条真实接入链路**操作嘉立创EDA工程，不以预设结果代替运行：

1. **`.eprj3` 原生离线解析**（`powerdomain_guard/esch_parser.py`）：
   - 解析官方 `.esch2` 增量源文件流：按 `ticket` 后写覆盖前写并剔除 `|||` 删除墓碑记录；
   - 读取 `SCH_PAGE` 图页的 `COMPONENT`、`WIRE`、`LINE` 与 `NET` 属性做几何并查集连通；跳过无位号的图纸边框图元（`partId` 形如 `pid...`）；
   - 从内嵌 `SYMBOL` 段提取引脚号、引脚名与 `Pin Type`；从 `DEVICE` 段 `META.attributes` 继承器件库属性并应用图页覆盖，获得精确阻值、型号、立创编号与 `tags`。
   - **实测一致性**：对 3 个由官方桌面客户端生成的真实 `.eprj3` 工程，离线解析重建的引脚网络与官方 CLI `getNetlistFile` 导出的基准 JSON 网表在 **158 个连接引脚上 0 差异**（A: 60/60，B: 40/40，C: 58/58），离线单测固化在 `tests/test_eprj3_parser.py`。
2. **`lceda-pro` CLI 在线接入**（`powerdomain_guard/cli_bridge.py` 与 `fixer.py`）：
   - 调用官方桌面客户端 `lceda-pro open / session list / session close / invoke / mode query / doctor`；自动清除 `HTTP_PROXY/HTTPS_PROXY` 并设 `NO_PROXY=*` 防止本地桥接请求被代理软件截获；
   - `invoke` 内部调用 `SCH_SourcePrimitiveComponent`、`sch_SourcePin`、`sch_SourcePrimitiveWire`、`sch_SourcePrimitiveAttribute`、`sch_SourceDocument.waitForPersistReady`、`sch_Document.waitForAllDocsConsistent` 读取与修改真实工程；
   - 每次修改后重新调用 `sch_ManufactureData.getNetlistFile` 导出**官方新网表**并运行 `sch_Drc.check` 复核；
   - 修改前自动快照整个 `.eprj3` 工程文件夹，支持关闭会话后按快照恢复并逐文件校验 SHA256。在真实桌面客户端上对 A、B 两个工程在线验证结果：**自动目标消除率均 100%、DRC error/fatal 前后均 0/0、正常供电连通保持 True、离线解析与在线新网表 0 引脚差异、快照恢复哈希一致**（证据：`eval_results/live_cli_fix_verification.json`）。

## 4. 安装步骤与运行环境

### 依赖要求
- **运行核心求解与离线测试**：Python **3.10+**（无任何第三方 Python 依赖，全部标准库实现）。无需安装嘉立创EDA也可运行离线分析、修复仿真、模型 API 评测与全部离线测试。
- **使用在线桌面客户端读写功能**：嘉立创EDA专业版**桌面客户端 v4.1.118+**（CLI 要求 v4.1.70+，推荐 v4.1.118+ 以获得 Source API 与一致性等待屏障；本次开发与验证使用 **v4.1.148** 大陆版 `lceda-pro`）。浏览器网页版不支持 CLI。

### 安装
```bash
# 1. 克隆公开仓库
git clone https://github.com/jiumeng55/powerdomain-guard.git
cd powerdomain-guard

# 2.（可选）以可编辑包安装命令行入口 powerdomain-guard
pip install -e .

# 3. 不安装包也可以直接运行模块或脚本（推荐评委直接运行下方命令）
python -m unittest discover -s tests -v
```

### 安装为 WorkBuddy / Claude Code Skill
将 `skills/powerdomain-guard/` 整个目录复制到技能目录（确保 `SKILL.md` 直接位于 `powerdomain-guard/` 下）：
- **Windows WorkBuddy**：`C:\Users\<用户名>\.workbuddy\skills\powerdomain-guard\SKILL.md`（或在 WorkBuddy 中直接引用本仓库路径作为 Skill 来源）
- **Claude Code**：`~/.claude/skills/powerdomain-guard/SKILL.md`（Windows 为 `C:\Users\<用户名>\.claude\skills\powerdomain-guard\SKILL.md`）

复制后新开一个 Agent 会话，说「用 powerdomain-guard 帮我检查多电源板的倒灌问题」即可触发。

## 5. 一键复现命令与可运行测试案例（含预期结果）

本仓库提供 **7 个场景化验收案例（TC-01～TC-07）+ 17 个单元测试方法 + 1 个真实桌面客户端在线闭环验证脚本**，远超「至少 3 个可运行测试案例」要求。

### 5.1 一键验收套件（推荐评委第一条命令）

```bash
python scripts/run_case_suite.py
```

- **预期输出（本次实测一致）**：退出码 `0`，终端打印：
  - `passed_cases: 7, total_cases: 7, weighted_completion_percent: 100.0, unit_test_methods: 17, all_cases_passed: true`
  - `TC-01`：A/B/C 离线解析与官方基准网表差异均为 `0`
  - `TC-02`：负样本 C 在 5 工况下误报率 `0%`
  - `TC-03`：正样本核心缺陷检出率 `100%`（要求 ≥90%）
  - `TC-04`：A、B 自动修复目标消除率 `100%`，正常供电连通保持 `True`
  - `TC-05`：CH340 推挽跨域问题全部标为人工电平转换建议（不虚报自动修复）
  - `TC-06`：快照回滚哈希一致 `True`
  - `TC-07`：17 个单测 `failures=0, errors=0`
- 自动落盘报告：`eval_results/case_suite_report.json` 与中文报告 `eval_results/case_suite_report_zh.md`。

### 5.2 独立可运行测试案例列表（可单独挑选运行）

| 编号 | 测试案例与运行命令 | 预期结果 |
| --- | --- | --- |
| C1 | 离线解析 vs 官方基准网表：`python -m unittest tests.test_eprj3_parser -v` | 3 个测试全部 OK：A/B/C 分别有 ≥50/≥30/≥50 个连接引脚，器件数与官方网表完全一致，引脚网络 0 差异 |
| C2 | 阻值解析与器件角色建模：`python -m unittest tests.test_power_graph -v` | 全部 OK：`5.1kΩ=5100Ω`、`0Ω=0Ω`；TP4056 为单向充电支路；ME6211 输出 3.3V；上拉与桥接电阻正确标记 |
| C3 | 正样本检出与负样本零误报：`python -m unittest tests.test_backfeed_cases -v` | 全部 OK：6 项 ground truth 全部命中（检出率 ≥90%），负样本 C 5 工况 0 告警；USB 拔掉时 `+3V3` 不建立 |
| C4 | 离线闭环修复与边界：`python -m unittest tests.test_fix_loop -v` | 全部 OK：A、B 自动目标消除率 1.0、供电连通保持、原对象不被就地篡改；CH340 保留人工建议；快照恢复哈希一致 |
| C5 | Agent 工作流与防幻觉：`python -m unittest tests.test_agent_workflow -v` | 全部 OK：自然语言路由正确；`../../etc/passwd` 等越界参数被清洗；编造位号 `R99` 的总结被防幻觉校验拒绝 |
| C6 | 全部单测回归：`python -m unittest discover -s tests -v` | 运行 17 个测试方法，全部 `OK` |

### 5.3 对任意 `.eprj3` 工程做离线分析

```bash
# 分析指定工程（可传 .eprj3 文件或所在目录）
python -m powerdomain_guard analyze "fixtures/A_typec_liion_fault/pdg_fix_A_1798606135368/pdg_fix_A_1798606135368.eprj3" --apply-fix -o my_report.json
```
- **预期结果**：生成 `my_report.json`，包含 `scenarios`（5 种工况）、`findings`（位号、网络、路径、电流估算、中文解释、修复类别）以及 `fix_verification`（消除率与正常供电连通性校验）。

### 5.4 自然语言 Agent 工作流

```bash
# 不接外部模型时使用确定性关键词兜底规划（结果仍由求解器计算）
python -m powerdomain_guard agent "帮我检查 CH340 串口 B 板的电源倒灌，只分析别改板"

# 连接本地 Ollama 模型作为规划与解释模型（如已启动 Ollama 并有 qwen2.5:0.5b）
python -m powerdomain_guard agent "检查 A 板上拉倒灌并执行自动修复" --base-url http://127.0.0.1:11434/v1 --model qwen2.5:0.5b --vendor "阿里巴巴（通义千问）"
```

### 5.5 在真实嘉立创EDA专业版桌面客户端上做在线闭环修复验证

```bash
# 需本机已安装桌面版 lceda-pro（不在 PATH 时可设环境变量 LCEDA_PRO_EXE=D:/path/to/lceda-pro.exe）
# 脚本在临时副本上打开可见客户端窗口执行 Source API 改网与删除桥接，复验后自动关闭窗口并恢复快照，不改动仓库夹具
python scripts/live_verify.py
```
- **预期结果**：A、B 两行均输出 `success=True 目标消除率=100.0% DRC错误(前/后)=0/0 正常供电连通保持=True 离线/在线网表差异脚=0 快照恢复哈希一致=True`，最后 `总体通过: True`，证据写入 `eval_results/live_cli_fix_verification.json`。

### 5.6 重新生成真实 `.eprj3` 夹具（可选，证明夹具非伪造）

```bash
python scripts/build_fixtures.py
```
- 通过官方 `lceda-pro` CLI 调用 `createProject`、`createBoard` 与 `sch_Source*` API 在全新工程中放置立创商城真实器件并连线生成 `.eprj3` 与官方基准网表（会重写 `fixtures/` 下夹具与 `ground_truth.json`；跑完后可执行 `python scripts/run_case_suite.py` 验证）。

## 6. 模型接入与兼容性实测（AI Agent 赛道要求）

本作品通过 OpenAI 兼容 API、本地 Ollama API 与 WorkBuddy Agent 宿主接入模型，模型只负责任务规划与中文解释，安全判定由确定性求解器完成并配防幻觉校验器。

按「**同一作品 commit（`51fe4b7c45007eef851c6fa9f035723faac42831`）+ 同一测试集（`scripts/eval_samples.json`）+ 同一判分器**」实测结果如下（完整分析见 `docs/model-compatibility.md`）：

| 厂商 | 模型名称与版本 | 接入方式 | 样例通过率 | 状态 | 证据文件 |
| --- | --- | --- | --- | --- | --- |
| **DeepSeek** | `deepseek-v4-pro`（指纹 `d400d062…`） | DeepSeek 官方 OpenAI 兼容 HTTPS API 实调 | **5/5（100%）** | `full_pass`（报名计划厂商，已兑现） | `eval_results/model_eval_openai_DeepSeek_deepseek-v4-pro_pro.json` |
| DeepSeek（同厂商补充型号） | `deepseek-flash`（指纹 `73542ed2…`） | DeepSeek 官方 OpenAI 兼容 HTTPS API 实调 | **5/5（100%）** | `full_pass`（同厂商只计 1 家） | `eval_results/model_eval_openai_DeepSeek_deepseek-flash_flash.json` |
| **月之暗面（Moonshot AI）** | `Kimi-K3.2-Flash` | WorkBuddy Agent 宿主（`--provider replay` 生产流程核验） | **5/5（100%）** | `full_pass`（报名计划厂商，已兑现） | `eval_results/model_eval_replay_月之暗面_Moonshot-AI_Kimi-K3.2-Flash_host.json` |
| **阿里巴巴（通义千问）** | `qwen2.5:0.5b` | 本地 Ollama HTTP API（`--provider ollama-native` 真实推理） | **5/5（100%）** | `full_pass`（全通过实测厂商） | `eval_results/model_eval_ollama-native_阿里巴巴_通义千问_qwen2.5_0.5b.json` |
| Google | `gemma3:1b` | 本地 Ollama HTTP API（真实推理） | **3/5（60%）** | `partial_pass`（部分通过，如实保留，不计入全通过厂商） | `eval_results/model_eval_ollama-native_Google_gemma3_1b.json` |

**运行记录包含内容**：每家 JSON 都记录 `vendor`、`model_name`、`model_version_fingerprint`（API 返回的 `model` 或宿主标识）、`work_git_commit`、完整运行 `command`、5 个测试样例的 `prompt`、`expected`、模型原始回复 `raw_response`（`llm_call_records` 内）、工具执行摘要、token 用量与耗时，以及逐项判分细节。

**复现命令**：
```bash
# 本地 Ollama（先启动 Ollama 服务并确保本地有 qwen2.5:0.5b）
python scripts/run_model_eval.py --provider ollama-native --vendor "阿里巴巴（通义千问）" --model qwen2.5:0.5b --base-url http://127.0.0.1:11434

# WorkBuddy 宿主回放实测
python scripts/run_model_eval.py --provider replay --vendor "月之暗面（Moonshot AI）" --model Kimi-K3.2-Flash --responses-file eval_results/workbuddy_host_kimi_raw_outputs.json --tag host

# DeepSeek 官方 API（本次已实测通过；密钥通过环境变量 LLM_API_KEY 传入，不写进代码与记录）
export LLM_API_KEY="sk-你的真实Key"
python scripts/run_model_eval.py --provider openai --vendor "DeepSeek" --model deepseek-v4-pro --base-url https://api.deepseek.com/v1 --tag pro
python scripts/run_model_eval.py --provider openai --vendor "DeepSeek" --model deepseek-flash --base-url https://api.deepseek.com/v1 --tag flash
```

> 实测声明：**报名表「计划接入厂商」中的 `DeepSeek` 与 `月之暗面（Moonshot AI）` 两家现已全部实测 `full_pass` 通过**。连同阿里巴巴通义千问 `qwen2.5:0.5b`，全通过实测厂商共 **3 家**（同一厂商多个型号只计 1 家），远超「至少验证一家厂商」要求；Google `gemma3:1b` 的 `partial_pass`（3/5）如实保留，不虚报为全通过。

## 7. 目标验收表与演示视频材料

- **带权重的目标验收表**：见 [`docs/acceptance.md`](docs/acceptance.md)（G1～G6 权重合计 100%，当前全部达成，一键验收脚本按场景加权计算的完成度为 **100%**，高于赛事要求的 **80%**）。
- **架构与物理建模设计文档**：见 [`docs/design.md`](docs/design.md)（透明列出压降、阻抗、未上电残余参考电压与 LDO 关断/欠压假设，方便评委复算）。
- **演示视频脚本与录制清单**：见 [`docs/video-script.md`](docs/video-script.md)（按赛事要求覆盖使用场景、真实操作与可核验结果、工况/异常边界演示、完成度对照与复现方法；发布视频时**简介或话题中务必完整包含 `#嘉立创EDA AI生态热身赛`**）。
- **测试夹具说明**：见 [`fixtures/README.md`](fixtures/README.md)。

## 8. 现有限制与诚实边界

1. **推挽跨电平直连**（如 CH340 5V `TXD` 直连 3.3V MCU）：只给出电平转换器或串联限流/钳位的工程建议，**不**自动改网冒充已修复（`auto_supported=False`）。
2. **自动移除桥接电阻的安全阈值**：仅对跨接在 USB VBUS 与电池正极之间、阻值 **≤1Ω** 的非预期桥（如误放 0Ω 跳线）自动移除，防止误删有意设计的限流电阻。
3. **LDO 反向漏电与片外复杂寄生**：忽略常规 CMOS LDO 在关断态的 µA 级反向漏电；ESD 二极管压降固定按 0.6V 估算，串联电流按未上电轨残余参考 1.0V 保守计算（参数全部在 `Finding.evidence` 中公开）。
4. **器件电气类型字段差异**：部分立创符号的 `Pin Type` 为 `Undefined`，本作品结合引脚功能名（如 `TXD`/`SDA`/`VCC`）与引脚类型双重判定，避免漏判或把 I²C 开漏脚误判为推挽源。

## 9. 目录结构

```
powerdomain-guard/
├── README.md                      # 中文说明、安装与案例预期结果、模型实测汇总（含统一话题）
├── LICENSE                        # MIT License
├── pyproject.toml                 # Python 包与命令行入口配置（零强制外部依赖）
├── docs/
│   ├── design.md                  # 电源域物理模型、工况与架构设计
│   ├── acceptance.md              # 带权重的目标验收表（权重合计 100%）
│   ├── model-compatibility.md     # 模型兼容实测规范、结果、失败分析与复现命令
│   └── video-script.md            # 项目演示视频分镜脚本与发布检查清单
├── skills/powerdomain-guard/SKILL.md  # WorkBuddy / Claude Code 兼容 Agent Skill
├── powerdomain_guard/             # Python 核心包
│   ├── esch_parser.py              # .eprj3 / .esch2 原生离线解析器
│   ├── cli_bridge.py              # lceda-pro 官方 CLI 桥接器
│   ├── device_kb.py               # 器件角色与电气参数识别
│   ├── power_graph.py             # 电源域有向支路图构建
│   ├── scenarios.py               # 5 类供电工况与充能不动点计算
│   ├── analyzer.py                # 倒灌路径搜索、电流/抬升电压估算与分级
│   ├── fixer.py                   # 离线/在线闭环修复与快照回滚
│   ├── llm.py                     # OpenAI 兼容与 Ollama HTTP 客户端
│   ├── agent.py                   # Agent 工作流与防幻觉报告校验
│   └── cli.py                     # 命令行入口
├── scripts/
│   ├── build_fixtures.py          # 用官方 CLI 构建真实 .eprj3 夹具
│   ├── run_case_suite.py          # 一键运行 7 大场景验收案例
│   ├── live_verify.py             # 桌面客户端在线 Source 闭环修复与回滚实测
│   ├── run_model_eval.py          # 多厂商统一模型实测脚本
│   └── eval_samples.json          # 跨厂商统一测试任务集
├── fixtures/                      # 3 个官方生成的真实 .eprj3 工程 + 官方基准网表 + 真值表
├── tests/                         # 17 个单元测试（5 个测试文件）
└── eval_results/                  # 离线套件报告、桌面在线修复证据、模型实测原始记录
```

## 10. 开发记录与知识产权说明

- 本项目为赛事期间全新立项开发，从项目启动起在本仓库保留连续、真实的 Git commit 历史（可通过 `git log` 或 GitHub Insights 查看），仓库在评审期间保持公开可访问。
- 核心源码采用 **MIT License** 开源；测试夹具电路为本项目在赛事期间专门设计并经嘉立创EDA官方客户端生成的测试工程。按赛事《参赛须知》第 05 条，作品知识产权归创作者所有，同时授权主办方免费使用作品图片、视频及相关资料用于赛事宣传、成果展示及案例推广。
- 参赛话题：`#嘉立创EDA AI生态热身赛`
