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


if __name__ == "__main__":
    unittest.main()
