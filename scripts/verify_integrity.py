"""仓库完整性与规则合规结构检查（CI 门禁脚本，零第三方依赖）。

检查项（任一不满足返回退出码 1）：
1. 全部 git 跟踪文本文件中不得出现疑似 API 密钥（如 sk- 后接 24 位以上字符），防止密钥误提交；
2. README.md 包含精确参赛话题 `#嘉立创EDA AI生态热身赛`；
3. 盲测任务集 `scripts/eval_samples_v2.json` 题面不得泄题（不得出现 "A 板"/"B 板" 或直接写 fixture_id 字母答案）；
4. 已落盘的 v2 模型评测记录（eval_results/model_eval_*v2*.json）必须全部对应同一个 work_git_commit、同一个盲测套件，
   且带有 system_plan_prompt_sha256；
5. 最新 `case_suite_report.json` 案例权重总和为 100%（±1e-6）且所有案例通过（先运行 run_case_suite.py 再运行本脚本）。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def tracked_files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=str(ROOT), capture_output=True, text=True, timeout=20, check=True)
        return [ROOT / line.strip() for line in out.stdout.splitlines() if line.strip()]
    except Exception:
        return [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]


def main() -> int:
    errors: list[str] = []

    # 1. 密钥泄露扫描（排除文档中占位的 "sk-你的真实Key" 等非十六进制/非随机串）
    key_pat = re.compile(r"\bsk-[A-Za-z0-9]{24,}\b")
    for f in tracked_files():
        if not f.is_file() or f.suffix.lower() in (".png", ".zip", ".pdf", ".epcb2"):
            continue
        try:
            txt = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for m in key_pat.finditer(txt):
            errors.append(f"疑似明文 API 密钥出现在 {f.relative_to(ROOT)}: 前缀 {m.group(0)[:8]}...")

    # 2. 精确参赛话题检查
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    if "#嘉立创EDA AI生态热身赛" not in readme:
        errors.append("README.md 缺少精确话题 #嘉立创EDA AI生态热身赛")

    # 3. 盲测题面泄题检查
    suite_path = ROOT / "scripts" / "eval_samples_v2.json"
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    leak_pat = re.compile(r"(?<![A-Za-z0-9_\-])[ABCDE]\s*板|[\"“'][ABCDE][\"”']")
    for s in suite["samples"]:
        m = leak_pat.search(s["prompt"])
        if m:
            errors.append(f"盲测样例 {s['id']} 题面疑似泄露板号/答案标签: {m.group(0)!r}")
        # 期望答案不得原样出现在提示词中
        fid_hint = f'"{s["expected"]["fixture_id"]}"'
        if fid_hint in s["prompt"]:
            errors.append(f"盲测样例 {s['id']} 题面直接包含期望 fixture_id 字符串")

    # 4. v2 模型记录 commit 与测试集一致性
    v2_files = sorted((ROOT / "eval_results").glob("model_eval_*v2*.json"))
    if not v2_files:
        errors.append("eval_results 下未找到任何 v2 模型评测记录")
    commits = set()
    for f in v2_files:
        d = json.loads(f.read_text(encoding="utf-8"))
        commits.add(d.get("work_git_commit"))
        if d.get("suite_file") != "scripts/eval_samples_v2.json":
            errors.append(f"{f.name} 的 suite_file 不是 scripts/eval_samples_v2.json: {d.get('suite_file')}")
        if not d.get("system_plan_prompt_sha256"):
            errors.append(f"{f.name} 缺少 system_plan_prompt_sha256")
    if len(commits) > 1:
        errors.append(f"v2 模型记录不在同一 work_git_commit 上: {sorted(commits)}")

    # 5. 案例权重与通过率检查
    acc_md = (ROOT / "docs" / "acceptance.md").read_text(encoding="utf-8")
    g_weights = [int(x) for x in re.findall(r"\| G[0-9A-Z-]* \|[^\n]+\| (\d+)% \|", acc_md)]
    if not g_weights or sum(g_weights) != 100:
        errors.append(f"docs/acceptance.md 目标权重之和不为 100%: {g_weights} (sum={sum(g_weights)})")

    rep_path = ROOT / "eval_results" / "case_suite_report.json"
    if rep_path.is_file():
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        wsum = sum(c["weight"] for c in rep.get("cases", []))
        if abs(wsum - 1.0) > 1e-6:
            errors.append(f"case_suite 案例权重之和不为 1.0: {wsum}")
        if not rep.get("all_cases_passed"):
            errors.append("case_suite 存在未通过的验收案例（all_cases_passed=False）")
    else:
        errors.append("未找到 eval_results/case_suite_report.json，请先运行 run_case_suite.py")

    if errors:
        print("INTEGRITY CHECK FAILED:")
        for e in errors:
            print(" -", e)
        return 1

    print(f"INTEGRITY CHECK PASSED: 无密钥泄露、README 话题正确、盲测 v2 零题面泄题、{len(v2_files)} 份 v2 模型记录统一 commit {list(commits)[0][:8]}、案例权重=100% 且全过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
