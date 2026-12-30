"""测试案例 2：阻值解析、器件电气角色分类与电源域支路建模。

运行命令：
    python -m unittest tests.test_power_graph -v

预期结果：所有断言通过；TP4056 被识别为充电器且反向阻断，ME6211 被识别为 3.3V LDO，
R5/R6 被识别为接向 VBUS_5V 的上拉电阻，R7 被识别为跨电源域 0Ω 桥接电阻。
"""

import json
import unittest
from pathlib import Path

from powerdomain_guard.device_kb import DeviceKB, is_ground_net, parse_resistance_ohm
from powerdomain_guard.esch_parser import load_eprj3
from powerdomain_guard.power_graph import build_power_graph

ROOT = Path(__file__).resolve().parents[1]


class TestPowerGraph(unittest.TestCase):
    def test_resistance_parser(self):
        self.assertEqual(parse_resistance_ohm("5.1kΩ"), 5100.0)
        self.assertEqual(parse_resistance_ohm("0Ω"), 0.0)
        self.assertEqual(parse_resistance_ohm("2kΩ"), 2000.0)
        self.assertEqual(parse_resistance_ohm("1kΩ"), 1000.0)
        self.assertEqual(parse_resistance_ohm("4R7", "阻值:4.7Ω"), 4.7)

    def test_ground_detection(self):
        self.assertTrue(is_ground_net("GND"))
        self.assertTrue(is_ground_net("B_MINUS"))
        self.assertFalse(is_ground_net("BAT+"))
        self.assertFalse(is_ground_net("+3V3"))

    def test_fixture_a_roles_and_branches(self):
        idx = json.loads((ROOT / "fixtures/index.json").read_text(encoding="utf-8"))
        board = load_eprj3(ROOT / idx["A"])
        kb = DeviceKB()
        roles = {}
        for des, c in board.components.items():
            roles.setdefault(kb.profile(c).role, []).append((des, c))

        self.assertIn("charger", roles)
        self.assertIn("regulator", roles)
        self.assertIn("usb_connector", roles)
        self.assertIn("battery_connector", roles)

        chg = next(c for d, c in roles["charger"])
        p_chg = kb.profile(chg)
        self.assertTrue(p_chg.bat_pin and p_chg.vcc_pin)
        # TP4056 充电支路必须是单向的（反向阻断）
        m = build_power_graph(board, kb)
        chg_br = [b for b in m.branches if b.kind == "charger" and b.component == chg.designator]
        self.assertEqual(len(chg_br), 1)
        self.assertFalse(chg_br[0].bidirectional)

        ldo = next(c for d, c in roles["regulator"])
        self.assertAlmostEqual(kb.profile(ldo).vout_nom, 3.3)

        # 找到 VBUS_5V 上的两颗上拉与跨 BAT+/VBUS 的 0Ω 桥
        pullups = [b for b in m.branches if b.kind == "resistor" and b.props.get("is_pullup") and b.props.get("rail_side_net") == "VBUS_5V" and b.props.get("signal_net") in ("SDA", "SCL")]
        self.assertEqual(len(pullups), 2)
        bridges = [b for b in m.branches if b.props.get("is_power_bridge") and {b.src_net, b.dst_net} == {"VBUS_5V", "BAT+"}]
        self.assertEqual(len(bridges), 1)
        self.assertEqual(bridges[0].resistance_ohm, 0.0)


if __name__ == "__main__":
    unittest.main()
