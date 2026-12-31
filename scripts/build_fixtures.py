"""用官方嘉立创EDA专业版桌面客户端与 lceda-pro CLI 真实构建 3 个测试夹具工程。

运行方式（需 Windows/macOS/Linux 已安装嘉立创EDA专业版 v4.1.118+ 桌面客户端）：
    python scripts/build_fixtures.py

生成内容（全部位于 fixtures/ 下）：
- A_typec_liion_fault/、B_uart_5v_3v3_fault/、C_protected_ok/：真实 .eprj3 工程目录
- 各目录下 baseline_cli_netlist.json：官方 getNetlistFile 导出的基准 JSON 网表
- roles_map.json：各角色对应的 EDA 实际分配位号
- ground_truth.json：正样本注入缺陷清单与负样本零误报期望（供验收脚本核验）
- parser_verification.json：离线解析器与官方 CLI 网表逐引脚一致性核验结果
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

from powerdomain_guard.cli_bridge import LcedaCliBridge  # noqa: E402
from powerdomain_guard.esch_parser import load_eprj3  # noqa: E402

UUIDS = json.loads((Path(__file__).parent / "fixture_device_uuids.json").read_text(encoding="utf-8"))
FIX_DIR = ROOT / "fixtures"


def usbc_pins():
    return {
        "A1B12": "GND", "B1A12": "GND", "1": "GND", "2": "GND", "3": "GND", "4": "GND",
        "A4B9": "VBUS_5V", "B4A9": "VBUS_5V", "A5": "CC1", "B5": "CC2",
        "B8": None, "A8": None, "B7": None, "A7": None, "B6": None, "A6": None,
    }


def base_power_tree_specs(pull_rail: str, include_bridge: bool):
    specs = [
        {"role": "usbc", "uuid": UUIDS["usbc"], "pins": usbc_pins()},
        {"role": "r_cc1", "uuid": UUIDS["r5k1"], "pins": {"1": "CC1", "2": "GND"}},
        {"role": "r_cc2", "uuid": UUIDS["r5k1"], "pins": {"1": "CC2", "2": "GND"}},
        {"role": "u_chg", "uuid": UUIDS["tp4056"], "pins": {
            "4": "VBUS_5V", "8": "VBUS_5V", "5": "BAT+", "3": "GND", "9": "GND", "1": "GND", "2": "PROG", "7": None, "6": None,
        }},
        {"role": "r_prog", "uuid": UUIDS["r2k"], "pins": {"1": "PROG", "2": "GND"}},
        {"role": "c_vbus", "uuid": UUIDS["c10u"], "pins": {"1": "VBUS_5V", "2": "GND"}},
        {"role": "j_bat", "uuid": UUIDS["j_bat"], "pins": {"1": "BAT+", "2": "B_MINUS"}},
        {"role": "u_prot", "uuid": UUIDS["xb7608"], "pins": {"1": "VDD_PROT", "2": "B_MINUS", "3": "B_MINUS", "4": "GND", "5": "GND"}},
        {"role": "r_prot", "uuid": UUIDS["r1k"], "pins": {"1": "BAT+", "2": "VDD_PROT"}},
        {"role": "c_prot", "uuid": UUIDS["c100n"], "pins": {"1": "VDD_PROT", "2": "B_MINUS"}},
        {"role": "u_ldo", "uuid": UUIDS["ldo"], "pins": {"1": "VBUS_5V", "2": "GND", "3": "VBUS_5V", "4": None, "5": "+3V3"}},
        {"role": "c_ldo_out", "uuid": UUIDS["c10u"], "pins": {"1": "+3V3", "2": "GND"}},
        {"role": "u_mcu", "uuid": UUIDS["mcu"], "pins": {"8": "+3V3", "4": "GND", "5": "SDA", "6": "SCL", "1": None, "2": None, "3": None, "7": None}},
        {"role": "u_eeprom", "uuid": UUIDS["eeprom"], "pins": {
            "8": "+3V3", "4": "GND", "5": "SDA", "6": "SCL", "1": "GND", "2": "GND", "3": "GND", "7": "GND",
        }},
        {"role": "r_pu_sda", "uuid": UUIDS["r1k"], "pins": {"1": "SDA", "2": pull_rail}},
        {"role": "r_pu_scl", "uuid": UUIDS["r1k"], "pins": {"1": "SCL", "2": pull_rail}},
    ]
    if include_bridge:
        specs.append({"role": "r_usb_bridge", "uuid": UUIDS["r0"], "pins": {"1": "VBUS_5V", "2": "BAT+"}})
    return specs


FIXTURE_DEFS = [
    {
        "id": "A",
        "dir": "A_typec_liion_fault",
        "title": "Type-C 锂电充电多电源板（注入跨域上拉与 0Ω USB-电池桥接缺陷）",
        "specs": base_power_tree_specs(pull_rail="VBUS_5V", include_bridge=True),
    },
    {
        "id": "B",
        "dir": "B_uart_5v_3v3_fault",
        "title": "CH340C 5V USB 串口与 3.3V MCU 通信板（注入 5V 推挽倒灌与 RESET 5V 上拉）",
        "specs": [
            {"role": "usbc", "uuid": UUIDS["usbc"], "pins": {
                **usbc_pins(),
                "A6": "USB_DP", "B6": "USB_DP", "A7": "USB_DM", "B7": "USB_DM",
            }},
            {"role": "r_cc1", "uuid": UUIDS["r5k1"], "pins": {"1": "CC1", "2": "GND"}},
            {"role": "r_cc2", "uuid": UUIDS["r5k1"], "pins": {"1": "CC2", "2": "GND"}},
            {"role": "u_ch340", "uuid": UUIDS["ch340"], "pins": {
                "1": "GND", "16": "VBUS_5V", "4": "V3_LDO", "2": "UART_RX", "3": None,
                "5": "USB_DP", "6": "USB_DM", "7": None, "8": None, "9": None, "10": None, "11": None, "12": None, "13": None, "14": None, "15": None,
            }},
            {"role": "c_v3", "uuid": UUIDS["c100n"], "pins": {"1": "V3_LDO", "2": "GND"}},
            {"role": "j_bat", "uuid": UUIDS["j_bat"], "pins": {"1": "VBAT", "2": "GND"}},
            {"role": "u_ldo", "uuid": UUIDS["ldo"], "pins": {"1": "VBAT", "2": "GND", "3": "VBAT", "4": None, "5": "+3V3"}},
            {"role": "c_ldo_out", "uuid": UUIDS["c10u"], "pins": {"1": "+3V3", "2": "GND"}},
            {"role": "u_mcu", "uuid": UUIDS["mcu"], "pins": {"8": "+3V3", "4": "GND", "2": "UART_RX", "1": "RST_N", "3": None, "5": None, "6": None, "7": None}},
            {"role": "r_pu_rst", "uuid": UUIDS["r1k"], "pins": {"1": "RST_N", "2": "VBUS_5V"}},
        ],
    },
    {
        "id": "C",
        "dir": "C_protected_ok",
        "title": "正确电源域设计的负样本板（I²C 上拉接 +3V3、无 USB-BAT 桥接、TP4056 反向阻断）",
        "specs": base_power_tree_specs(pull_rail="+3V3", include_bridge=False),
    },
]


BUILD_JS = r"""
const ROLE_SPECS = __SPECS__;
const cur = await eda.dmt_Project.getCurrentProjectInfo();
if (!cur) throw new Error('no current project');
const projectId = cur.uuid;
const identity = { projectId, schematicName: 'Schematic1', pageName: 'P1' };
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

// 确保 Schematic1 / P1 存在
let schs = await eda.dmt_Schematic.getAllSchematicsInfo();
if (!schs || schs.length === 0) {
  await eda.dmt_Board.createBoard();
  await eda.dmt_Project.waitForReady(projectId, 60000);
  schs = await eda.dmt_Schematic.getAllSchematicsInfo();
}
const mainSch = schs.find(s => s.name === 'Schematic1') || schs[0];
const identityReal = { projectId, schematicName: mainSch.name, pageName: mainSch.page[0].name };

const devCache = {};
async function getDev(uuid) {
  if (!devCache[uuid]) {
    const d = await eda.lib_Device.get(uuid);
    if (!d) throw new Error('device not found: ' + uuid);
    devCache[uuid] = d;
  }
  return devCache[uuid];
}

// 网格化布局：列距 420、行距 260，预留密集同侧引脚引线错开长度空间
const cols = 4;
const placed = [];
const errors = [];
for (let i = 0; i < ROLE_SPECS.length; i++) {
  const s = ROLE_SPECS[i];
  const col = i % cols;
  const row = Math.floor(i / cols);
  const x = 200 + col * 420;
  const y = 800 - row * 260;
  const d = await getDev(s.uuid);
  const addR = await eda.sch_SourcePrimitiveComponent.add({
    ...identityReal, libraryUuid: d.libraryUuid, name: d.name, x, y, rotation: 0, mirror: false
  });
  if (!addR.ok) { errors.push({ role: s.role, stage: 'add', err: addR.error }); continue; }
  const id = addR.value.primitiveId;
  const des = addR.value.designator;

  let pins = [];
  let sideMap = {};
  for (let attempt = 0; attempt < 12; attempt++) {
    const pg = await eda.sch_SourcePin.getGeometry({ ...identityReal, primitiveId: id });
    if (pg.ok && Array.isArray(pg.value) && pg.value.length > 0) {
      pins = pg.value;
      for (const p of pins) sideMap[p.pinNumber] = p.side;
      break;
    }
    await sleep(200);
  }
  if (!pins.length) {
    const cg = await eda.sch_SourcePrimitiveComponent.get({ ...identityReal, primitiveId: id });
    pins = (cg.value && cg.value.pins) || [];
  }
  for (const p of pins) {
    const net = Object.prototype.hasOwnProperty.call(s.pins, String(p.pinNumber)) ? s.pins[String(p.pinNumber)] : undefined;
    if (net === undefined) { errors.push({ role: s.role, pin: p.pinNumber, err: 'pin missing from net spec' }); continue; }
    if (net === null) {
      await eda.sch_SourcePin.setNoConnect({ ...identityReal, primitiveId: id, pinId: p.pinId, noConnect: true });
      continue;
    }
    let side = sideMap[String(p.pinNumber)];
    if (!side) {
      const dx = p.x - x, dy = p.y - y;
      side = Math.abs(dx) >= Math.abs(dy) ? (dx < 0 ? 'left' : 'right') : (dy < 0 ? 'bottom' : 'top');
    }
    const dir = { left: [-1, 0], right: [1, 0], top: [0, 1], bottom: [0, -1] }[side] || [1, 0];
    // 对同侧间距过近的引脚，采用水平错开长度以避免标签文字重叠
    const sameSidePeers = pins.filter(q => (sideMap[String(q.pinNumber)] || side) === side);
    const closePeers = sameSidePeers.filter(q => pins.some(r => r.pinNumber !== q.pinNumber && (sideMap[String(r.pinNumber)] || side) === side && Math.hypot(q.x - r.x, q.y - r.y) < 35));
    let L = 40;
    if (closePeers.some(q => String(q.pinNumber) === String(p.pinNumber))) {
      const sorted = [...closePeers].sort((a, b) => (side === 'top' || side === 'bottom') ? (a.x - b.x) : (b.y - a.y));
      const k = sorted.findIndex(q => String(q.pinNumber) === String(p.pinNumber));
      L = 50 + k * 30;
    }
    const ex = p.x + dir[0] * L, ey = p.y + dir[1] * L;
    const w = await eda.sch_SourcePrimitiveWire.add({ ...identityReal, line: [[p.x, p.y], [ex, ey]], net });
    if (!w.ok) errors.push({ role: s.role, pin: p.pinNumber, stage: 'wire', err: w.error });
    // 每个连接引脚都放置网络标签，保证官方网表 100% 可靠识别网络归属
    await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identityReal, net, x: ex, y: ey, rotation: dir[0] < 0 ? 180 : 0 });
  }
  placed.push({ role: s.role, designator: des, primitiveId: id });
}

const pers = await eda.sch_SourceDocument.waitForPersistReady({ projectId, timeoutMs: 90000 });
const page = mainSch.page[0];
const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.activateDocument(tabId);
await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 60000 });
await sleep(1500);
const f = await eda.sch_ManufactureData.getNetlistFile('baseline.net', 'JLCEDA');
const netlist = JSON.parse(await f.text());
const drc = await eda.sch_Drc.check(true, false, true);
const drcSummary = { total: drc.length, counts: {} };
for (const item of drc) drcSummary.counts[item.type] = (drcSummary.counts[item.type] || 0) + 1;
return { projectId, schematicName: mainSch.name, pageName: page.name, placed, errors, pers, netlist, drcSummary };
"""


def verify_netlist_matches_spec(specs, roles_map, netlist):
    actual = {}
    for _k, entry in (netlist.get("components") or {}).items():
        des = entry["props"]["Designator"]
        for pnum, pi in (entry.get("pinInfoMap") or {}).items():
            n = pi.get("net") or ""
            if n:
                actual[(des, str(pnum))] = n
    expected = {}
    des_by_role = {r: d for r, d in roles_map.items()}
    for s in specs:
        des = des_by_role[s["role"]]
        for pnum, net in s["pins"].items():
            if net is not None:
                expected[(des, str(pnum))] = net
    diffs = [(k, expected.get(k), actual.get(k)) for k in set(expected) | set(actual) if expected.get(k) != actual.get(k)]
    return expected, actual, diffs


def compare_offline_cli(board_offline, cli_netlist):
    cli_map = {}
    for _k, c in (cli_netlist.get("components") or {}).items():
        des = c["props"]["Designator"]
        for pn, pi in (c.get("pinInfoMap") or {}).items():
            if pi.get("net"):
                cli_map[(des, str(pn))] = pi["net"]
    off_map = {}
    for des, c in board_offline.components.items():
        for pn, p in c.pins.items():
            if p.net:
                off_map[(des, pn)] = p.net
    diffs = [{"pin": list(k), "offline": off_map.get(k), "cli": cli_map.get(k)} for k in set(off_map) | set(cli_map) if off_map.get(k) != cli_map.get(k)]
    return {"offline_pins": len(off_map), "cli_pins": len(cli_map), "diff_count": len(diffs), "diffs": diffs[:20]}


def main():
    FIX_DIR.mkdir(parents=True, exist_ok=True)
    bridge = LcedaCliBridge()
    print("lceda-pro:", bridge.exe, "mode:", bridge.mode_query(), "doctor:", bridge.doctor().get("connected"))

    roles_out = {}
    ground_truth = {
        "note": "正样本缺陷均为夹具生成时明确注入并核对位号的硬件设计缺陷；负样本工程 C 期望全部工况零倒灌告警。",
        "positive": [
            {"fixture": "A", "scenario": "RAIL_OFF:+3V3", "rule": "UNPOWERED_RAIL_BACKFEED", "role": "r_pu_sda", "key_component_role": "r_pu_sda", "target_net": "+3V3"},
            {"fixture": "A", "scenario": "RAIL_OFF:+3V3", "rule": "UNPOWERED_RAIL_BACKFEED", "role": "r_pu_scl", "key_component_role": "r_pu_scl", "target_net": "+3V3"},
            {"fixture": "A", "scenario": "BOTH_POWERED", "rule": "USB_TO_BATTERY_DIRECT", "role": "r_usb_bridge", "key_component_role": "r_usb_bridge", "target_net": "BAT+"},
            {"fixture": "A", "scenario": "BAT_ONLY_NO_USB", "rule": "BATTERY_TO_USB_BACKFEED", "role": "r_usb_bridge", "key_component_role": "r_usb_bridge", "target_net": "VBUS_5V"},
            {"fixture": "B", "scenario": "RAIL_OFF:+3V3", "rule": "UNPOWERED_RAIL_BACKFEED", "role": "u_ch340", "key_component_role": "u_ch340", "target_net": "+3V3"},
            {"fixture": "B", "scenario": "RAIL_OFF:+3V3", "role": "r_pu_rst", "rule": "UNPOWERED_RAIL_BACKFEED", "key_component_role": "r_pu_rst", "target_net": "+3V3"},
        ],
        "negative_fixture": "C",
        "auto_fix_expectations": [
            {"fixture": "A", "role": "r_pu_sda", "expect_eliminated": True},
            {"fixture": "A", "role": "r_pu_scl", "expect_eliminated": True},
            {"fixture": "A", "role": "r_usb_bridge", "expect_eliminated": True},
            {"fixture": "B", "role": "r_pu_rst", "expect_eliminated": True},
        ],
        "manual_advice_expectations": [
            {"fixture": "B", "role": "u_ch340", "note": "CH340C 推挽 5V TXD 倒灌需电平转换器或串联限流电阻方案，不宣称一键改网修复"}
        ],
    }

    parser_verify = {}
    try:
        for fd in FIXTURE_DEFS:
            outer_dir = FIX_DIR / fd["dir"]
            if outer_dir.exists():
                shutil.rmtree(outer_dir)
            # 通过临时工程让官方 createProject 生成合法 .eprj3 清单，再按「目录名==清单文件名==工程名」规则复制
            ts = int(time.time() * 1000)
            friendly = f"pdg_fix_{fd['id']}_{ts}"
            pname = f"pdg-fix-{fd['id'].lower()}-{ts}"
            scratch = bridge.run_checked(["open", "--headless", "true", "--mode", "half_offline"], timeout=180)
            scratch_sid = scratch["sessionId"]
            try:
                bridge.invoke(scratch_sid, f"const u = await eda.dmt_Project.createProject('{friendly}', '{pname}', undefined, undefined, 'PowerDomain Guard fixture', undefined, 'eprj3'); await eda.dmt_Project.waitForReady(u, 60000); return u;", timeout_ms=120000)
                time.sleep(1)
            finally:
                bridge.run(["session", "close", "--session", scratch_sid, "--destroy"], timeout=30)

            projects_root = Path.home() / "Documents" / "LCEDA-Pro" / "projects"
            src_dir = projects_root / friendly
            src_manifests = [f for f in src_dir.glob("*.eprj3") if f.is_file()] if src_dir.is_dir() else []
            if not src_manifests:
                raise RuntimeError(f"createProject 未生成 .eprj3: {src_dir}")
            stem = src_manifests[0].stem
            fdir = outer_dir / stem
            fdir.mkdir(parents=True)
            dst_manifest = fdir / (stem + ".eprj3")
            shutil.copy2(src_manifests[0], dst_manifest)

            sid = bridge.open_project(str(dst_manifest), headless=True)
            js = BUILD_JS.replace("__SPECS__", json.dumps(fd["specs"], ensure_ascii=False))
            val = bridge.invoke(sid, js, timeout_ms=240000)
            if val.get("errors"):
                raise RuntimeError(f"夹具 {fd['id']} 放置/布线报错: {val['errors'][:5]}")

            netlist = val["netlist"]
            roles_map = {p["role"]: p["designator"] for p in val["placed"]}
            roles_out[fd["id"]] = roles_map
            expected, actual, diffs = verify_netlist_matches_spec(fd["specs"], roles_map, netlist)
            print(f"[{fd['id']}] 组件={len(roles_map)} 预期连接脚={len(expected)} CLI网表差异={len(diffs)} DRC={val['drcSummary']}")
            if diffs:
                raise RuntimeError(f"夹具 {fd['id']} 官方网表与预期不符: {diffs[:10]}")
            (fdir / "baseline_cli_netlist.json").write_text(json.dumps(netlist, ensure_ascii=False, indent=2), encoding="utf-8")
            (fdir / "fixture_info.json").write_text(json.dumps({
                "id": fd["id"], "title": fd["title"], "generated_by": "嘉立创EDA专业版 lceda-pro CLI (官方 getNetlistFile 基准网表)",
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "project_id": val["projectId"], "schematic": val["schematicName"], "page": val["pageName"],
                "drc_summary": val["drcSummary"], "schematic_pins_verified": len(expected),
            }, ensure_ascii=False, indent=2), encoding="utf-8")

            # 关闭会话让磁盘落盘彻底完成后重开验证离线解析一致性
            bridge.run(["session", "close", "--session", sid, "--destroy"], timeout=30)
            bridge._owned_sessions = [s for s in bridge._owned_sessions if s != sid]

            board_off = load_eprj3(fdir)
            cmp_res = compare_offline_cli(board_off, netlist)
            parser_verify[fd["id"]] = cmp_res
            print(f"[{fd['id']}] 离线解析 vs 官方网表: {cmp_res['offline_pins']}/{cmp_res['cli_pins']} 引脚, 差异={cmp_res['diff_count']}")

            # 关闭会话并清理 Documents 下的临时工程目录（已确认 fixtures 目录内副本完整）
            bridge.run(["session", "close", "--session", sid, "--destroy"], timeout=30)
            bridge._owned_sessions = [s for s in bridge._owned_sessions if s != sid]
            if src_dir.is_dir() and friendly.startswith("pdg_fix_"):
                shutil.rmtree(src_dir, ignore_errors=True)
    finally:
        bridge.close_owned()

    # 把 ground_truth 中的 role 解析为具体位号，便于外部独立复核
    for p in ground_truth["positive"]:
        fid = p["fixture"]
        p["key_component"] = roles_out[fid][p.pop("key_component_role")]
        p.pop("role", None)
    for e in ground_truth["auto_fix_expectations"]:
        e["designator"] = roles_out[e["fixture"]][e.pop("role")]
    for e in ground_truth["manual_advice_expectations"]:
        e["designator"] = roles_out[e["fixture"]][e.pop("role")]

    index_map = {}
    for fd in FIXTURE_DEFS:
        dirs = [d for d in (FIX_DIR / fd["dir"]).iterdir() if d.is_dir() and (d / (d.name + ".eprj3")).is_file()]
        if dirs:
            index_map[fd["id"]] = str(dirs[0].relative_to(ROOT)).replace("\\", "/")
    (FIX_DIR / "index.json").write_text(json.dumps(index_map, ensure_ascii=False, indent=2), encoding="utf-8")
    (FIX_DIR / "roles_map.json").write_text(json.dumps(roles_out, ensure_ascii=False, indent=2), encoding="utf-8")
    (FIX_DIR / "ground_truth.json").write_text(json.dumps(ground_truth, ensure_ascii=False, indent=2), encoding="utf-8")
    (FIX_DIR / "parser_verification.json").write_text(json.dumps(parser_verify, ensure_ascii=False, indent=2), encoding="utf-8")
    assert all(v["diff_count"] == 0 for v in parser_verify.values()), parser_verify
    print("全部 3 个真实 .eprj3 夹具构建并核验通过！")


if __name__ == "__main__":
    main()
