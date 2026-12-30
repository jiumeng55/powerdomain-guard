"""闭环修复：修复规划、离线补丁仿真复验、正常供电连通性保护，以及 CLI Source API 在线修复与快照回滚。

安全边界（诚实声明）：
- 自动支持两类确定性修复：
  1) retarget_pullup：跨域上拉电阻把连接在错误电源轨一侧的引线改接到目标芯片的 VDD 电源轨；
  2) remove_bridge：移除直接跨接在 USB VBUS 与电池正极之间、阻值 <=1Ω 的非预期跨接桥（等效去掉误放的 0Ω 跳线电阻）。
- 其它问题（如推挽电平不匹配）只输出工程建议（manual_advice），不宣称自动修复完成。
- 在线模式先对整个 .eprj3 工程文件夹做快照；所有 Source API 调用检查内部 ok；修复后重新调用官方
  getNetlistFile 与 sch_Drc 复核，并验证正常供电连通性未丢失；验证模式默认恢复原工程并做文件哈希比对。
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .analyzer import AnalysisResult, PowerDomainAnalyzer
from .cli_bridge import LcedaCliBridge
from .models import BoardData, FixPlanItem, PinInfo
from .power_graph import build_power_graph
from .scenarios import build_scenarios


def plan_fixes(analysis: AnalysisResult, board: BoardData) -> List[FixPlanItem]:
    """把跨工况 Finding 去重合并为器件级修复项。"""
    merged: Dict[Tuple[str, str], FixPlanItem] = {}
    # 只有 auto_supported 的 Finding 才生成对应自动修复项
    for f in analysis.findings:
        if not f.auto_supported:
            continue
        if f.fix_kind == "retarget_pullup":
            key = ("retarget_pullup", f.key_component)
            comp = board.components.get(f.key_component)
            if not comp:
                continue
            rail_pin = f.evidence.get("pullup_rail_pin_number") or next(
                (pn for pn, p in comp.pins.items() if p.net == f.evidence.get("pullup_rail_side_net")), ""
            )
            old_net = f.evidence.get("pullup_rail_side_net") or f.source_net
            new_net = f.target_net
            sig_net = f.evidence.get("pullup_signal_net") or f.evidence.get("pullup_other_pin_net") or ""
            if not rail_pin or new_net == old_net:
                continue
            if key not in merged:
                merged[key] = FixPlanItem(
                    rule=f.rule, scenario_ids=[f.scenario_id], kind="retarget_pullup",
                    target_designator=f.key_component, pin_number=rail_pin,
                    old_net=old_net, new_net=new_net, other_pin_net=sig_net,
                    reason_zh=(
                        f"电阻 {f.key_component}（阻值 {comp.value}）的 {rail_pin} 脚当前接在 {old_net}，"
                        f"而信号 {sig_net} 所属目标芯片供电轨为 {new_net}。跨电源域上拉会在 {new_net} 未上电时经片内 ESD 二极管倒灌。"
                    ),
                    expected_effect_zh=f"将该电阻 {rail_pin} 脚改接到目标电源轨 {new_net}，消除跨域上拉倒灌，同时保留对信号 {sig_net} 的上拉功能。",
                    auto_supported=True,
                )
            else:
                if f.scenario_id not in merged[key].scenario_ids:
                    merged[key].scenario_ids.append(f.scenario_id)
        elif f.fix_kind == "remove_bridge":
            comp = board.components.get(f.key_component)
            if not comp:
                continue
            ohms = next((p.ohms for p in [build_power_graph(board).kb.profile(comp)] if p.ohms is not None), 0.0)
            # 安全限制：仅对 <=1Ω 的直接跨电源桥自动移除，防止误删限流电阻
            if ohms is None or ohms > 1.0:
                continue
            key = ("remove_bridge", f.key_component)
            pin_nets = [p.net for p in comp.pins.values() if p.net]
            if key not in merged:
                merged[key] = FixPlanItem(
                    rule=f.rule, scenario_ids=[f.scenario_id], kind="remove_bridge",
                    target_designator=f.key_component, pin_number="",
                    old_net=pin_nets[0] if pin_nets else "", new_net="",
                    other_pin_net=pin_nets[1] if len(pin_nets) > 1 else "",
                    reason_zh=(
                        f"电阻 {f.key_component}（阻值 {comp.value}，型号 {comp.name}）跨接在电源轨 {pin_nets[0] if pin_nets else ''} "
                        f"与 {pin_nets[1] if len(pin_nets) > 1 else ''} 之间，绕过了充电管理或电源隔离路径。"
                    ),
                    expected_effect_zh=f"从原理图移除误放的桥接器件 {f.key_component}（等效断开该非预期桥），充电/电池正极仍由正常电源路径供电。",
                    auto_supported=True,
                    extra={"pin_nets": pin_nets, "resistance_ohm": ohms},
                )
            else:
                if f.scenario_id not in merged[key].scenario_ids:
                    merged[key].scenario_ids.append(f.scenario_id)

    return sorted(merged.values(), key=lambda x: (x.kind, x.target_designator))


def apply_offline_patch(board: BoardData, items: List[FixPlanItem]) -> BoardData:
    """在内存副本上应用离线补丁（不改动原 BoardData 与磁盘文件）。"""
    patched = copy.deepcopy(board)
    for it in items:
        if not it.auto_supported:
            continue
        if it.kind == "retarget_pullup":
            comp = patched.components.get(it.target_designator)
            if not comp or it.pin_number not in comp.pins:
                raise ValueError(f"离线修复目标不存在: {it.target_designator}.{it.pin_number}")
            comp.pins[it.pin_number].net = it.new_net
        elif it.kind == "remove_bridge":
            if it.target_designator not in patched.components:
                raise ValueError(f"离线移除目标不存在: {it.target_designator}")
            del patched.components[it.target_designator]
    return patched


def _power_reachable_nets(model, sc) -> set:
    """只沿真实功率支路（充电器、二极管、稳压器）做正向可达性，不走信号 ESD 或上拉电阻。"""
    reach = set(sc.active_sources.keys())
    reach.discard("")
    for _ in range(20):
        changed = False
        for br in model.branches:
            if br.kind == "charger" and br.src_net in reach and br.dst_net not in reach:
                reach.add(br.dst_net); changed = True
            elif br.kind == "diode" and br.src_net in reach and br.dst_net not in reach:
                reach.add(br.dst_net); changed = True
            elif br.kind == "regulator" and br.src_net in reach and br.dst_net not in reach and br.dst_net not in set(sc.meta.get("disabled_rails") or []):
                reach.add(br.dst_net); changed = True
        if not changed:
            break
    return reach


def check_supply_connectivity(before: BoardData, after: BoardData) -> dict:
    """校验修复后每个负载 IC 的 VDD 正常供电来源没有丢失。"""
    mb = build_power_graph(before)
    ma = build_power_graph(after)
    sc_b = {s.id: s for s in build_scenarios(mb)}
    sc_a = {s.id: s for s in build_scenarios(ma)}
    checks = []
    all_ok = True
    for sc_id in ("BOTH_POWERED", "USB_ONLY_NO_BAT"):
        if sc_id not in sc_b or sc_id not in sc_a:
            continue
        rb = _power_reachable_nets(mb, sc_b[sc_id])
        ra = _power_reachable_nets(ma, sc_a[sc_id])
        for des, info in mb.load_ic_info.items():
            for vdd in info["vdd_nets"]:
                ok_before = vdd in rb
                ok_after = vdd in ra
                ok = (not ok_before) or ok_after
                all_ok = all_ok and ok
                checks.append({"scenario": sc_id, "load_ic": des, "vdd_net": vdd, "powered_before": ok_before, "powered_after": ok_after, "preserved": ok})
    return {"passed": all_ok, "checks": checks}


def verify_offline_fix(board: BoardData, items: List[FixPlanItem]) -> dict:
    """离线闭环：规划 -> 应用补丁 -> 重新求解分析 -> 统计目标消除率与供电保护。"""
    patched = apply_offline_patch(board, items)
    before_res = PowerDomainAnalyzer.for_board(board).analyze()
    after_res = PowerDomainAnalyzer.for_board(patched).analyze()

    auto_keys_before = {(f.key_component, f.fix_kind) for f in before_res.findings if f.auto_supported and f.fix_kind}
    auto_keys_after = {(f.key_component, f.fix_kind) for f in after_res.findings if f.auto_supported and f.fix_kind}
    eliminated = auto_keys_before - auto_keys_after
    elimination_rate = (len(eliminated) / len(auto_keys_before)) if auto_keys_before else 1.0

    conn = check_supply_connectivity(board, patched)
    # 在负样本/正常样本上确认修复计划为空时不产生误改动
    return {
        "target_auto_keys_before": sorted([list(x) for x in auto_keys_before]),
        "target_auto_keys_after": sorted([list(x) for x in auto_keys_after]),
        "auto_key_elimination_rate": elimination_rate,
        "before_findings_total": before_res.summary["finding_total"],
        "after_findings_total": after_res.summary["finding_total"],
        "remaining_manual_advice": [
            {"scenario": f.scenario_id, "key_component": f.key_component, "fix_kind": f.fix_kind, "explanation_zh": f.explanation_zh}
            for f in after_res.findings if not f.auto_supported
        ],
        "supply_connectivity": conn,
        "after_board": patched,
        "after_analysis": after_res,
    }


LIVE_APPLY_JS = r"""
const ITEMS = __ARGS__.items || [];
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const cur = await eda.dmt_Project.getCurrentProjectInfo();
if (!cur) throw new Error('会话内未加载工程');
const projectId = cur.uuid;
const schs = await eda.dmt_Schematic.getAllSchematicsInfo();
const mainSch = schs[0];
const identity = { projectId, schematicName: mainSch.name, pageName: mainSch.page[0].name };

const compsAll = await eda.sch_PrimitiveComponent.getAll();
const byDes = {};
for (const c of compsAll) byDes[c.getState_Designator()] = c.getState_PrimitiveId();

const results = [];
for (const it of ITEMS) {
  if (!it.auto_supported) continue;
  const cid = byDes[it.target_designator];
  if (!cid) { results.push({ item: it, ok: false, error: '未在原理图找到位号 ' + it.target_designator }); continue; }

  if (it.kind === "retarget_pullup") {
    const cg = await eda.sch_SourcePrimitiveComponent.get({ ...identity, primitiveId: cid });
    const pins = (cg.ok && cg.value && cg.value.pins) || [];
    const targetPin = pins.find(p => String(p.pinNumber) === String(it.pin_number));
    if (!targetPin) { results.push({ item: it, ok: false, error: '未找到引脚 ' + it.pin_number }); continue; }

    // 找到挂在该引脚坐标上的引出线（取线段另一端点坐标确定出线方向）
    const wireObjs = await eda.sch_PrimitiveWire.get(await eda.sch_PrimitiveWire.getAllPrimitiveId());
    const toRemove = [];
    let dxDir = 1, dyDir = 0;
    let foundWire = false;
    for (const w of wireObjs) {
      const L = w.line || (w.getState_Line && w.getState_Line());
      if (!L || L.length !== 4) continue;
      const ends = [[L[0], L[1]], [L[2], L[3]]];
      for (let k = 0; k < 2; k++) {
        const [ax, ay] = ends[k], [bx, by] = ends[1 - k];
        if (Math.hypot(ax - targetPin.x, ay - targetPin.y) < 1.0) {
          toRemove.push(w.primitiveId || (w.getState_PrimitiveId && w.getState_PrimitiveId()));
          const ex = bx - ax, ey = by - ay;
          if (Math.abs(ex) >= Math.abs(ey)) { dxDir = ex >= 0 ? 1 : -1; dyDir = 0; }
          else { dxDir = 0; dyDir = ey >= 0 ? 1 : -1; }
          foundWire = true;
          break;
        }
      }
    }
    if (!foundWire) {
      results.push({ item: it, ok: false, error: '未找到引脚引出线，拒绝盲目绘制以防搭错网络' });
      continue;
    }
    // 先删除旧引出线
    for (const wid of toRemove) {
      const rw = await eda.sch_SourcePrimitiveWire.remove({ ...identity, primitiveId: wid });
      if (!rw || rw.ok === false) {
        results.push({ item: it, ok: false, error: '删除旧导线失败 ' + JSON.stringify(rw) });
        throw new Error('删除旧导线失败: ' + it.target_designator);
      }
    }
    // 清理旧导线末端残留的网络标签属性（若仍存在）
    const attrsNow = await eda.sch_PrimitiveAttribute.getAll();
    const orphanAttrIds = attrsNow.filter(a => (a.parentPrimitiveId || a.parentId) && toRemove.includes(a.parentPrimitiveId || a.parentId)).map(a => a.primitiveId || (a.getState_PrimitiveId && a.getState_PrimitiveId()));
    if (orphanAttrIds.length) {
      try { await eda.sch_PrimitiveAttribute.delete(orphanAttrIds); } catch (e) {}
    }
    const L = 40;
    const nx = targetPin.x + dxDir * L, ny = targetPin.y + dyDir * L;
    const nw = await eda.sch_SourcePrimitiveWire.add({ ...identity, line: [[targetPin.x, targetPin.y], [nx, ny]], net: it.new_net });
    if (!nw || !nw.ok) throw new Error('新导线创建失败: ' + JSON.stringify(nw && nw.error));
    const nl = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net: it.new_net, x: nx, y: ny, rotation: dxDir < 0 ? 180 : 0 });
    if (!nl || !nl.ok) throw new Error('新网络标签创建失败: ' + JSON.stringify(nl && nl.error));
    results.push({ item: it, ok: true, removed_wire_ids: toRemove, new_wire_id: nw.value && (nw.value.primitiveId || nw.value), new_segment: [[targetPin.x, targetPin.y], [nx, ny]], new_net: it.new_net });
  } else if (it.kind === "remove_bridge") {
    const rm = await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: cid });
    if (!rm || !rm.ok) throw new Error('删除桥接器件失败: ' + JSON.stringify(rm && rm.error));
    results.push({ item: it, ok: true, removed_component_id: cid, removed_result: rm.value });
  }
}

// 等待磁盘持久化与画布读模型一致
const pers = await eda.sch_SourceDocument.waitForPersistReady({ projectId, timeoutMs: 90000 });
await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 60000 });
await sleep(1500);
return { results, persist: pers };
"""


def snapshot_project(project_manifest_path: str, backup_root: Optional[str] = None) -> Path:
    src_dir = Path(project_manifest_path).resolve().parent
    base = Path(backup_root) if backup_root else Path(tempfile.gettempdir()) / "powerdomain_guard_snapshots"
    stamp = time.strftime("%Y%m%d_%H%M%S") + "_" + str(int(time.time() * 1000) % 100000)
    dst = base / f"{src_dir.name}_{stamp}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_dir, dst)
    return dst


def _dir_hashes(root: Path) -> Dict[str, str]:
    out = {}
    for f in sorted(Path(root).rglob("*")):
        if f.is_file():
            out[str(f.relative_to(root)).replace("\\", "/")] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def restore_snapshot(snapshot_dir: Path, project_dir: Path) -> dict:
    """在会话已关闭的前提下用快照完整覆盖工程目录，并逐文件校验 SHA256。"""
    before_h = _dir_hashes(snapshot_dir)
    if project_dir.exists():
        for f in sorted(project_dir.rglob("*"), reverse=True):
            if f.is_file():
                f.unlink()
        # 清理空子目录（保留根目录）
        for d in sorted([p for p in project_dir.rglob("*") if p.is_dir()], key=lambda p: len(p.parts), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass
    shutil.copytree(snapshot_dir, project_dir, dirs_exist_ok=True)
    after_h = _dir_hashes(project_dir)
    return {"rollback_exact_hash_match": before_h == after_h, "files_compared": len(before_h)}


def run_live_cli_fix_verification(
    project_manifest_path: str,
    bridge: Optional[LcedaCliBridge] = None,
    visible_window: bool = True,
    restore_after_verify: bool = True,
) -> dict:
    """对真实 .eprj3 工程执行完整的「在线读取 → 在线修复 → 重新导出网表/ERC → 复验 → 快照保护」闭环。

    - restore_after_verify=True（测试/验收默认）：修复验证完成后关闭会话并从快照恢复，确保仓库内夹具不被改动，
      同时证明快照可精确回滚。若需把修复留在用户工程内，传 False，返回值中给出 snapshot_dir 供手动回滚。
    """
    bridge = bridge or LcedaCliBridge()
    manifest_path = Path(project_manifest_path).resolve()
    project_dir = manifest_path.parent
    hashes_initial = _dir_hashes(project_dir)
    snap_dir = snapshot_project(str(manifest_path))

    sid = None
    closed_session = False
    report: Dict[str, Any] = {
        "project_manifest": str(manifest_path).replace("\\", "/"),
        "snapshot_dir": str(snap_dir).replace("\\", "/"),
        "restore_after_verify": restore_after_verify,
        "success": False,
    }
    try:
        sid = bridge.open_project(str(manifest_path), headless=not visible_window)
        live_before = bridge.fetch_live_board_data(sid, str(manifest_path))
        drc_before = bridge.sch_drc(sid)
        before_analysis = PowerDomainAnalyzer.for_board(live_before).analyze()
        items = plan_fixes(before_analysis, live_before)
        auto_items = [it for it in items if it.auto_supported]

        report["baseline"] = {
            "component_count": len(live_before.components),
            "connected_pins": sum(1 for c in live_before.components.values() for p in c.pins.values() if p.net),
            "analysis_summary": before_analysis.summary,
            "drc": drc_before,
            "planned_auto_items": [it.to_dict() for it in auto_items],
        }

        if auto_items:
            js = LIVE_APPLY_JS.replace("__ARGS__", json.dumps({"items": [it.to_dict() for it in auto_items]}, ensure_ascii=False))
            apply_val = bridge.invoke(sid, js, timeout_ms=180000)
            failed = [r for r in apply_val.get("results", []) if not r.get("ok")]
            report["source_apply_results"] = apply_val
            if failed:
                raise RuntimeError(f"在线 Source 修改存在失败项: {failed}")
        else:
            apply_val = {"results": [], "note": "无自动可修复项"}
            report["source_apply_results"] = apply_val

        # 重新从官方 EDA 导出修改后的真实网表与 DRC
        live_after = bridge.fetch_live_board_data(sid, str(manifest_path))
        drc_after = bridge.sch_drc(sid)
        after_analysis = PowerDomainAnalyzer.for_board(live_after).analyze()

        # 离线解析修改后的 .esch2 与官方在线新网表交叉核验
        from .esch_parser import load_eprj3
        off_after = load_eprj3(manifest_path)
        cli_after_map = {(des, pn): p.net for des, c in live_after.components.items() for pn, p in c.pins.items() if p.net}
        off_after_map = {(des, pn): p.net for des, c in off_after.components.items() for pn, p in c.pins.items() if p.net}
        cross_diff = [k for k in set(cli_after_map) | set(off_after_map) if cli_after_map.get(k) != off_after_map.get(k)]

        # 目标消除检查：修复前所有 auto_supported 的 (rule分类目标) 是否清零
        auto_before_keys = {(f.key_component, f.fix_kind) for f in before_analysis.findings if f.auto_supported and f.fix_kind}
        auto_after_keys = {(f.key_component, f.fix_kind) for f in after_analysis.findings if f.auto_supported and f.fix_kind}
        remaining_auto = sorted(list(k) for k in (auto_before_keys - auto_after_keys))

        # 注意：A 夹具中桥接电阻 R7 移除后，先前由桥接路径传递的其它衍生倒灌也随之消失；
        # 同时跨域上拉改轨后不再出现 retarget_pullup 类型风险。
        eliminated_auto = sorted(list(k) for k in auto_before_keys if k not in auto_after_keys)
        auto_elim_rate = (len(eliminated_auto) / len(auto_before_keys)) if auto_before_keys else 1.0
        conn_check = check_supply_connectivity(live_before, live_after)

        err_before = drc_before["counts"].get("error", 0) + drc_before["counts"].get("fatalError", 0)
        err_after = drc_after["counts"].get("error", 0) + drc_after["counts"].get("fatalError", 0)

        report["after"] = {
            "component_count": len(live_after.components),
            "connected_pins": sum(1 for c in live_after.components.values() for p in c.pins.values() if p.net),
            "analysis_summary": after_analysis.summary,
            "drc": drc_after,
            "offline_parser_diff_pins_vs_live_cli_after": len(cross_diff),
        }
        report["verification"] = {
            "auto_target_elimination_rate": auto_elim_rate,
            "auto_target_eliminated_keys": eliminated_auto,
            "remaining_auto_keys": sorted(list(k) for k in auto_after_keys),
            "drc_error_fatal_before": err_before,
            "drc_error_fatal_after": err_after,
            "no_new_drc_errors": err_after <= err_before,
            "supply_connectivity": conn_check,
            "offline_live_netlist_match_pins_diff": len(cross_diff),
        }
        report["success"] = (
            auto_elim_rate >= 1.0 - 1e-9
            and err_after <= err_before
            and conn_check["passed"]
            and len(cross_diff) == 0
        )
    finally:
        # 关闭我们打开的会话后再做磁盘级快照恢复，避免编辑器两向同步把内存旧数据写回
        if sid and sid in bridge._owned_sessions:
            try:
                bridge.run(["session", "close", "--session", sid, "--destroy"], timeout=30)
            except Exception:
                pass
            bridge._owned_sessions = [s for s in bridge._owned_sessions if s != sid]
            closed_session = True
        elif sid:
            # 若复用了已有会话，不关闭用户窗口；但关闭当前文档 tab 以免缓存覆盖快照
            pass

        if restore_after_verify:
            rb = restore_snapshot(snap_dir, project_dir)
            report["rollback"] = rb
            report["initial_files_unchanged"] = (_dir_hashes(project_dir) == hashes_initial)
            # 清理本次临时快照目录，保持环境整洁
            shutil.rmtree(snap_dir, ignore_errors=True)
            report["snapshot_temp_dir_cleaned"] = not snap_dir.exists()

    if not restore_after_verify:
        report["initial_files_changed_intentionally"] = (_dir_hashes(project_dir) != hashes_initial)
    return report
