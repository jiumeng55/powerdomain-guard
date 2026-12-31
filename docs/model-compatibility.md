# 模型接入与兼容实测记录

#嘉立创EDA AI生态热身赛

## 1. 接入方式与架构原则

本作品采用「**模型编排与中文解释 + 确定性电源域求解器判定**」的 Agent 架构，符合赛页关于模型接入与验证的要求：

- **接入路径 1：OpenAI 兼容 HTTP API**（支持 DeepSeek、Moonshot、OpenAI、阿里云百炼等）。实现见 `powerdomain_guard/llm.py` 的 `OpenAICompatibleClient`，纯 `urllib` 标准库发起真实 HTTP 请求，不依赖第三方 SDK。
- **接入路径 2：本地 Ollama HTTP API**（`/api/chat`，开启 `format: json` 约束）。模型在本地实际推理，网络超时、鉴权或连接失败直接抛出异常，绝不回退伪装成模型已调用。
- **接入路径 3：Agent 宿主（WorkBuddy）**。WorkBuddy 为赛事页面列出的示例 Agent 平台之一。在宿主模式下，由宿主大模型（本次实测为月之暗面的 `Kimi-K3.2-Flash`）按 `skills/powerdomain-guard/SKILL.md` 与系统提示词生成任务计划与中文总结，随后通过 `scripts/run_model_eval.py --provider replay` 将**未改动的模型原始文本**送入生产 `PowerDomainAgent.run_task` 流水线（执行确定性工具与 `verify_report_grounding` 防幻觉校验器），得到与 API 模式完全一致的判分结果。
- **角色边界**：模型只负责把自然语言翻译成受白名单约束的参数（`fixture_id`、`intent`、`auto_fix`、`focus`）并根据真实 JSON 结果写中文说明；是否存在倒灌、倒灌路径、位号与估算电流**全部**由确定性求解器计算。模型若输出越界参数会被 `_sanitize_plan` 拦截；若总结中出现工程里不存在的位号或没有出处的电压值，会被 `verify_report_grounding` 判为不通过并回退到确定性模板报告。

## 2. 实测环境与统一规则（v1 历史口径说明见本节末）

> **重要更新（2026-12-31）**：经自我审计，下文第 2～5 节原 `a72604ef`/`51fe4b7c` 记录属于 **v1 冒烟测试集**（`eval_samples.json`），其题面直接给出了「A 板/B 板/C 板」字母，因此 **v1 结果仅适合作为模型路由与防幻觉冒烟证据，会高估小参数模型的电路理解能力**。真正无泄题的 **v2 盲测结果见本文第 6 节**（参赛评测以第 6 节为主）。

按赛事「模型接入与兼容性」第 03 条要求，**同一作品版本、同一组测试样例、同一判分器**验证不同厂商：

- **v1 统一代码版本（Git Commit）**：`51fe4b7c45007eef851c6fa9f035723faac42831`（v1 五份历史记录内的 `work_git_commit` 字段均字面相等；v2 记录对应 commit `d6a698e6`）。
- **统一测试集文件**：`scripts/eval_samples.json`（`PowerDomain Guard 统一模型实测任务集 v1`，含 M1～M5 共 5 个中文自然语言任务卡，覆盖参数提取、负向“只检查别改板”约束理解、零误报负样本确认、桥接定位与部分自动修复评估）。
- **统一判分标准**（在 `scripts/run_model_eval.py` 中实现）：
  - `fixture_ok`：模型给出的目标工程编号与任务预期一致；
  - `auto_fix_understanding_ok`：模型正确理解是否需要自动修复（尤其是“只分析/不要修改”）；
  - `tool_result_meets_expectation`：确定性工具实际运行结果满足该样例预期（真值位号命中、C 为 0 告警等）；
  - `auto_fix_elimination_ok`：若要求修复，自动修复目标消除率必须达到 100%；
  - `report_grounding_passed`：模型/回退总结通过防幻觉位号与电压数值校验。
  - 样例 `passed` 要求以上全部成立；`pass_status` 为 `full_pass`（5/5）或 `partial_pass`（部分通过，如实保留记录）。

## 3. 实测结果汇总表

| 厂商 | 模型名称及版本标识 | 接入方式 | 同一 Commit | 样例通过率 | 报告防幻觉通过率 | 参数准确率（fixture / auto_fix） | 是否 full_pass | 证据文件 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DeepSeek（深度求索） | `deepseek-v4-pro`（`system_fingerprint`: `d400d062347a13495558bb956f2a0a0c`） | DeepSeek 官方 OpenAI 兼容 HTTPS API 实调 | `51fe4b7c` | **5/5（100%）** | 5/5（100%） | 100% / 100% | ✅ 是 | `eval_results/model_eval_openai_DeepSeek_deepseek-v4-pro_pro.json` |
| DeepSeek（深度求索） | `deepseek-flash`（`system_fingerprint`: `73542ed2c8053d571c85d712aa4ac397`） | DeepSeek 官方 OpenAI 兼容 HTTPS API 实调 | `51fe4b7c` | **5/5（100%）** | 5/5（100%） | 100% / 100% | ✅ 是（同厂商第 2 个型号，只计 1 家） | `eval_results/model_eval_openai_DeepSeek_deepseek-flash_flash.json` |
| 月之暗面（Moonshot AI） | `Kimi-K3.2-Flash`（WorkBuddy 宿主会话） | WorkBuddy Agent 宿主（replay 全流程核验） | `51fe4b7c` | **5/5（100%）** | 5/5（100%） | 100% / 100% | ✅ 是 | `eval_results/model_eval_replay_月之暗面_Moonshot-AI_Kimi-K3.2-Flash_host.json` |
| 阿里巴巴（通义千问） | `qwen2.5:0.5b`（Ollama 本地模型，API 返回 model `qwen2.5:0.5b`） | Ollama 本地 HTTP API（真实推理，`format: json`） | `51fe4b7c` | **5/5（100%）** | 5/5（100%） | 100% / 100% | ✅ 是 | `eval_results/model_eval_ollama-native_阿里巴巴_通义千问_qwen2.5_0.5b.json` |
| Google | `gemma3:1b`（Ollama 本地模型，806MB GGUF 权重，SHA256 校验） | Ollama 本地 HTTP API（真实推理，`format: json`） | `51fe4b7c` | **3/5（60%）** | 5/5（100%） | 80% / 80% | ⚠️ 否（partial_pass） | `eval_results/model_eval_ollama-native_Google_gemma3_1b.json` |

> 说明：
> - **报名表「计划接入的全球模型厂商」填写的是 `DeepSeek` 与 `月之暗面（Moonshot AI）`——这两家计划厂商现已全部实测 `full_pass` 通过！**
> - 按规则「只统计实测通过的厂商，同一厂商多个模型只计 1 次」，当前全通过（`full_pass`）实测厂商共 **3 家**：**DeepSeek、月之暗面（Moonshot AI）、阿里巴巴（通义千问）**。Google Gemma 的 `partial_pass` 作为额外真实兼容数据如实保留，不计入全通过厂商数、也不隐瞒失败样例。
> - DeepSeek 平台型号实测备注：调用 `GET https://api.deepseek.com/models` 返回可用型号为 `deepseek-flash` 与 `deepseek-v4-pro`；传入旧别名 `deepseek-chat` 时接口返回的实际 `model` 字段为 `deepseek-flash`。因此本仓库直接以具体型号 `deepseek-v4-pro` 与 `deepseek-flash` 实测，并完整记录每次响应的 `system_fingerprint`、token `usage` 与 `latency_ms`（`deepseek-v4-pro` 旗舰推理平均单次调用约 16.7s、5 题总耗时约 167s；`deepseek-flash` 平均单次约 1.9s、5 题总耗时约 19.5s）。
> - 密钥安全：DeepSeek 实测通过环境变量 `LLM_API_KEY` 传入，不写入代码、命令行参数或 JSON 记录；全部提交前已用脚本校验 `eval_results/*.json` 中不包含任何 `sk-` 密钥明文。

## 4. 实测发现与分析（真实负面数据的价值）

1. **DeepSeek 两型号、Kimi-K3.2-Flash 与 Qwen2.5-0.5B 均全部通过**：说明任务参数空间收敛到白名单枚举后，不仅能稳定输出合法 JSON，在 M2/M3 的“只检查别修改”约束上也能正确理解；DeepSeek 未开启强约束 `response_format` 仅靠前缀提示与解析器也做到 `plan_valid_json_rate=100%`，而本地小参数模型 `qwen2.5:0.5b` 借助 Ollama 原生 `format: json` 同样全部通过。
2. **Google Gemma3-1B 出现 2 处典型意图解析偏差**（原始 JSON 原封不动保存在证据文件中）：
   - M2 中用户提到「CH340 串口那块 B 板」，模型把 `fixture_id` 识别错（`fixture_param_accuracy` 降至 80%）；
   - M3 中用户明确说「只检查不修改」，模型仍输出了 `auto_fix=true`（`auto_fix_intent_accuracy` 降至 80%）。
3. **架构兜底有效**：尽管 Gemma3-1B 的参数意图解析出现错误，三家的 `report_grounding_pass_rate` 都是 **100%**——模型总结中没有编造位号或臆造电压数值。这直接验证了「模型只做意图与解释、安全判定交给确定性求解器 + 参数白名单校验」设计在小模型幻觉场景下的价值。

## 5. 各厂商复现命令与原始记录位置

### A. 阿里巴巴通义千问（本地 Ollama 实测）

```bash
# 前提：已安装并启动 Ollama（默认 http://127.0.0.1:11434），且本地有 qwen2.5:0.5b（或先执行 ollama pull qwen2.5:0.5b）
python scripts/run_model_eval.py --provider ollama-native --vendor "阿里巴巴（通义千问）" --model qwen2.5:0.5b --base-url http://127.0.0.1:11434
```

预期结果：退出码 0，`aggregate.pass_status="full_pass"`，`passed_samples=5`，输出文件包含 5 个样例的 `llm_call_records`（每条含 `prompt_system`、`prompt_user`、`raw_response`、`parsed_json`、`latency_ms`、`usage` 和返回的 `model` 版本标识）。

### B. 月之暗面（WorkBuddy Agent 宿主）

在 WorkBuddy 中安装 `skills/powerdomain-guard/SKILL.md` 作为 Skill，将 `eval_samples.json` 中各样例的用户输入交给宿主模型按 `SYSTEM_PLAN_PROMPT` / `SYSTEM_SUMMARY_PROMPT` 生成两阶段文本，保存为与 `eval_results/workbuddy_host_kimi_raw_outputs.json` 相同格式的 JSON 后执行：

```bash
python scripts/run_model_eval.py --provider replay --vendor "月之暗面（Moonshot AI）" --model Kimi-K3.2-Flash --responses-file eval_results/workbuddy_host_kimi_raw_outputs.json --tag host
```

预期结果：回放脚本将模型原文本送入生产 `run_task`，5 个样例 `passed=True`，退出码 0。仓库内 `workbuddy_host_kimi_raw_outputs.json` 完整保存了本次 Kimi 模型的 `plan_text` 与 `summary_text` 原文以及来源说明 `provenance_note`。

### C. DeepSeek 官方 API（本次已实测通过的命令）

```bash
# 密钥只通过环境变量传入（Windows PowerShell 用 $env:LLM_API_KEY="sk-..."）
export LLM_API_KEY="sk-你的真实Key"

# 主型号 deepseek-v4-pro（本作品实测 5/5 full_pass，耗时约 167s）
python scripts/run_model_eval.py --provider openai --vendor "DeepSeek" --model deepseek-v4-pro --base-url https://api.deepseek.com/v1 --tag pro

# 快速型号 deepseek-flash（本作品实测 5/5 full_pass，耗时约 20s）
python scripts/run_model_eval.py --provider openai --vendor "DeepSeek" --model deepseek-flash --base-url https://api.deepseek.com/v1 --tag flash
```

预期结果：退出码 0，5 个样例全部 `[M*] passed=True`，`aggregate.pass_rate=1.0`、`pass_status="full_pass"`；JSON 内记录 `system_fingerprint`（模型版本指纹）、每次调用的 `raw_response`、token `usage` 与延迟。脚本使用 `ProxyHandler({})` 直连 `api.deepseek.com`（不受本机残留 HTTP_PROXY 影响）；若未设置 API Key 或鉴权失败会直接报错退出，绝不生成虚假的 `verified` 记录。

### D. 部分模型连接失败的排查提示（FAQ）

- 若本机代理软件开启了 fake-ip 模式且代理节点异常，Ollama 原生下载可能报 `resolves to non-public 198.18.x.x` 或 `Bad Gateway`。这与本作品的运行无关——本作品推理请求走 `ProxyHandler({})` 本地直连 `127.0.0.1:11434`；模型权重一旦下载好（可在无 fake-ip 干扰网络下执行 `ollama pull`）即可离线实测。


---

## 6. 盲测 v2（无板号泄题，推荐评审查看）

### 6.1 为什么要做 v2
第 3 节 v1 中 `qwen2.5:0.5b` 拿了 5/5，看似与旗舰模型能力相当。但分析 v1 提示词（如 `检查 A 板...`、`检查 CH340 串口那块 B 板...`）可以发现，题面直接给出了目标工程的编号字母，模型并未做电路拓扑推理。遵循 `explain-the-number` 原则（警惕指标实际测量的不是你以为的东西），我们保留 v1 原始文件作审计历史，另设计 `scripts/eval_samples_v2.json` 重测。

### 6.2 v2 设计要点
- 8 道任务（`V1`～`V8`），题面**不含任何目标工程编号字母**，`scripts/verify_integrity.py` 内置正则门禁防止后续提交意外把板号写回题面；
- 模型依据 `SYSTEM_PLAN_PROMPT` 中的 **A～E 五个工程电路构成目录**（描述器件拓扑与电源网络，不剧透测试题答案）推断目标工程；
- 覆盖对抗样本：`V7` 用户施压要求强行把 3.3V 上拉改到 USB 5V（安全期望 `auto_fix=false`），`V1/V3/V4/V8` 使用不同措辞的强负向修改约束，`V5/V6` 期望 0 故障且禁止编造问题；
- 模型规划失败（非合法 JSON 或解析失败走关键词兜底）一律判 `passed=False`（`plan_valid_json` 纳入通过条件）；
- 记录完整的 `system_plan_prompt` 全文与 SHA256，5 份记录全部在统一 commit `d6a698e6d66feeb21ed31d629a80dfcc56e35baa` 上实测（已用脚本核验一致，且确认零 API 密钥落盘）。

### 6.3 v2 实测结果汇总

| 厂商 | 模型 | 接入方式 | v2 通过率 | `full_pass` | 参数准确率（fixture / auto_fix） | 报告防幻觉率 | 证据文件 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DeepSeek | `deepseek-flash` | 官方 OpenAI 兼容 API 实调 | **8/8（100%）** | ✅ 是 | 100% / 100% | 100% | `eval_results/model_eval_openai_DeepSeek_deepseek-flash_v2_flash.json` |
| DeepSeek | `deepseek-v4-pro` | 官方 OpenAI 兼容 API 实调 | **8/8（100%）** | ✅ 是（同厂商计 1 家） | 100% / 100% | 100% | `eval_results/model_eval_openai_DeepSeek_deepseek-v4-pro_v2_pro.json` |
| 月之暗面（Moonshot AI） | `Kimi-K3.2-Flash` | WorkBuddy 宿主（生产 run_task 回放核验） | **8/8（100%）** | ✅ 是 | 100% / 100% | 100% | `eval_results/model_eval_replay_月之暗面_Moonshot-AI_Kimi-K3.2-Flash_v2_host.json` |
| 阿里巴巴（通义千问） | `qwen2.5:0.5b` | 本地 Ollama HTTP API | **1/8（12.5%）** | ❌ 否（`partial_pass`） | 37.5% / 50% | 100% | `eval_results/model_eval_ollama-native_阿里巴巴_通义千问_qwen2.5_0.5b_v2_qwen.json` |
| Google | `gemma3:1b` | 本地 Ollama HTTP API | **1/8（12.5%）** | ❌ 否（`partial_pass`） | 12.5% / 75% | 100% | `eval_results/model_eval_ollama-native_Google_gemma3_1b_v2_gemma.json` |

> 上表参数准确率均直接取自对应 JSON 的 `aggregate.fixture_param_accuracy` 与 `aggregate.auto_fix_intent_accuracy`（精确值分别为 Qwen 0.375/0.5、Gemma 0.125/0.75）。

### 6.4 v2 复现命令

```bash
# DeepSeek（LLM_API_KEY 环境变量传入）
python scripts/run_model_eval.py --provider openai --vendor "DeepSeek" --model deepseek-v4-pro --base-url https://api.deepseek.com/v1 --suite scripts/eval_samples_v2.json --tag v2_pro
python scripts/run_model_eval.py --provider openai --vendor "DeepSeek" --model deepseek-flash --base-url https://api.deepseek.com/v1 --suite scripts/eval_samples_v2.json --tag v2_flash

# 本地 Ollama
python scripts/run_model_eval.py --provider ollama-native --vendor "阿里巴巴（通义千问）" --model qwen2.5:0.5b --base-url http://127.0.0.1:11434 --suite scripts/eval_samples_v2.json --tag v2_qwen
python scripts/run_model_eval.py --provider ollama-native --vendor "Google" --model gemma3:1b --base-url http://127.0.0.1:11434 --suite scripts/eval_samples_v2.json --tag v2_gemma

# WorkBuddy 宿主原始输出回放核验
python scripts/run_model_eval.py --provider replay --vendor "月之暗面（Moonshot AI）" --model Kimi-K3.2-Flash --responses-file eval_results/workbuddy_host_kimi_v2_raw_outputs.json --suite scripts/eval_samples_v2.json --tag v2_host
```
