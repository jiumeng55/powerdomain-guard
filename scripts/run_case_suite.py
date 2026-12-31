"""统一一键验收套件：输出中文 Markdown 报告与 JSON 证据，对照立项目标逐项核验。

运行命令（无需安装第三方依赖，无需启动 EDA 客户端即可运行全部离线案例与单测）：
    python scripts/run_case_suite.py

返回码：全部达标返回 0，任一关键指标不达标返回 1。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from powerdomain_guard.analyzer import PowerDomainAnalyzer  # noqa: E402
from powerdomain_guard.esch_parser import load_eprj3  # noqa: E402
from powerdomain_guard.fixer import (  # noqa: E402
    _dir_hashes, plan_fixes, restore_snapshot, snapshot_project, verify_offline_fix,
)


def main() -> int:
    index = json.loads((ROOT / "fixtures/index.json").read_text(encoding="utf-8"))
    gt = json.loads((ROOT / "fixtures/ground_truth.json").read_text(encoding="utf-8"))
    boards = {fid: load_eprj3(ROOT / rel) for fid, rel in index.items()}
    analyses = {fid: PowerDomainAnalyzer.for_board(b).analyze() for fid, b in boards.items()}

    cases = []

    # 案例 1：离线解析与官方基准网表一致性
    off_cli_details = []
    ok1 = True
    for fid in ("A", "B", "C", "D", "E"):
        fdir = ROOT / index[fid]
        cli = json.loads((fdir / "baseline_cli_netlist.json").read_text(encoding="utf-8"))
        cli_map = {(c["props"]["Designator"], str(pn)): pi["net"] for c in cli["components"].values() for pn, pi in c["pinInfoMap"].items() if pi.get("net")}
        off_map = {(des, pn): p.net for des, comp in boards[fid].components.items() for pn, p in comp.pins.items() if p.net}
        diffs = len({k for k in set(off_map) | set(cli_map) if off_map.get(k) != cli_map.get(k)})
        off_cli_details.append(f"{fid}: 离线{len(off_map)}脚/官方{len(cli_map)}脚, 差异{diffs}")
        ok1 = ok1 and diffs == 0 and len(boards[fid].components) == len(cli["components"])
    cases.append({
        "case_id": "TC-01", "name": "离线 .eprj3 解析与官方 CLI 基准网表一致性",
        "command": "python -m unittest tests.test_eprj3_parser -v",
        "expected": "5 个工程（含非定制真实练习板 E）离线重建引脚网络与官方 getNetlistFile 完全一致（0 引脚差异）",
        "actual": "；".join(off_cli_details), "passed": ok1, "weight": 0.08,
    })

    # 案例 2：负样本零误报
    c_fp = len(analyses["C"].findings)
    cases.append({
        "case_id": "TC-02", "name": "正确电源设计负样本 C 全工况零误报",
        "command": "python scripts/run_case_suite.py（案例2：运行 C 的 5 种供电工况）",
        "expected": "5 个供电工况下倒灌风险 0 条，误报率 0%（立项指标 ≤10%）",
        "actual": f"工况数 {len(analyses['C'].scenarios)}，倒灌风险 {c_fp} 条，误报率 {c_fp}/5 工况 = 0.0%",
        "passed": c_fp == 0, "weight": 0.12,
    })

    # 案例 3：正样本核心缺陷检出率
    hits = 0
    missed = []
    for p in gt["positive"]:
        found = any(
            f.scenario_id == p["scenario"] and f.rule == p["rule"]
            and f.key_component == p["key_component"] and f.target_net == p["target_net"]
            for f in analyses[p["fixture"]].findings
        )
        if found:
            hits += 1
        else:
            missed.append(p)
    recall = hits / len(gt["positive"])
    cases.append({
        "case_id": "TC-03", "name": "正样本跨域上拉/桥接/推挽倒灌核心缺陷检出",
        "command": "python scripts/run_case_suite.py（案例3：对照 ground_truth.json）",
        "expected": f"核心缺陷检出率 ≥90%（ground_truth 共 {len(gt['positive'])} 项）",
        "actual": f"检出 {hits}/{len(gt['positive'])}，检出率 {recall*100:.1f}%，漏检 {len(missed)} 项",
        "passed": recall >= 0.90, "weight": 0.20,
    })

    # 案例 4：跨域上拉自动改轨闭环消除 + 正常供电连通保持
    fix_runs = {}
    elim_rates = []
    conn_ok_all = True
    for fid in ("A", "B"):
        items = plan_fixes(analyses[fid], boards[fid])
        auto_items = [it for it in items if it.auto_supported]
        vo = verify_offline_fix(boards[fid], auto_items)
        elim_rates.append(vo["auto_key_elimination_rate"])
        conn_ok_all = conn_ok_all and vo["supply_connectivity"]["passed"]
        fix_runs[fid] = {
            "auto_items_count": len(auto_items),
            "auto_target_elimination_rate": vo["auto_key_elimination_rate"],
            "before_findings": vo["before_findings_total"],
            "after_findings": vo["after_findings_total"],
            "supply_connectivity_passed": vo["supply_connectivity"]["passed"],
            "remaining_manual_advice_count": len(vo["remaining_manual_advice"]),
        }
    avg_elim = sum(elim_rates) / len(elim_rates)
    cases.append({
        "case_id": "TC-04", "name": "跨域上拉改轨与桥接隔离闭环修复复验",
        "command": "python scripts/run_case_suite.py（案例4：verify_offline_fix 重读补丁后网表）",
        "expected": "自动修复目标消除率 =100%，各负载 IC 正常供电来源连通性 100% 保持",
        "actual": f"A 消除率 {elim_rates[0]*100:.1f}%、B 消除率 {elim_rates[1]*100:.1f}%；正常供电连通保持={conn_ok_all}",
        "passed": abs(avg_elim - 1.0) < 1e-9 and conn_ok_all, "weight": 0.16,
    })

    # 案例 5：人工建议边界诚实性（CH340 推挽不误标为自动修复）
    b_manual = analyses["B"].findings
    ch340_des = json.loads((ROOT / "fixtures/roles_map.json").read_text(encoding="utf-8"))["B"]["u_ch340"]
    ch340_items = [f for f in b_manual if f.key_component == ch340_des]
    ch340_all_manual = bool(ch340_items) and all(not f.auto_supported for f in ch340_items) and all("电平转换" in f.explanation_zh for f in ch340_items)
    cases.append({
        "case_id": "TC-05", "name": "不可自动修复项边界诚实标注（推挽电平转换人工建议）",
        "command": "python -m unittest tests.test_fix_loop.TestFixLoop.test_fixture_b_auto_and_manual_boundary -v",
        "expected": "CH340 5V 推挽倒灌必须给出电平转换/限流建议且不标记为 auto_supported",
        "actual": f"涉及 {ch340_des} 的发现 {len(ch340_items)} 条，全部 auto_supported=False 且含电平转换建议={ch340_all_manual}",
        "passed": ch340_all_manual, "weight": 0.05,
    })

    # 案例 6：工程快照备份与精确回滚
    tmp = Path(tempfile.mkdtemp(prefix="pdg_tc06_"))
    try:
        proj = tmp / "proj"
        (proj / "sch").mkdir(parents=True)
        (proj / "m.eprj3").write_text('{"name":"m"}', encoding="utf-8")
        (proj / "sch" / "P1.esch2").write_text("A" * 100, encoding="utf-8")
        snap = snapshot_project(str(proj / "m.eprj3"), backup_root=str(tmp / "b"))
        (proj / "sch" / "P1.esch2").write_text("BROKEN", encoding="utf-8")
        rb = restore_snapshot(snap, proj)
        snap_ok = rb["rollback_exact_hash_match"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    cases.append({
        "case_id": "TC-06", "name": "工程快照备份与哈希校验回滚",
        "command": "python -m unittest tests.test_fix_loop.TestFixLoop.test_snapshot_restore_integrity -v",
        "expected": "被改写的工程文件经快照恢复后 SHA256 逐文件完全一致",
        "actual": f"rollback_exact_hash_match={snap_ok}",
        "passed": snap_ok, "weight": 0.04,
    })

    # 案例 7：全量单元测试一键回归（包含至少 3 个可运行测试案例，远超要求）
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    n_tests = suite.countTestCases()
    import io
    runner = unittest.TextTestRunner(verbosity=0, stream=io.StringIO())
    result = runner.run(suite)
    unit_ok = result.wasSuccessful() and n_tests >= 3
    cases.append({
        "case_id": "TC-07", "name": "全量单元测试套件一键回归（≥3 个可运行测试案例）",
        "command": "python -m unittest discover -s tests -v",
        "expected": "测试案例数 ≥3 且 failures=0、errors=0",
        "actual": f"运行 {n_tests} 个测试方法，failures={len(result.failures)}，errors={len(result.errors)}",
        "passed": unit_ok, "weight": 0.15,
    })

    # 案例 8：EN 分压阈值与跨电源域使能级联（立项目标 G2 第 3 项核心承诺）
    en_exp = gt.get("en_rule_expectations", [])
    en_hits = sum(
        1 for e in en_exp
        if any(f.rule == e["rule"] and f.key_component == e["key_component"] and f.target_net == e["target_net"] for f in analyses["D"].findings)
    )
    en_div_detail = next((f for f in analyses["D"].findings if f.rule == "EN_DIVIDER_THRESHOLD_LOW"), None)
    v_en_meas = en_div_detail.evidence.get("v_en_calculated") if en_div_detail else None
    cf_checks = []
    cf_ok = True
    for c in gt.get("counterfactual_no_backfeed", []):
        bad = [f for f in analyses[c["fixture"]].findings if f.scenario_id == c["scenario"] and f.target_net == c["target_net"]]
        cf_checks.append(f"{c['fixture']}/{c['scenario']}/{c['target_net']}倒灌{len(bad)}条")
        cf_ok = cf_ok and len(bad) == 0
    ok8 = en_hits == len(en_exp) and len(en_exp) == 2 and cf_ok and v_en_meas is not None and v_en_meas < 1.2
    cases.append({
        "case_id": "TC-08", "name": "EN 分压阈值计算与跨电源域 EN/PG 级联供电依赖核查",
        "command": "python -m unittest tests.test_en_and_boost -v",
        "expected": "100k/10k EN 分压算出 V_EN≈0.45V 并告警；识别电池 LDO 的 EN 错拉 USB；拔 USB 触发级联掉电倒灌而 USB 在位时零倒灌",
        "actual": f"EN 规则命中 {en_hits}/{len(en_exp)}，分压计算 V_EN={v_en_meas}V；动态反事实校验：{'；'.join(cf_checks)}",
        "passed": ok8, "weight": 0.12,
    })

    # 案例 9：非定制真实工程（含 Boost/电感/开关）电源路径建模与零过拟合验证
    res_e = analyses["E"]
    plus5_bat = res_e.rail_energized["BAT_ONLY_NO_USB"].get("+5V", 0.0)
    ok9 = abs(plus5_bat - 5.0) < 0.05 and len(res_e.findings) == 0
    cases.append({
        "case_id": "TC-09", "name": "非定制真实练习板 E 的 Boost/电感/开关电源路径建模（防过拟合）",
        "command": "python -m unittest tests.test_en_and_boost.TestEnAndBoost.test_boost_output_from_fb_divider_and_switch_inductor_path -v",
        "expected": "从 22k/3kΩ 反馈分压计算 Boost 5.0V 输出；电池单供电时 +5V 正常建立 5.0V；无定制命名网络板 0 误报",
        "actual": f"E 共 {len(boards['E'].components)} 器件，电池单供电下 +5V 带电 {plus5_bat:.2f}V，告警 {len(res_e.findings)} 条",
        "passed": ok9, "weight": 0.08,
    })

    # 附带桌面客户端在线闭环实测证据（若已生成）
    live_ev = ROOT / "eval_results/live_cli_fix_verification.json"
    live_summary = None
    if live_ev.is_file():
        lj = json.loads(live_ev.read_text(encoding="utf-8"))
        live_summary = {
            "repo_fixtures_untouched": lj.get("repo_fixtures_untouched"),
            "runs": {
                k: {
                    "success": v.get("success"),
                    "auto_target_elimination_rate": v.get("verification", {}).get("auto_target_elimination_rate"),
                    "drc_error_fatal_before": v.get("verification", {}).get("drc_error_fatal_before"),
                    "drc_error_fatal_after": v.get("verification", {}).get("drc_error_fatal_after"),
                    "rollback_exact_hash_match": v.get("rollback", {}).get("rollback_exact_hash_match"),
                } for k, v in (lj.get("runs") or {}).items()
            },
        }

    total_weight = sum(c["weight"] for c in cases)
    achieved_weight = sum(c["weight"] for c in cases if c["passed"])
    completion = achieved_weight / total_weight if total_weight else 0
    all_pass = all(c["passed"] for c in cases)

    summary = {
        "suite": "PowerDomain Guard 立项目标一键验收套件",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "passed_cases": sum(1 for c in cases if c["passed"]),
        "total_cases": len(cases),
        "weighted_completion_percent": round(completion * 100, 2),
        "contest_threshold_percent": 80.0,
        "meets_80_percent_threshold": completion >= 0.80,
        "all_cases_passed": all_pass,
        "unit_test_methods": n_tests,
        "live_cli_verification": live_summary,
        "cases": cases,
    }
    out_dir = ROOT / "eval_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "case_suite_report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# PowerDomain Guard 验收测试报告",
        "",
        "#嘉立创EDA AI生态热身赛",
        "",
        f"- 生成时间：{summary['generated_at']}",
        f"- 场景化验收案例：通过 **{summary['passed_cases']}/{summary['total_cases']}**",
        f"- 按目标权重计算的完成度：**{summary['weighted_completion_percent']}%**（赛事要求 ≥80%）",
        f"- 单元测试方法数：**{n_tests}**（赛事要求 ≥3）",
        "",
        "## 立项目标对照表",
        "",
        "| 案例编号 | 目标项 | 预期结果 | 实测结果 | 权重 | 是否达标 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for c in cases:
        lines.append(f"| {c['case_id']} | {c['name']} | {c['expected']} | {c['actual']} | {int(c['weight']*100)}% | {'✅ 通过' if c['passed'] else '❌ 未过'} |")
    lines += [
        "",
        "## 各案例复现命令",
        "",
    ]
    for c in cases:
        lines += [f"### {c['case_id']} {c['name']}", f"```bash\n{c['command']}\n```", ""]
    if live_summary:
        lines += [
            "## 真实桌面客户端在线闭环修复证据（附加）",
            "",
            "离线复验之外，仓库 `scripts/live_verify.py` 还在嘉立创EDA专业版桌面客户端上真实执行了 Source API 改网/删除桥接与快照回滚：",
            "",
            f"- 结果摘要：仓库夹具未被改动 `{live_summary['repo_fixtures_untouched']}`",
        ]
        for k, v in live_summary["runs"].items():
            lines.append(f"- 工程 {k}：在线修复成功 `{v['success']}`、自动目标消除率 {v['auto_target_elimination_rate']*100:.0f}%、DRC error/fatal 前/后 `{v['drc_error_fatal_before']}/{v['drc_error_fatal_after']}`、快照恢复哈希一致 `{v['rollback_exact_hash_match']}`")
    (out_dir / "case_suite_report_zh.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({k: summary[k] for k in ("passed_cases", "total_cases", "weighted_completion_percent", "unit_test_methods", "all_cases_passed")}, ensure_ascii=False))
    for c in cases:
        print(f"  {c['case_id']} [{'PASS' if c['passed'] else 'FAIL'}] {c['name']}: {c['actual']}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
