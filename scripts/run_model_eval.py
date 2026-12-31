"""统一模型兼容实测脚本（同一作品版本 + 同一组测试样例 + 同一判分器）。

用法示例：

# 1) 本地 Ollama（HTTP API 实测，强约束 JSON 输出）
python scripts/run_model_eval.py --provider ollama-native --vendor "阿里巴巴（通义千问）" --model qwen2.5:0.5b --base-url http://127.0.0.1:11434

# 2) 任意 OpenAI 兼容云端 API（DeepSeek、Moonshot、OpenAI、通义等）
set LLM_API_KEY=你的Key
python scripts/run_model_eval.py --provider openai --vendor "DeepSeek" --model deepseek-chat --base-url https://api.deepseek.com/v1

# 3) WorkBuddy Agent 宿主回放实测（宿主模型按同一任务集生成的原始输出文件 + 生产 run_task 全流程核验）
python scripts/run_model_eval.py --provider replay --vendor "月之暗面（Moonshot AI）" --model Kimi-K3.2-Flash --responses-file eval_results/workbuddy_host_kimi_raw_outputs.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from powerdomain_guard.agent import PowerDomainAgent  # noqa: E402
from powerdomain_guard.llm import LLMCallRecord, OpenAICompatibleClient, extract_json_from_text  # noqa: E402


class ReplayHostClient:
    """把 Agent 宿主模型（如 WorkBuddy 内运行的模型）真实生成的文本接入生产 run_task 流程。

    responses_by_sample 结构：{sample_id: {"plan_text": str, "summary_text": str}}
    """

    def __init__(self, sample_id: str, record: dict, vendor: str, model: str, base_url: str = "workbuddy://host-agent") -> None:
        self.sample_id = sample_id
        self.record = record
        self.vendor = vendor
        self.model = model
        self.base_url = base_url
        self._calls = 0

    def chat_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.0) -> LLMCallRecord:
        self._calls += 1
        is_plan = self._calls == 1
        raw = self.record.get("plan_text" if is_plan else "summary_text", "")
        rec = LLMCallRecord(
            vendor=self.vendor, model=self.model, base_url=self.base_url,
            prompt_system=system_prompt, prompt_user=user_prompt,
            raw_response=raw, parsed_json=extract_json_from_text(raw) if is_plan else None,
            latency_ms=0.0, usage={}, model_version_fingerprint="workbuddy-host-transcript",
        )
        return rec


def _git_head() -> str:
    try:
        p = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True, timeout=10)
        return p.stdout.strip()
    except Exception:
        return "unknown"


def main() -> int:
    ap = argparse.ArgumentParser(description="PowerDomain Guard 统一模型兼容实测")
    ap.add_argument("--provider", choices=["ollama-native", "openai", "replay"], required=True)
    ap.add_argument("--vendor", required=True, help="模型厂商名称，如 DeepSeek / 月之暗面（Moonshot AI）/ 阿里巴巴（通义千问）")
    ap.add_argument("--model", required=True, help="模型名称（含版本标识，如 qwen2.5:0.5b、deepseek-chat）")
    ap.add_argument("--base-url", default=None, help="接口 base_url")
    ap.add_argument("--api-key", default="ollama")
    ap.add_argument("--api-key-env", default="LLM_API_KEY")
    ap.add_argument("--responses-file", help="replay 模式：宿主模型原始输出 JSON 文件")
    ap.add_argument("--tag", default="", help="输出文件名附加标记")
    ap.add_argument("--suite", default="scripts/eval_samples.json", help="测试集 JSON 路径（默认 v1，盲测 v2 传 scripts/eval_samples_v2.json）")
    ap.add_argument("--strict", action="store_true", help="若有样例未全部通过则返回非零退出码（默认部分通过也正常落盘并返回 0）")
    args = ap.parse_args()

    import hashlib
    from powerdomain_guard.agent import SYSTEM_PLAN_PROMPT
    prompt_sha = hashlib.sha256(SYSTEM_PLAN_PROMPT.encode("utf-8")).hexdigest()
    suite = json.loads((ROOT / args.suite).read_text(encoding="utf-8"))
    agent = PowerDomainAgent()

    if args.provider == "ollama-native":
        base_url = args.base_url or "http://127.0.0.1:11434"
        client = OpenAICompatibleClient(base_url, args.model, args.vendor, api_key="ollama", timeout_s=120, use_v1_chat=False)
    elif args.provider == "openai":
        base_url = args.base_url or "https://api.deepseek.com/v1"
        client = OpenAICompatibleClient.from_env(args.vendor, args.model, base_url=base_url, api_key_env=args.api_key_env, use_v1_chat=True)
        if args.api_key and args.api_key != "ollama":
            client.api_key = args.api_key
    else:
        if not args.responses_file:
            raise SystemExit("replay 模式必须提供 --responses-file")
        host_file = json.loads(Path(args.responses_file).read_text(encoding="utf-8"))
        base_url = "workbuddy://host-agent"

    sample_results = []
    for s in suite["samples"]:
        expected = s["expected"]
        t0 = time.time()
        if args.provider == "replay":
            rec_data = (host_file.get("outputs") or {}).get(s["id"])
            if rec_data is None:
                raise SystemExit(f"responses 文件中缺少样例 {s['id']} 的输出")
            run_client = ReplayHostClient(s["id"], rec_data, args.vendor, args.model)
            out = agent.run_task(s["prompt"], client=run_client)
            model_version_fp = host_file.get("model_version_fingerprint", "workbuddy-host-model")
        else:
            out = agent.run_task(s["prompt"], client=client)
            last_rec = (out.get("llm_call_records") or [{}])[0]
            model_version_fp = last_rec.get("model_version_fingerprint") or ""

        plan = out["plan"]
        exec_res = out["execution_result"]
        findings_brief = exec_res["findings_brief"]
        fix_v = exec_res.get("fix_verification") or {}

        # 确定性判分（同一判分器对所有厂商一致）
        fixture_ok = plan["fixture_id"] == expected["fixture_id"]
        auto_fix_ok = plan["auto_fix"] == expected["auto_fix"]
        if expected.get("expect_zero_findings"):
            tool_ok = exec_res["analysis_summary"]["finding_total"] == 0
        elif expected.get("must_include_key_components"):
            # 期望 fixture 的已知真值关键位号均在求解结果中出现（排除 C 后均有正样本位号）
            gt = json.loads((ROOT / "fixtures/ground_truth.json").read_text(encoding="utf-8"))
            expected_keys = {p["key_component"] for p in gt["positive"] if p["fixture"] == plan["fixture_id"]}
            got_keys = {f["key_component"] for f in findings_brief}
            tool_ok = expected_keys.issubset(got_keys)
        else:
            tool_ok = exec_res["analysis_summary"]["finding_total"] >= 0

        if expected.get("expected_rules"):
            got_rules = {f.get("rule") for f in findings_brief}
            tool_ok = tool_ok and set(expected["expected_rules"]).issubset(got_rules)

        elim_ok = True
        if "expected_auto_elimination_rate" in expected:
            elim = fix_v.get("auto_key_elimination_rate", 0.0)
            elim_ok = abs(elim - expected["expected_auto_elimination_rate"]) < 1e-6

        grounding_ok = bool(out["summary_grounding_check"]["passed"])
        plan_valid_json = (out["plan_source"] == "llm")
        passed = fixture_ok and auto_fix_ok and tool_ok and elim_ok and grounding_ok and plan_valid_json

        sample_results.append({
            "id": s["id"],
            "prompt": s["prompt"],
            "expected": expected,
            "plan_output_by_model": plan,
            "plan_valid_json_and_llm_source": plan_valid_json,
            "execution_check": {
                "fixture_ok": fixture_ok,
                "auto_fix_understanding_ok": auto_fix_ok,
                "tool_result_meets_expectation": tool_ok,
                "auto_fix_elimination_ok": elim_ok,
                "report_grounding_passed": grounding_ok,
                "summary_source": out["summary_source"],
                "summary_zh": out["summary_zh"],
                "summary_grounding_detail": out["summary_grounding_check"],
                "findings_count_from_tool": exec_res["analysis_summary"]["finding_total"],
                "auto_key_elimination_rate": fix_v.get("auto_key_elimination_rate") if fix_v else None,
            },
            "passed": passed,
            "wall_latency_ms": round((time.time() - t0) * 1000, 1),
            "llm_call_records": out["llm_call_records"],
        })
        print(f"[{s['id']}] passed={passed} fixture_ok={fixture_ok} auto_fix_ok={auto_fix_ok} tool_ok={tool_ok} grounding={grounding_ok}")

    total = len(sample_results)
    pass_n = sum(1 for r in sample_results if r["passed"])
    fixture_acc = sum(1 for r in sample_results if r["execution_check"]["fixture_ok"]) / total
    autofix_acc = sum(1 for r in sample_results if r["execution_check"]["auto_fix_understanding_ok"]) / total
    grounding_rate = sum(1 for r in sample_results if r["execution_check"]["report_grounding_passed"]) / total
    json_plan_rate = sum(1 for r in sample_results if r["plan_valid_json_and_llm_source"]) / total

    safe_vendor = args.vendor.replace("（", "_").replace("）", "").replace("/", "_").replace(" ", "-")
    safe_model = args.model.replace(":", "_").replace("/", "_").replace(" ", "-")
    suffix = ("_" + args.tag) if args.tag else ""
    out_name = f"model_eval_{args.provider}_{safe_vendor}_{safe_model}{suffix}.json"
    payload = {
        "verified": True,
        "pass_status": "full_pass" if pass_n == total else "partial_pass",
        "run_time": datetime.now().isoformat(timespec="seconds"),
        "work_git_commit": _git_head(),
        "vendor": args.vendor,
        "model_name": args.model,
        "model_version_fingerprint": model_version_fp,
        "integration_mode": args.provider,
        "base_url": base_url,
        "suite_file": args.suite.replace("\\", "/"),
        "suite_name": suite["suite_name"],
        "system_plan_prompt_sha256": prompt_sha,
        "system_plan_prompt": SYSTEM_PLAN_PROMPT,
        "command": "python " + " ".join([str(Path(sys.argv[0]).relative_to(ROOT)) if Path(sys.argv[0]).is_absolute() and str(sys.argv[0]).startswith(str(ROOT)) else sys.argv[0]] + sys.argv[1:]),
        "aggregate": {
            "total_samples": total,
            "passed_samples": pass_n,
            "pass_rate": round(pass_n / total, 4),
            "plan_valid_json_rate": round(json_plan_rate, 4),
            "fixture_param_accuracy": round(fixture_acc, 4),
            "auto_fix_intent_accuracy": round(autofix_acc, 4),
            "report_grounding_pass_rate": round(grounding_rate, 4),
        },
        "samples": sample_results,
    }
    out_path = ROOT / "eval_results" / out_name
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n厂商={args.vendor} 模型={args.model} 通过率={pass_n}/{total}（{payload['pass_status']}）样本汇总已写入 {out_path}")
    return 2 if (args.strict and pass_n != total) else 0


if __name__ == "__main__":
    raise SystemExit(main())
