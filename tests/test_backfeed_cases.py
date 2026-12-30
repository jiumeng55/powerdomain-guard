"""测试案例 3：多供电工况下的跨域倒灌检出率与负样本误报率验收。

运行命令：
    python -m unittest tests.test_backfeed_cases -v

预期结果：
- 正样本 ground_truth.json 中 6 项已声明注入缺陷全部检出（检出率 100%，指标 >=90%）；
- 负样本工程 C 在全部 5 个供电工况下 0 倒灌告警（误报率 0%，指标 <=10%）；
- 电池单供电时 LDO 输入无电则 +3V3 不建立，证明工况充能模型真实计算而非静态预设。
"""

import json
import unittest
from pathlib import Path

from powerdomain_guard.analyzer import PowerDomainAnalyzer
from powerdomain_guard.esch_parser import load_eprj3

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"


class TestBackfeedAnalyzer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = json.loads((FIX / "index.json").read_text(encoding="utf-8"))
        cls.gt = json.loads((FIX / "ground_truth.json").read_text(encoding="utf-8"))
        cls.results = {}
        for fid, rel in cls.index.items():
            board = load_eprj3(ROOT / rel)
            cls.results[fid] = PowerDomainAnalyzer.for_board(board).analyze()

    def test_positive_defect_recall(self):
        matched = 0
        misses = []
        for p in self.gt["positive"]:
            res = self.results[p["fixture"]]
            hits = [
                f for f in res.findings
                if f.scenario_id == p["scenario"] and f.rule == p["rule"]
                and f.key_component == p["key_component"] and f.target_net == p["target_net"]
            ]
            if hits:
                matched += 1
            else:
                misses.append(p)
        recall = matched / len(self.gt["positive"])
        self.assertGreaterEqual(recall, 0.90, f"核心缺陷检出率 {recall:.2%} < 90%，漏检项: {misses}")

    def test_negative_fixture_zero_false_positives(self):
        res = self.results[self.gt["negative_fixture"]]
        self.assertEqual(res.scenarios.__len__(), 5)
        self.assertEqual(len(res.findings), 0, f"负样本出现误报: {[f.to_dict() for f in res.findings]}")

    def test_power_rail_states_follow_physics(self):
        res_a = self.results["A"]
        # USB 拔出时 A 的 LDO VIN 位于 VBUS_5V，因此 +3V3 不应建立
        self.assertNotIn("+3V3", res_a.rail_energized["BAT_ONLY_NO_USB"])
        # 正常上电工况下 LDO 输出 +3V3 应建立为 3.3V
        self.assertAlmostEqual(res_a.rail_energized["BOTH_POWERED"].get("+3V3", 0), 3.3, places=3)


if __name__ == "__main__":
    unittest.main()
