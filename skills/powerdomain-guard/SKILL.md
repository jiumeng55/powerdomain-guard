---
name: powerdomain-guard
description: >-
  嘉立创EDA（EasyEDA Pro / lceda-pro）电源域倒灌与上电时序安全审查及闭环修复 Agent Skill。
  当用户要求检查多电源板（USB 5V、锂电池、LDO/DC-DC、I²C 上拉、USB 转串口电平）在拔插电源、
  电池单供电、稳压器未使能等动态工况下是否存在跨域倒灌（backfeed）、USB 倒灌电池或电池反灌 VBUS、
  上拉电源轨选错，或希望用嘉立创EDA CLI / .eprj3 工程做电气安全审查与闭环修复时使用。
  支持离线解析 .eprj3 和在线 lceda-pro CLI Source API 读写与 DRC 复核。
---

# PowerDomain Guard Skill

> 参赛作品：嘉立创 EDA AI 驱动硬件开发工具生态热身赛（AI Agent 赛道）
> 统一参赛话题：`#嘉立创EDA AI生态热身赛`

## 核心安全原则（必须遵守）

1. **判定与解释分离**：倒灌是否存在、倒灌路径、涉及位号与电流估算**只能**来自本 Skill 的确定性求解器输出（`PowerDomainAnalyzer` / `run_case_suite` / CLI JSON）。你（宿主模型）负责理解用户意图、选择正确的工程与模式、解读工具结果与撰写工程建议，**严禁**凭电路常识或猜测编造工具未输出的位号、网络或故障结论。
2. **写操作先快照**：在用户真实工程上执行在线修复前，必须确认已生成快照目录（`snapshot_project` 自动生成），并默认先在副本或 `verify_offline_fix` 内存补丁上演示消除效果；未经用户明确同意不要直接改动原始工程。
3. **诚实的能力边界**：推挽跨电平直连等问题只能给「电平转换器 / 串联限流 + 钳位」人工建议（`manual_level_shift`），不得宣称已被自动修复。模型兼容统计只计入实际运行并保存了原始输出的厂商。
4. **CLI 调用环境**：驱动 `lceda-pro` 时必须清除 `HTTP_PROXY`/`HTTPS_PROXY` 并设 `NO_PROXY=*`（`cli_bridge.py` 已内置），只关闭自己打开的会话窗口，绝不关闭用户已打开的窗口。

## 快速调用方式

### 方式一：Python API（推荐，宿主模型可直接调用工具函数）

在仓库根目录运行 Python：

```python
from powerdomain_guard.agent import PowerDomainAgent

agent = PowerDomainAgent()
# 1) 确定性执行工具（不需要 API Key）：
# plan 字段：fixture_id ∈ {"A","B","C","D","E"}，intent ∈ {"inspect","fix","compare"}，auto_fix ∈ {true,false}
# （A=充电+I²C 上拉/桥接缺陷板；B=CH340 串口板；C=正确上拉负样本；D=三路 LDO EN 分压/级联缺陷板；E=MT3608 升压+555 真实练习板）
result = agent.run_task(
    "帮我检查 A 板锂电充电板的 I²C 上拉倒灌并复验自动修复",
    plan_override={"fixture_id": "A", "intent": "fix", "auto_fix": True}
)
# result["execution_result"] 为真实求解证据；result["summary_zh"] 已通过防幻觉校验
```

在拿到 `result["execution_result"]` 后，宿主模型可基于证据重写更贴合用户上下文的总结，但必须通过以下校验器自检：

```python
from powerdomain_guard.agent import verify_report_grounding
# board 为对应夹具的 load_eprj3 结果
check = verify_report_grounding(你的总结文本, board, result["execution_result"])
assert check["passed"], f"报告含有未证实的位号或数值: {check}"
```

### 方式二：命令行（CLI）

```bash
# 对任意 .eprj3 工程离线分析（无需 EDA 客户端）
python -m powerdomain_guard analyze <path/to/project.eprj3> --apply-fix -o report.json

# 自然语言 Agent 入口（可接 OpenAI 兼容 API，如 DeepSeek 或本地 Ollama）
python -m powerdomain_guard agent "检查 CH340 串口 B 板电源倒灌，只分析不改板"
python -m powerdomain_guard agent "检查 A 板并自动修复上拉" --base-url http://127.0.0.1:11434/v1 --model qwen2.5:0.5b
```

### 方式三：在运行中的嘉立创EDA专业版桌面客户端上实时检查与修复

```python
from powerdomain_guard.cli_bridge import LcedaCliBridge
from powerdomain_guard.analyzer import PowerDomainAnalyzer
from powerdomain_guard.fixer import plan_fixes, run_live_cli_fix_verification

bridge = LcedaCliBridge()
sid = bridge.open_project("C:/path/to/project.eprj3", headless=True)
board = bridge.fetch_live_board_data(sid, "C:/path/to/project.eprj3")  # 官方 getNetlistFile 实时网表
analysis = PowerDomainAnalyzer.for_board(board).analyze()
drc = bridge.sch_drc(sid)
bridge.close_owned()  # 仅关闭 bridge 自己新开的会话
# 闭环验证（自动快照、Source 改网/删除桥接、重读官方网表与 DRC、哈希回滚验证）：
# report = run_live_cli_fix_verification("C:/path/to/project.eprj3")
```

## 报告输出结构要求

面向用户的中文回复必须包含：
1. **工程与工况**：目标 `.eprj3` 工程名、测试的 5 个上下电工况（双电源正常、USB 单供电、电池单供电、后级 3.3V 轨关断、USB VBUS 欠压）。
2. **关键发现表**：位号、网络、涉及场景、估算电流/抬升电压、风险等级（Critical/High/Warn），逐条来自工具 `findings`。
3. **处置结果**：区分「已自动改上拉电源轨/移除桥接并复验消除」与「需人工加电平转换器/限流电阻的建议项」。
4. **复现命令**：附上对应的 `python` 命令，保留参赛话题 `#嘉立创EDA AI生态热身赛`。
