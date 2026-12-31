"""测试案例 1：.eprj3 离线解析器与官方 lceda-pro CLI 导出基准网表的逐引脚一致性。

运行命令：
    python -m unittest tests.test_eprj3_parser -v

预期结果：3 个夹具（A/B/C）所有官方网表中有网络的引脚，离线解析出的网络名与官方网表 100% 一致。
"""

import json
import unittest
from pathlib import Path

from powerdomain_guard.esch_parser import load_eprj3

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"


class TestEsch2OfflineParser(unittest.TestCase):
    def setUp(self):
        self.index = json.loads((FIX / "index.json").read_text(encoding="utf-8"))

    def _pin_net_map_from_board(self, board):
        out = {}
        for des, comp in board.components.items():
            for pn, p in comp.pins.items():
                if p.net:
                    out[(des, str(pn))] = p.net
        return out

    def _pin_net_map_from_cli(self, netlist):
        out = {}
        for _k, c in netlist["components"].items():
            des = c["props"]["Designator"]
            for pn, pi in (c.get("pinInfoMap") or {}).items():
                if pi.get("net"):
                    out[(des, str(pn))] = pi["net"]
        return out

    def test_fixture_a_parser_matches_cli(self):
        self._check("A", expected_min_pins=50, expected_components=17)

    def test_fixture_b_parser_matches_cli(self):
        self._check("B", expected_min_pins=30, expected_components=10)

    def test_fixture_c_parser_matches_cli(self):
        self._check("C", expected_min_pins=50, expected_components=16)

    def test_fixture_d_parser_matches_cli(self):
        self._check("D", expected_min_pins=60, expected_components=19)

    def test_fixture_e_parser_matches_cli(self):
        self._check("E", expected_min_pins=95, expected_components=36)

    def _check(self, fid: str, expected_min_pins: int, expected_components: int):
        rel = self.index[fid]
        fdir = ROOT / rel
        manifest = fdir / (fdir.name + ".eprj3")
        self.assertTrue(manifest.is_file(), f"缺少 .eprj3 清单: {manifest}")
        board = load_eprj3(manifest)
        self.assertEqual(len(board.components), expected_components)
        cli_net = json.loads((fdir / "baseline_cli_netlist.json").read_text(encoding="utf-8"))
        off = self._pin_net_map_from_board(board)
        cli = self._pin_net_map_from_cli(cli_net)
        self.assertGreaterEqual(len(cli), expected_min_pins)
        self.assertEqual(off, cli, f"夹具 {fid} 离线解析与官方网表存在差异: {[(k, off.get(k), cli.get(k)) for k in set(off)|set(cli) if off.get(k)!=cli.get(k)][:5]}")


if __name__ == "__main__":
    unittest.main()
