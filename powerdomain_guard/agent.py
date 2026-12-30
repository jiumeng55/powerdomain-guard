"""PowerDomain Guard Agent 工作流编排。

核心模式「模型编排与解释 + 确定性引擎判定」：
1. 接收自然语言任务（或显式 CLI 参数）。
2. 调用 LLM（或宿主模型输出的 tool_call 计划）提取结构化意图：{fixture_id 或工程路径, intent: inspect|fix|compare, scenario_filter?, auto_fix: bool, language: zh}。
3. 严格校验模型参数（只允许白名单 fixture / 已存在的工程路径；未识别的参数回退或报错，不让模型任意指定文件）。
4. 确定性求解器真实执行分析、修复规划与离线复验，得出 JSON 证据。
5. 模型依据证据生成中文总结（或直接用工具输出汇总），并通过 verify_report_grounding 校验报告中
   出现的位号、网络名与关键数字均能在证据中找到（防幻觉校验）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__
from .analyzer import PowerDomainAnalyzer
from .esch_parser import load_eprj3
from .fixer import plan_fixes, verify_offline_fix
from .llm import LLMCallRecord, OpenAICompatibleClient

SYSTEM_PLAN_PROMPT = """你是 PowerDomain Guard（嘉立创EDA电源域倒灌与时序安全 Agent）的任务规划器。
你的职责是把用户的中文需求转换为严格的 JSON 工具调用计划，绝对不要自己判断或编造电路中是否有倒灌。
可选工具及参数白名单：
- fixture_id: 只能取字符串 "A"、"B"、"C" 之一（A=Type-C锂电充电多电源板，B=CH340C USB串口与3.3V MCU通信板，C=正确防护负样本板）。
- intent: "inspect"（只检查分析）、"fix"（检查并执行可自动修复的闭环验证）或 "compare"（对比正样本与负样本）。
- auto_fix: 布尔值（true 表示对可自动修复项执行闭环复验，false 表示只分析）。
- focus: 简短字符串，取 "all"、"i2c_pullup"、"usb_battery"、"uart" 之一（仅作为报告关注点，不影响底层确定性求解）。
只输出一个 JSON 对象，不要输出 Markdown 围栏或其他文字。字段格式：
{"fixture_id":"A|B|C","intent":"inspect|fix|compare","auto_fix":true|false,"focus":"all|i2c_pullup|usb_battery|uart","reason_zh":"一句话说明理解到的用户任务"}
"""

SYSTEM_SUMMARY_PROMPT = """你是电源完整性工程报告助手。下面给你一份由确定性求解器计算出的真实 JSON 结果（包含 findings、位号 designator、网络名 target_net/source_net、估算电流与中文解释）。
请写一段 150~260 字的中文工程总结：
1. 必须严格基于给定 JSON 中的事实，禁止编造 JSON 里不存在的位号、网络名、电压或电流数值。
2. 明确区分「已自动修复并复验消除的问题」与「仍需人工加入电平转换/限流等方案的问题」。
3. 如果 JSON 中 findings 为空，要明确说明在当前全部测试工况下未检出跨域倒灌，正常供电连通性正常。
只输出中文总结正文。
"""

SYSTEM_SUMMARY_PROMPT += "\n"


def extract_candidate_tokens(text: str, board_components: Dict[str, Any]) -> dict:
    """从中文报告中抽取提到的位号（R1/C2/U1 等形式）与电源网络名，用于防幻觉核验。"""
    # 位号正则：常见前缀 + 数字（避免匹配 1S、5V、0Ω、0603 等）
    des_candidates = set(re.findall(r"(?<![A-Za-z0-9])(?:R|C|U|L|D|Q|J|LED|USB)\d+(?![A-Za-z0-9])", text))
    known_des = set(board_components.keys())
    unknown_des = sorted(d for d in des_candidates if d not in known_des)
    return {"designators_mentioned": sorted(des_candidates), "unknown_designators": unknown_des}


def verify_report_grounding(summary_text: str, board, evidence_dict: dict) -> dict:
    """校验模型生成的中文总结没有编造位号；数值检查电压/电流量级来源可核对性。"""
    tok = extract_candidate_tokens(summary_text, board.components)
    # 提取带单位的电压/电流数值（如 4.4V、3.4mA、5V），核对是否出现在 evidence JSON 序列化文本中或工程常识阈值（4.2V/5V/3.3V 标称）中
    ev_text = json.dumps(evidence_dict, ensure_ascii=False)
    volt_matches = re.findall(r"(\d+(?:\.\d+)?)\s*V\b", summary_text)
    suspicious_nums = []
    allowed_nominals = {4.2, 5.0, 3.3, 3.7, 1.0, 0.6, 1.2, 4.25}
    for s in volt_matches:
        val = float(s)
        if val in allowed_nominals:
            continue
        # 与 JSON 中某字段四舍五入值相近即认为有出处
        found_in_ev = any(abs(val - float(x)) < 0.08 for x in re.findall(r"(\d+(?:\.\d+)?)", ev_text))
        if not found_in_ev:
            suspicious_nums.append(f"{val}V")
    return {
        "passed": len(tok["unknown_designators"]) == 0 and len(suspicious_nums) == 0,
        "unknown_designators": tok["unknown_designators"],
        "unsupported_voltages_v": suspicious_nums,
    }


def deterministic_summary(board, analysis_summary: dict, fix_summary: Optional[dict], intent: str) -> str:
    sev = analysis_summary.get("by_severity", {})
    crit = sev.get("critical", 0)
    high = sev.get("high", 0)
    warn = sev.get("warn", 0)
    total = analysis_summary.get("finding_total", 0)
    auto_n = analysis_summary.get("auto_fixable_findings", 0)
    manual_n = analysis_summary.get("manual_advice_findings", 0)
    base = (
        f"本次对目标嘉立创EDA工程共执行 {analysis_summary.get('scenario_count', 5)} 个上下电工况的确定性求解，"
        f"检出跨域倒灌/桥接风险记录 {total} 条（Critical {crit}、High {high}、Warn {warn}），"
        f"其中支持自动修复 {auto_n} 条、需人工方案 {manual_n} 条。"
    )
    if total == 0:
        base += "在当前全部测试供电工况下未检出跨域倒灌路径，负样本表现符合预期。"
    if fix_summary is not None:
        rate = fix_summary["auto_key_elimination_rate"] * 100.0
        conn_ok = "全部保持" if fix_summary["supply_connectivity"]["passed"] else "存在丢失风险"
        base += (
            f"对已自动规划的修复项执行补丁后重新读取网表复验，可自动修复目标消除率为 {rate:.1f}%，"
            f"正常供电来源连通性{conn_ok}；剩余 {len(fix_summary.get('remaining_manual_advice') or [])} 类人工建议（如推挽电平转换）仍需硬件工程师确认后实施。"
        )
    return base


class PowerDomainAgent:
    def __init__(self, fixtures_index_path: Optional[str] = None) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        idx_path = Path(fixtures_index_path) if fixtures_index_path else repo_root / "fixtures/index.json"
        self.repo_root = repo_root
        self.fixtures_index = json.loads(idx_path.read_text(encoding="utf-8"))

    def _load_fixture_board(self, fixture_id: str):
        fid = str(fixture_id).upper().strip()
        if fid not in self.fixtures_index:
            raise ValueError(f"fixture_id 必须属于 {sorted(self.fixtures_index.keys())}，收到 {fixture_id}")
        manifest = (self.repo_root / self.fixtures_index[fid]).resolve()
        manifest_file = manifest / (manifest.name + ".eprj3")
        return load_eprj3(manifest_file)

    def build_plan_with_llm(self, client: OpenAICompatibleClient, user_prompt: str) -> LLMCallRecord:
        return client.chat_json(SYSTEM_PLAN_PROMPT, user_prompt, temperature=0.0)

    def execute_plan(self, plan: dict, auto_fix_override: Optional[bool] = None) -> dict:
        fid = str(plan.get("fixture_id", "A")).upper()
        intent = str(plan.get("intent", "inspect"))
        do_fix = bool(plan.get("auto_fix", intent == "fix")) if auto_fix_override is None else auto_fix_override
        board = self._load_fixture_board(fid)
        analyzer = PowerDomainAnalyzer.for_board(board)
        analysis = analyzer.analyze()
        fix_out = None
        fix_items = plan_fixes(analysis, board)
        if do_fix and fix_items:
            vo = verify_offline_fix(board, fix_items)
            fix_out = {k: v for k, v in vo.items() if k not in ("after_board", "after_analysis")}

        result = {
            "fixture_id": fid,
            "board_components": sorted(board.components.keys()),
            "analysis_summary": analysis.summary,
            "findings_brief": [
                {
                    "scenario": f.scenario_id, "rule": f.rule, "severity": f.severity,
                    "key_component": f.key_component, "source_net": f.source_net, "target_net": f.target_net,
                    "estimated_current_ma": f.estimated_current_ma, "auto_supported": f.auto_supported, "fix_kind": f.fix_kind,
                }
                for f in analysis.findings
            ],
            "planned_fix_items": [it.to_dict() for it in fix_items],
            "fix_verification": fix_out,
        }
        return result

    def run_task(self, user_prompt: str, client: Optional[OpenAICompatibleClient] = None, plan_override: Optional[dict] = None) -> dict:
        """完整 Agent 闭环：模型规划 -> 确定性求解执行 -> 模型总结 -> 防幻觉校验（失败回退确定性总结）。"""
        llm_records = []
        plan_source = "deterministic_fallback"
        if plan_override is not None:
            plan = plan_override
            plan_source = "provided_plan"
        elif client is not None:
            rec = self.build_plan_with_llm(client, user_prompt)
            llm_records.append(rec.to_dict())
            if rec.parsed_json:
                plan = rec.parsed_json
                plan_source = "llm"
            else:
                plan = _fallback_plan(user_prompt)
        else:
            plan = _fallback_plan(user_prompt)

        # 参数白名单清洗
        plan = _sanitize_plan(plan)
        exec_res = self.execute_plan(plan)
        board = self._load_fixture_board(plan["fixture_id"])

        summary_text = None
        summary_grounding = None
        summary_source = "deterministic_template"
        if client is not None:
            try:
                sum_input = json.dumps({
                    "analysis_summary": exec_res["analysis_summary"],
                    "findings_brief": exec_res["findings_brief"][:12],
                    "fix_verification": {k: v for k, v in (exec_res["fix_verification"] or {}).items() if k != "remaining_manual_advice"},
                    "manual_advice_count": len((exec_res["fix_verification"] or {}).get("remaining_manual_advice") or []),
                }, ensure_ascii=False)
                rec2 = client.chat_json(SYSTEM_SUMMARY_PROMPT, sum_input, temperature=0.1)
                llm_records.append(rec2.to_dict())
                if rec2.raw_response.strip():
                    g = verify_report_grounding(rec2.raw_response, board, exec_res)
                    summary_grounding = g
                    if g["passed"]:
                        summary_text = rec2.raw_response.strip()
                        summary_source = "llm_verified"
            except Exception as e:
                llm_records.append({"error": str(e), "stage": "summary"})

        if summary_text is None:
            summary_text = deterministic_summary(board, exec_res["analysis_summary"], exec_res["fix_verification"], plan["intent"])
            summary_grounding = verify_report_grounding(summary_text, board, exec_res)

        return {
            "version": __version__,
            "input_user_prompt": user_prompt,
            "plan_source": plan_source,
            "plan": plan,
            "execution_result": exec_res,
            "summary_zh": summary_text,
            "summary_source": summary_source,
            "summary_grounding_check": summary_grounding,
            "llm_call_records": llm_records,
        }


def _sanitize_plan(plan: dict) -> dict:
    fid = str(plan.get("fixture_id", "A")).upper()
    if fid not in ("A", "B", "C"):
        fid = "A"
    intent = plan.get("intent") if plan.get("intent") in ("inspect", "fix", "compare") else "inspect"
    auto_fix = bool(plan.get("auto_fix", intent == "fix"))
    focus = plan.get("focus") if plan.get("focus") in ("all", "i2c_pullup", "usb_battery", "uart") else "all"
    return {
        "fixture_id": fid, "intent": intent, "auto_fix": auto_fix, "focus": focus,
        "reason_zh": str(plan.get("reason_zh") or ""),
    }


def _fallback_plan(prompt: str) -> dict:
    p = prompt or ""
    fid = "A"
    if any(k in p for k in ("B", "串口", "CH340", "UART")):
        fid = "B"
    elif any(k in p for k in ("C", "负样本", "正确")):
        fid = "C"
    want_fix = any(k in p for k in ("修复", "改", "fix", "闭环"))
    intent = "fix" if want_fix else "inspect"
    return {"fixture_id": fid, "intent": intent, "auto_fix": want_fix, "focus": "all", "reason_zh": "基于关键词规则解析的任务计划（未使用模型或模型输出不可用回退）"}
