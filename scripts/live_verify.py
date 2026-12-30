"""在嘉立创EDA专业版桌面客户端上执行真实 CLI 在线闭环修复验证。

运行命令（需安装桌面版 lceda-pro 且系统 PATH 可找到，或用 LCEDA_PRO_EXE 指定）：
    python scripts/live_verify.py

做了什么：
1. 把仓库内 A、B 两个 .eprj3 夹具分别复制到系统临时目录（避免改动仓库夹具，复制后的目录名与清单名保持一致）；
2. 通过官方 lceda-pro CLI 打开工程，读取官方实时网表（getNetlistFile）和 sch_Drc 基准结果；
3. 运行确定性求解器生成修复计划，在临时副本上调用 SCH_Source* API 执行引线改网（retarget_pullup）
   与删除桥接电阻（remove_bridge），等待 waitForPersistReady 和 waitForAllDocsConsistent；
4. 重新从桌面客户端导出修改后的官方 JSON 网表和 sch_Drc 结果，验证：
   - 可自动修复目标消除率 = 100%；
   - error/fatalError 级 DRC 数量不增加；
   - 各负载 IC 正常供电来源连通性 100% 保持；
   - 修改后 .esch2 离线解析与官方新网表再次逐引脚一致；
5. 关闭由本脚本打开的会话窗口，从快照恢复临时副本并逐文件校验 SHA256（验证回滚能力），最后清理临时副本。
结果写入 eval_results/live_cli_fix_verification.json。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from powerdomain_guard.cli_bridge import LcedaCliBridge  # noqa: E402
from powerdomain_guard.fixer import run_live_cli_fix_verification  # noqa: E402


def _repo_hashes() -> dict:
    out = {}
    for f in sorted((ROOT / "fixtures").rglob("*.esch2")):
        out[str(f.relative_to(ROOT)).replace("\\", "/")] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def main():
    index = json.loads((ROOT / "fixtures/index.json").read_text(encoding="utf-8"))
    before_repo_h = _repo_hashes()
    bridge = LcedaCliBridge()
    runs = {}
    tmp_base = Path(tempfile.mkdtemp(prefix="pdg_live_verify_"))
    try:
        for fid in ("A", "B"):
            src_folder = (ROOT / index[fid]).resolve()
            dst_folder = tmp_base / src_folder.name
            shutil.copytree(src_folder, dst_folder)
            manifest = dst_folder / (dst_folder.name + ".eprj3")
            print(f"[{fid}] 开始真实桌面客户端在线修复验证: {manifest}")
            rep = run_live_cli_fix_verification(str(manifest), bridge=bridge, visible_window=True, restore_after_verify=True)
            runs[fid] = rep
            v = rep["verification"]
            print(f"[{fid}] success={rep['success']} 目标消除率={v['auto_target_elimination_rate']*100:.1f}% "
                  f"DRC错误(前/后)={v['drc_error_fatal_before']}/{v['drc_error_fatal_after']} "
                  f"正常供电连通保持={v['supply_connectivity']['passed']} "
                  f"离线/在线网表差异脚={v['offline_live_netlist_match_pins_diff']} "
                  f"快照恢复哈希一致={rep.get('rollback', {}).get('rollback_exact_hash_match')}")
    finally:
        bridge.close_owned()
        shutil.rmtree(tmp_base, ignore_errors=True)

    after_repo_h = _repo_hashes()
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "executable": bridge.exe,
        "method": "lceda-pro open + invoke(SCH_SourcePrimitiveWire/Component/Attribute) + waitForPersistReady + getNetlistFile + sch_Drc.check + 快照恢复",
        "repo_fixtures_untouched": before_repo_h == after_repo_h,
        "runs": runs,
    }
    out_path = ROOT / "eval_results/live_cli_fix_verification.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    all_ok = payload["repo_fixtures_untouched"] and all(r.get("success") and r.get("rollback", {}).get("rollback_exact_hash_match") for r in runs.values())
    print("REPO 夹具未被改动:", payload["repo_fixtures_untouched"], "总体通过:", all_ok)
    if not all_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
