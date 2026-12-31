"""测试案例 8：EN 分压阈值、跨电源域使能级联与真实升压电源路径建模验证。

全部基于官方 lceda-pro CLI 生成的真实 .eprj3 夹具 D（EN 注入缺陷板）与夹具 E（非定制 555 练习板）。
预期结果：
- 夹具 D 准确报告 EN 分压电阻 R5 分压不足（V_EN < 1.2V）与电池 LDO 使能依赖 USB 问题；
- +3V3_BAT 在 USB 在位时正常供电且无倒灌，在拔掉 USB 时因 EN 失去 USB 上拉而掉电并出现倒灌（动态反事实成立）；
- 夹具 E 能从 22k/3kΩ 反馈电阻精确算出 MT3608 升压输出 5.0V，并在电池单供电下由电池经开关/电感正常带起 +5V；
- 负样本 C 引入新 EN 规则后依然 0 误报。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from powerdomain_guard.analyzer import PowerDomainAnalyzer
from powerdomain_guard.esch_parser import load_eprj3
from powerdomain_guard.power_graph import build_power_graph

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"


class TestEnAndBoost(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = json.loads((FIX / "index.json").read_text(encoding="utf-8"))
        cls.roles = json.loads((FIX / "roles_map.json").read_text(encoding="utf-8"))
        cls.boards = {fid: load_eprj3(ROOT / rel) for fid, rel in cls.index.items()}
        cls.results = {fid: PowerDomainAnalyzer.for_board(b).analyze() for fid, b in cls.boards.items()}

    def test_en_divider_threshold_rule_on_fixture_d(self):
        res = self.results["D"]
        target_des = self.roles["D"]["r_en_aux_top"]
        hits = [f for f in res.findings if f.rule == "EN_DIVIDER_THRESHOLD_LOW" and f.key_component == target_des]
        self.assertEqual(len(hits), 1, f"期望 1 条针对 {target_des} 的 EN 分压告警，实际 {len(hits)}")
        ev = hits[0].evidence
        self.assertAlmostEqual(ev["v_en_calculated"], 5.0 * 10000 / (100000 + 10000), places=2)
        self.assertEqual(hits[0].target_net, "+3V3_AUX")

    def test_en_cross_domain_cascade_and_counterfactual(self):
        res = self.results["D"]
        en_bat_des = self.roles["D"]["r_en_bat"]
        self.assertTrue(any(
            f.rule == "EN_CROSS_DOMAIN_USB_DEPENDENCY" and f.key_component == en_bat_des
            for f in res.findings
        ))
        # 电池在位但拔 USB：EN 由 USB VBUS 上拉，上拉源消失导致 LDO 关断，+3V3_BAT 不建立
        self.assertNotIn("+3V3_BAT", res.rail_energized["BAT_ONLY_NO_USB"])
        # 双电源在位（USB 插入）：EN 经上拉电阻得 5V，LDO 开启，+3V3_BAT 正常建立 3.3V
        self.assertAlmostEqual(res.rail_energized["BOTH_POWERED"].get("+3V3_BAT", 0.0), 3.3, places=3)

        sig_pu = self.roles["D"]["r_pu_bat_sig"]
        bf_bat_only = [
            f for f in res.findings
            if f.scenario_id == "BAT_ONLY_NO_USB" and f.rule == "UNPOWERED_RAIL_BACKFEED"
            and f.target_net == "+3V3_BAT" and f.key_component == sig_pu
        ]
        bf_usb_in = [
            f for f in res.findings
            if f.scenario_id == "BOTH_POWERED" and f.rule == "UNPOWERED_RAIL_BACKFEED"
            and f.target_net == "+3V3_BAT"
        ]
        self.assertGreaterEqual(len(bf_bat_only), 1, "电池单供电下应检出 +3V3_BAT 倒灌")
        self.assertEqual(len(bf_usb_in), 0, "USB 在位使能正常时 +3V3_BAT 不应出现倒灌（反事实对照失败）")

    def test_boost_output_from_fb_divider_and_switch_inductor_path(self):
        b_e = self.boards["E"]
        m_e = build_power_graph(b_e)
        self.assertIn("+5V", m_e.boost_by_vout)
        binfo = m_e.boost_by_vout["+5V"]
        self.assertEqual(binfo["vout_source"], "fb_divider")
        self.assertAlmostEqual(binfo["vout_nom"], 5.0, places=2)
        res_e = self.results["E"]
        # 拔 USB 只用电池时，电池经开关/电感使能 Boost，+5V 正常建立为 5V，不误报未上电倒灌
        self.assertAlmostEqual(res_e.rail_energized["BAT_ONLY_NO_USB"].get("+5V", 0.0), 5.0, places=3)
        self.assertEqual(len(res_e.findings), 0, f"真实 555 练习板误报: {[f.to_dict() for f in res_e.findings]}")

    def test_negative_c_still_zero_false_positives(self):
        self.assertEqual(len(self.results["C"].findings), 0)
        self.assertEqual(len(self.results["C"].scenarios), 5)


if __name__ == "__main__":
    unittest.main()
