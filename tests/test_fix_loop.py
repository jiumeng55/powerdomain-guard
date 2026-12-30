"""测试案例 4：闭环修复（离线补丁复验、正常供电保护、人工建议边界与快照回滚）。

运行命令：
    python -m unittest tests.test_fix_loop -v

预期结果：
- A 夹具所有可自动修复目标消除率 100%，正常供电连通性 100% 保留，且原 BoardData 不被就地篡改；
- B 夹具自动上拉改轨消除率 100%，CH340 推挽倒灌保留为明确的人工电平转换建议（不虚报自动修复）；
- 负样本 C 不产生修复项；快照备份在文件被破坏后精确恢复（SHA256 一致）。
"""

import json
import tempfile
import unittest
from pathlib import Path

from powerdomain_guard.analyzer import PowerDomainAnalyzer
from powerdomain_guard.esch_parser import load_eprj3
from powerdomain_guard.fixer import (
    _dir_hashes, plan_fixes, restore_snapshot, snapshot_project, verify_offline_fix,
)

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"


class TestFixLoop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = json.loads((FIX / "index.json").read_text(encoding="utf-8"))
        cls.roles = json.loads((FIX / "roles_map.json").read_text(encoding="utf-8"))
        cls.boards = {fid: load_eprj3(ROOT / rel) for fid, rel in cls.index.items()}

    def test_fixture_a_auto_fix_and_immutability(self):
        board = self.boards["A"]
        before_hash = {k: v.net for k, c in board.components.items() for pn, v in [(pn, p) for pn, p in c.pins.items()]}
        analysis = PowerDomainAnalyzer.for_board(board).analyze()
        items = plan_fixes(analysis, board)
        self.assertGreaterEqual(len(items), 3)
        kinds = {it.kind for it in items}
        self.assertIn("retarget_pullup", kinds)
        self.assertIn("remove_bridge", kinds)

        out = verify_offline_fix(board, items)
        self.assertAlmostEqual(out["auto_key_elimination_rate"], 1.0)
        self.assertTrue(out["supply_connectivity"]["passed"])
        # 原对象未被就地修改
        after_hash = {k: v.net for k, c in board.components.items() for pn, v in [(pn, p) for pn, p in c.pins.items()]}
        self.assertEqual(before_hash, after_hash)

    def test_fixture_b_auto_and_manual_boundary(self):
        board = self.boards["B"]
        analysis = PowerDomainAnalyzer.for_board(board).analyze()
        items = plan_fixes(analysis, board)
        auto_targets = {it.target_designator for it in items if it.auto_supported}
        self.assertIn(self.roles["B"]["r_pu_rst"], auto_targets)
        self.assertNotIn(self.roles["B"]["u_ch340"], auto_targets)

        out = verify_offline_fix(board, items)
        self.assertAlmostEqual(out["auto_key_elimination_rate"], 1.0)
        self.assertTrue(out["supply_connectivity"]["passed"])
        manual = [x for x in out["remaining_manual_advice"] if x["key_component"] == self.roles["B"]["u_ch340"]]
        self.assertTrue(manual, "CH340 推挽跨域倒灌应保留为人工电平转换建议")

    def test_negative_fixture_has_no_fix_plan(self):
        analysis = PowerDomainAnalyzer.for_board(self.boards["C"]).analyze()
        items = plan_fixes(analysis, self.boards["C"])
        self.assertEqual(items, [])

    def test_snapshot_restore_integrity(self):
        tmp = Path(tempfile.mkdtemp(prefix="pdg_snap_test_"))
        try:
            proj = tmp / "proj"
            (proj / "sch").mkdir(parents=True)
            (proj / "test.eprj3").write_text('{"name":"test"}', encoding="utf-8")
            (proj / "sch" / "P1.esch2").write_text("original content", encoding="utf-8")
            snap = snapshot_project(str(proj / "test.eprj3"), backup_root=str(tmp / "backups"))

            # 模拟在线修复改变了文件
            (proj / "sch" / "P1.esch2").write_text("modified content", encoding="utf-8")
            (proj / "extra.tmp").write_text("extra", encoding="utf-8")

            res = restore_snapshot(snap, proj)
            self.assertTrue(res["rollback_exact_hash_match"])
            self.assertEqual((proj / "sch" / "P1.esch2").read_text(encoding="utf-8"), "original content")
            self.assertFalse((proj / "extra.tmp").exists())
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
