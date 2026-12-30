"""命令行入口（支持离线 .eprj3 分析、修复仿真、在线 CLI 分析与案例套件验收）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .agent import PowerDomainAgent
from .analyzer import PowerDomainAnalyzer
from .esch_parser import load_eprj3
from .fixer import plan_fixes, verify_offline_fix


def _cmd_analyze(args) -> int:
    board = load_eprj3(args.project)
    res = PowerDomainAnalyzer.for_board(board).analyze()
    payload = res.to_dict()
    if args.apply_fix:
        items = plan_fixes(res, board)
        items_auto = [it for it in items if it.auto_supported]
        if items_auto:
            out = verify_offline_fix(board, items_auto)
            payload["fix_plan"] = [it.to_dict() for it in items]
            payload["fix_verification"] = {k: v for k, v in out.items() if k not in ("after_board", "after_analysis")}
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"结果已写入 {args.output}（共 {res.summary['finding_total']} 条发现）")
    else:
        print(text)
    return 0


def _cmd_agent(args) -> int:
    from .llm import OpenAICompatibleClient
    agent = PowerDomainAgent()
    client = None
    if args.base_url and args.model:
        client = OpenAICompatibleClient(
            base_url=args.base_url, model=args.model,
            vendor=args.vendor or args.model,
            api_key=args.api_key or "ollama",
        )
    out = agent.run_task(args.prompt, client=client)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="powerdomain-guard", description="嘉立创EDA 电源域倒灌与时序安全 Agent")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_a = sub.add_parser("analyze", help="离线分析 .eprj3 工程或目录")
    p_a.add_argument("project", help=".eprj3 清单文件路径或所在目录")
    p_a.add_argument("--apply-fix", action="store_true", help="在离线内存副本上生成并复验自动修复补丁")
    p_a.add_argument("-o", "--output", help="输出 JSON 文件路径")
    p_a.set_defaults(func=_cmd_analyze)

    p_ag = sub.add_parser("agent", help="运行 Agent 自然语言工作流（默认本地确定性规划，可指定 OpenAI 兼容模型）")
    p_ag.add_argument("prompt", help="用户自然语言任务描述")
    p_ag.add_argument("--base-url", help="OpenAI 兼容接口地址（如 http://127.0.0.1:11434/v1）")
    p_ag.add_argument("--model", help="模型名称（如 qwen2.5:0.5b、deepseek-chat）")
    p_ag.add_argument("--vendor", help="模型厂商名称")
    p_ag.add_argument("--api-key", default="ollama", help="API Key（本地 Ollama 默认 ollama）")
    p_ag.set_defaults(func=_cmd_agent)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
