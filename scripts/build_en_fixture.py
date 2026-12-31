"""构建夹具 D（EN 分压阈值与跨电源域 EN 级联依赖真实工程）并把真实练习板收编为夹具 E。

运行方式（需要本机已安装嘉立创EDA专业版 lceda-pro 桌面客户端，支持 CLI）：
    python scripts/build_en_fixture.py

夹具 D 注入两个明确的使能设计缺陷（均非虚构，写入后由官方 getNetlistFile 与 sch DRC 核验）：
1. u_ldo_aux 的 EN 由上拉 r_en_aux_top=100kΩ（接 VBUS_5V）与下拉 r_en_aux_bot=10kΩ 分压：
   5V 输入下 EN 电压仅约 0.45V，低于 1.2V 典型使能门限，导致 +3V3_AUX 无法建立，
   进而经 I2C 上拉电阻与挂载在 +3V3_AUX 上的 EEPROM 片内 ESD 二极管产生真实跨域倒灌。
2. u_ldo_bat 输入 VIN 接电池 BAT+，但 EN 经 r_en_bat=10kΩ 上拉到 USB 电源 VBUS_5V：
   拔 USB（BAT_ONLY_NO_USB）时 EN 掉电，即使电池有电 LDO 也被关闭，+3V3_BAT 无法建立，
   并受到 BAT+ 经信号上拉电阻向 +3V3_BAT 的倒灌；插入 USB 时该倒灌路径消失（动态反事实对照）。
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from build_fixtures import BUILD_JS, UUIDS, usbc_pins, verify_netlist_matches_spec, compare_offline_cli  # noqa: E402
from powerdomain_guard.analyzer import PowerDomainAnalyzer  # noqa: E402
from powerdomain_guard.cli_bridge import LcedaCliBridge  # noqa: E402
from powerdomain_guard.esch_parser import load_eprj3  # noqa: E402

FIX_DIR = ROOT / "fixtures"


def build_d_specs() -> list:
    return [
        {"role": "usbc", "uuid": UUIDS["usbc"], "pins": usbc_pins()},
        {"role": "r_cc1", "uuid": UUIDS["r5k1"], "pins": {"1": "CC1", "2": "GND"}},
        {"role": "r_cc2", "uuid": UUIDS["r5k1"], "pins": {"1": "CC2", "2": "GND"}},
        # 主电源轨 +3V3_MAIN（EN 直连 VIN，正常）
        {"role": "u_ldo_main", "uuid": UUIDS["ldo"], "pins": {"1": "VBUS_5V", "2": "GND", "3": "VBUS_5V", "4": None, "5": "+3V3_MAIN"}},
        {"role": "c_ldo_main_out", "uuid": UUIDS["c10u"], "pins": {"1": "+3V3_MAIN", "2": "GND"}},
        {"role": "u_mcu_main", "uuid": UUIDS["mcu"], "pins": {"8": "+3V3_MAIN", "4": "GND", "5": "SDA", "6": "SCL", "1": None, "2": None, "3": None, "7": None}},
        {"role": "r_pu_sda", "uuid": UUIDS["r1k"], "pins": {"1": "SDA", "2": "+3V3_MAIN"}},
        {"role": "r_pu_scl", "uuid": UUIDS["r1k"], "pins": {"1": "SCL", "2": "+3V3_MAIN"}},
        # 辅电源轨 +3V3_AUX：注入缺陷 1 —— EN 分压电阻过大（100k/10k）
        {"role": "u_ldo_aux", "uuid": UUIDS["ldo"], "pins": {"1": "VBUS_5V", "2": "GND", "3": "EN_AUX_DIV", "4": None, "5": "+3V3_AUX"}},
        {"role": "r_en_aux_top", "uuid": UUIDS["r100k"], "pins": {"1": "VBUS_5V", "2": "EN_AUX_DIV"}},
        {"role": "r_en_aux_bot", "uuid": UUIDS["r10k"], "pins": {"1": "EN_AUX_DIV", "2": "GND"}},
        {"role": "c_ldo_aux_out", "uuid": UUIDS["c10u"], "pins": {"1": "+3V3_AUX", "2": "GND"}},
        {"role": "u_eeprom_aux", "uuid": UUIDS["eeprom"], "pins": {
            "8": "+3V3_AUX", "4": "GND", "5": "SDA", "6": "SCL", "1": "GND", "2": "GND", "3": "GND", "7": "GND",
        }},
        # 电池电源轨 +3V3_BAT：注入缺陷 2 —— 电池 LDO 的 EN 上拉到 USB VBUS_5V
        {"role": "j_bat", "uuid": UUIDS["j_bat"], "pins": {"1": "BAT+", "2": "GND"}},
        {"role": "u_ldo_bat", "uuid": UUIDS["ldo"], "pins": {"1": "BAT+", "2": "GND", "3": "EN_BAT_PU", "4": None, "5": "+3V3_BAT"}},
        {"role": "r_en_bat", "uuid": UUIDS["r10k"], "pins": {"1": "VBUS_5V", "2": "EN_BAT_PU"}},
        {"role": "c_ldo_bat_out", "uuid": UUIDS["c10u"], "pins": {"1": "+3V3_BAT", "2": "GND"}},
        {"role": "u_mcu_bat", "uuid": UUIDS["mcu"], "pins": {"8": "+3V3_BAT", "4": "GND", "3": "BAT_SENSE", "1": None, "2": None, "5": None, "6": None, "7": None}},
        {"role": "r_pu_bat_sig", "uuid": UUIDS["r1k"], "pins": {"1": "BAT_SENSE", "2": "BAT+"}},
    ]


def main() -> None:
    bridge = LcedaCliBridge()
    print("lceda-pro:", bridge.exe, "mode:", bridge.mode_query(), "doctor:", bridge.doctor().get("connected"))
    d_specs = build_d_specs()
    fd = {"id": "D", "dir": "D_en_divider_cascade", "title": "EN 分压阈值与跨电源域使能级联依赖板（含两类注入 EN 缺陷）", "specs": d_specs}

    outer_dir = FIX_DIR / fd["dir"]
    if outer_dir.exists():
        shutil.rmtree(outer_dir)

    ts = int(time.time() * 1000)
    friendly = f"pdg_fix_D_{ts}"
    pname = f"pdg-fix-d-{ts}"
    scratch = bridge.run_checked(["open", "--headless", "true", "--mode", "half_offline"], timeout=180)
    scratch_sid = scratch["sessionId"]
    try:
        bridge.invoke(scratch_sid, f"const u = await eda.dmt_Project.createProject('{friendly}', '{pname}', undefined, undefined, 'PowerDomain Guard EN fixture', undefined, 'eprj3'); await eda.dmt_Project.waitForReady(u, 60000); return u;", timeout_ms=120000)
        time.sleep(1)
    finally:
        bridge.run(["session", "close", "--session", scratch_sid, "--destroy"], timeout=30)

    projects_root = Path.home() / "Documents" / "LCEDA-Pro" / "projects"
    src_dir = projects_root / friendly
    src_manifests = [f for f in src_dir.glob("*.eprj3") if f.is_file()]
    stem = src_manifests[0].stem
    fdir = outer_dir / stem
    fdir.mkdir(parents=True)
    dst_manifest = fdir / (stem + ".eprj3")
    shutil.copy2(src_manifests[0], dst_manifest)

    sid = bridge.open_project(str(dst_manifest), headless=True)
    try:
        val = bridge.invoke(sid, BUILD_JS.replace("__SPECS__", json.dumps(fd["specs"], ensure_ascii=False)), timeout_ms=240000)
        if val.get("errors"):
            raise RuntimeError(f"夹具 D 放置/布线报错: {val['errors'][:5]}")
        netlist = val["netlist"]
        roles_map = {p["role"]: p["designator"] for p in val["placed"]}
        expected, actual, diffs = verify_netlist_matches_spec(fd["specs"], roles_map, netlist)
        print(f"[D] 组件={len(roles_map)} 预期连接脚={len(expected)} CLI网表差异={len(diffs)} DRC={val['drcSummary']}")
        if diffs:
            raise RuntimeError(f"夹具 D 官方网表与预期不符: {diffs[:10]}")
        (fdir / "baseline_cli_netlist.json").write_text(json.dumps(netlist, ensure_ascii=False, indent=2), encoding="utf-8")
        (fdir / "fixture_info.json").write_text(json.dumps({
            "id": "D", "title": fd["title"], "generated_by": "嘉立创EDA专业版 lceda-pro CLI",
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "project_id": val["projectId"], "drc_summary": val["drcSummary"], "schematic_pins_verified": len(expected),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        bridge.run(["session", "close", "--session", sid, "--destroy"], timeout=30)
        bridge._owned_sessions = [s for s in bridge._owned_sessions if s != sid]
    finally:
        bridge.close_owned()
        if src_dir.is_dir() and friendly.startswith("pdg_fix_D_"):
            shutil.rmtree(src_dir, ignore_errors=True)

    board_d = load_eprj3(fdir)
    cmp_d = compare_offline_cli(board_d, netlist)
    print(f"[D] 离线解析 vs 官方网表: {cmp_d['offline_pins']}/{cmp_d['cli_pins']} 引脚, 差异={cmp_d['diff_count']}")
    assert cmp_d["diff_count"] == 0

    # 收编官方 CLI 制作的 555 真实练习板为夹具 E（重命名目录与清单 stem 以便跨平台一致）
    src_555 = Path.home() / "Documents" / "LCEDA-Pro" / "projects" / "555呼吸灯Type-C练习板"
    if not src_555.is_dir():
        src_555 = ROOT.parent / "practice-555" / "board"
    e_outer = FIX_DIR / "E_boost_555_practice"
    if e_outer.exists():
        shutil.rmtree(e_outer)
    e_dir = e_outer / "boost_555_board"
    e_dir.mkdir(parents=True)
    for man in src_555.glob("*.eprj3"):
        shutil.copy2(man, e_dir / "boost_555_board.eprj3")
    shutil.copytree(src_555 / "sch", e_dir / "sch")
    sch_verified = json.loads((ROOT.parent / "work" / "sch_verified_clean.json").read_text(encoding="utf-8"))
    (e_dir / "baseline_cli_netlist.json").write_text(json.dumps(sch_verified["netlist"], ensure_ascii=False, indent=2), encoding="utf-8")
    (e_dir / "fixture_info.json").write_text(json.dumps({
        "id": "E",
        "title": "非定制真实练习板：Type-C 充电 + MT3608 升压 + NE555 呼吸灯（36 器件，含真实电源开关与功率电感）",
        "generated_by": "嘉立创EDA专业版 lceda-pro CLI（报名前官方必做练习板，非针对本测试定制的合成夹具）",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "note": "用于验证非过拟合：拓扑、网络命名（+5V/VBAT_SW/BAT+）与电源路径均不同于 A/B/C/D 夹具。",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    e_dir_rel = f"fixtures/E_boost_555_practice/{e_dir.name}"
    board_e = load_eprj3(e_dir)
    cmp_e = compare_offline_cli(board_e, sch_verified["netlist"])
    print(f"[E] 离线解析 vs 官方网表: {cmp_e['offline_pins']}/{cmp_e['cli_pins']} 引脚, 差异={cmp_e['diff_count']}")
    assert cmp_e["diff_count"] == 0

    # 更新 index.json、roles_map.json 与 ground_truth.json
    index = json.loads((FIX_DIR / "index.json").read_text(encoding="utf-8"))
    index["D"] = f"fixtures/D_en_divider_cascade/{stem}"
    index["E"] = e_dir_rel
    (FIX_DIR / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    roles_all = json.loads((FIX_DIR / "roles_map.json").read_text(encoding="utf-8"))
    roles_all["D"] = roles_map
    (FIX_DIR / "roles_map.json").write_text(json.dumps(roles_all, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    res_d = PowerDomainAnalyzer.for_board(board_d).analyze()
    print("[D] summary:", res_d.summary)
    for f in res_d.findings:
        print(f"  [{f.severity}] {f.scenario_id} {f.rule} {f.source_net}->{f.target_net} key={f.key_component}")

    gt = json.loads((FIX_DIR / "ground_truth.json").read_text(encoding="utf-8"))
    # 移除旧的 D 条目（支持重跑幂等）
    gt["positive"] = [p for p in gt["positive"] if p.get("fixture") != "D"]

    def des(role_key: str) -> str:
        return roles_map[role_key]

    # EN 静态规则期望（存入 en_rule_expectations，不混入跨域倒灌 auto_fix 统计口径）
    gt["en_rule_expectations"] = [
        {"fixture": "D", "rule": "EN_DIVIDER_THRESHOLD_LOW", "key_component": des("r_en_aux_top"), "target_net": "+3V3_AUX"},
        {"fixture": "D", "rule": "EN_CROSS_DOMAIN_USB_DEPENDENCY", "key_component": des("r_en_bat"), "target_net": "+3V3_BAT"},
    ]
    # 由 EN 缺陷引发的动态跨域倒灌真值（正样本召回集）
    gt["positive"].append({
        "fixture": "D", "scenario": "BOTH_POWERED", "rule": "UNPOWERED_RAIL_BACKFEED",
        "target_net": "+3V3_AUX", "key_component": des("r_pu_sda"),
    })
    gt["positive"].append({
        "fixture": "D", "scenario": "BAT_ONLY_NO_USB", "rule": "UNPOWERED_RAIL_BACKFEED",
        "target_net": "+3V3_BAT", "key_component": des("r_pu_bat_sig"),
    })
    # 动态反事实对照：USB 在位（EN 正常上拉使能 LDO_bat）时 +3V3_BAT 上不得出现倒灌
    gt.setdefault("counterfactual_no_backfeed", [])
    gt["counterfactual_no_backfeed"] = [
        {"fixture": "D", "scenario": "BOTH_POWERED", "target_net": "+3V3_BAT"},
        {"fixture": "E", "scenario": "BAT_ONLY_NO_USB", "target_net": "+5V"},
    ]
    (FIX_DIR / "ground_truth.json").write_text(json.dumps(gt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("夹具 D/E 构建与真值登记完成。")


if __name__ == "__main__":
    main()
