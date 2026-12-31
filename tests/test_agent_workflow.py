"""测试案例 5：Agent 工作流编排、白名单参数清洗与防幻觉报告校验。

运行命令：
    python -m unittest tests.test_agent_workflow -v

预期结果：不同自然语言输入能路由到正确夹具与修复意图；模型参数越界被清洗拦截；
捏造不存在的位号（如 R99）的报告会被防幻觉校验器拒绝。
"""

import unittest

from powerdomain_guard.agent import PowerDomainAgent, verify_report_grounding, _sanitize_plan


class TestAgentWorkflow(unittest.TestCase):
    def test_natural_language_routes_fixture_and_intent(self):
        agent = PowerDomainAgent()
        out_a = agent.run_task("帮我检查 A 板锂电充电板的上拉倒灌并自动修复")
        self.assertEqual(out_a["plan"]["fixture_id"], "A")
        self.assertTrue(out_a["plan"]["auto_fix"])
        self.assertTrue(out_a["summary_grounding_check"]["passed"])

        out_c = agent.run_task("只检查 C 这块负样本板有没有误报")
        self.assertEqual(out_c["plan"]["fixture_id"], "C")
        self.assertFalse(out_c["plan"]["auto_fix"])
        self.assertEqual(out_c["execution_result"]["analysis_summary"]["finding_total"], 0)

    def test_whitelist_sanitizer_blocks_unknown_values(self):
        p = _sanitize_plan({"fixture_id": "../../etc/passwd", "intent": "drop_all", "auto_fix": "yes", "focus": "hack"})
        self.assertEqual(p["fixture_id"], "A")
        self.assertEqual(p["intent"], "inspect")
        self.assertEqual(p["focus"], "all")

    def test_report_grounding_rejects_fabricated_designator(self):
        agent = PowerDomainAgent()
        board = agent._load_fixture_board("A")
        fake_text = "检查发现电阻 R99 严重倒灌，电压约 4.4V，建议直接短接 R99 处理。"
        check = verify_report_grounding(fake_text, board, {"findings_brief": []})
        self.assertFalse(check["passed"])
        self.assertIn("R99", check["unknown_designators"])

    def test_agent_run_task_returns_real_findings(self):
        agent = PowerDomainAgent()
        out = agent.run_task("检查 A 板上拉与桥接问题")
        kc = {f["key_component"] for f in out["execution_result"]["findings_brief"]}
        self.assertTrue({"R5", "R6", "R7"}.issubset(kc), f"实际位号 {kc}")


    def test_sanitize_supports_de_and_fallback_avoids_usb_false_b(self):
        from powerdomain_guard.agent import _sanitize_plan, _fallback_plan
        self.assertEqual(_sanitize_plan({"fixture_id": "d"})["fixture_id"], "D")
        self.assertEqual(_sanitize_plan({"fixture_id": "E"})["fixture_id"], "E")
        self.assertEqual(_fallback_plan("检查 Type-C USB 充电板的跨域上拉问题")["fixture_id"], "A")
        self.assertFalse(_fallback_plan("不要自动修复，只检查 A 板")["auto_fix"])

    def test_zero_finding_hallucination_rejected(self):
        b = PowerDomainAgent()._load_fixture_board("C")
        ev = {"analysis_summary": {"finding_total": 0}}
        good = verify_report_grounding("在全部测试工况下未检出跨电源域倒灌路径，finding_total 为 0。", b, ev)
        bad = verify_report_grounding("检出 3 条跨域倒灌风险，建议立即返工。", b, ev)
        self.assertTrue(good["passed"])
        self.assertFalse(bad["passed"])


if __name__ == "__main__":
    unittest.main()

