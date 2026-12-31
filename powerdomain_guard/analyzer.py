"""多工况倒灌与上电时序安全分析求解器（纯确定性、无外部依赖）。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

from .device_kb import is_ground_net
from .models import BoardData, Branch, Finding, Scenario
from .power_graph import PowerGraphModel, build_power_graph
from .scenarios import build_scenarios, compute_energized_rails

V_UNPOWERED_REF = 1.0  # 未上电轨残余等效参考电压（V），用于保守估算电流


@dataclass
class AnalysisResult:
    board_source: str
    project_path: str
    scenarios: List[Dict[str, Any]]
    findings: List[Finding]
    summary: Dict[str, Any]
    rail_energized: Dict[str, Dict[str, float]]

    def to_dict(self) -> dict:
        return {
            "board_source": self.board_source,
            "project_path": self.project_path,
            "summary": self.summary,
            "scenarios": self.scenarios,
            "rail_energized": self.rail_energized,
            "findings": [f.to_dict() for f in self.findings],
        }


class PowerDomainAnalyzer:
    def __init__(self, model: PowerGraphModel) -> None:
        self.m = model

    @classmethod
    def for_board(cls, board: BoardData) -> "PowerDomainAnalyzer":
        return cls(build_power_graph(board))

    def _build_adj(self, energized: Dict[str, float]) -> Dict[str, List[Branch]]:
        adj: Dict[str, List[Branch]] = defaultdict(list)
        for br in self.m.branches:
            # 稳压器在输出未建立（未使能/关断/掉电）时，VIN->VOUT 通路不导通，不作为倒灌通道
            if br.kind == "regulator" and br.dst_net not in energized:
                continue
            adj[br.src_net].append(br)
            if br.bidirectional:
                rev = Branch(
                    kind=br.kind, src_net=br.dst_net, dst_net=br.src_net, bidirectional=True,
                    resistance_ohm=br.resistance_ohm, drop_v=br.drop_v, component=br.component,
                    pin_ref=br.pin_ref, rule_tag=br.rule_tag, props=br.props,
                )
                adj[br.dst_net].append(rev)
        return adj

    def _find_paths(self, adj: Dict[str, List[Branch]], start: str, goal: str, max_depth: int = 8, cap: int = 4000) -> List[List[Branch]]:
        """枚举 start -> goal 的简单路径（不重复经过网络，不穿越地网络）。"""
        results: List[List[Branch]] = []
        stack: List[Tuple[str, List[Branch], frozenset]] = [(start, [], frozenset({start}))]
        steps = 0
        while stack and len(results) < cap and steps < 60000:
            steps += 1
            cur, path, visited = stack.pop()
            if cur == goal:
                results.append(path)
                continue
            if len(path) >= max_depth:
                continue
            for br in adj.get(cur, []):
                nxt = br.dst_net
                if not nxt or is_ground_net(nxt) or nxt in visited:
                    continue
                stack.append((nxt, path + [br], visited | {nxt}))
        return results

    def _path_metrics(self, path: List[Branch]) -> Tuple[float, float, float, bool, bool]:
        diode_drops = sum(br.drop_v for br in path if br.kind in ("diode", "esd_diode"))
        has_esd = any(br.kind == "esd_diode" for br in path)
        has_bridge = any(br.props.get("is_power_bridge") for br in path)
        r_total = 0.0
        for br in path:
            if br.kind == "resistor":
                r_total += max(1.0, br.resistance_ohm)
            elif br.kind in ("logic_high_driver", "esd_diode", "diode"):
                r_total += max(1.0, br.resistance_ohm)
        r_total = max(r_total, 1.0)
        return diode_drops, r_total, 0.0, has_esd, has_bridge

    def analyze(self, scenarios: Optional[List[Scenario]] = None) -> AnalysisResult:
        m = self.m
        scenarios = scenarios or build_scenarios(m)
        findings: List[Finding] = []
        scenario_reports = []
        rail_energized: Dict[str, Dict[str, float]] = {}

        charger_bat_nets = set()
        for br in m.branches:
            if br.kind == "charger":
                charger_bat_nets.add(br.dst_net)

        for sc in scenarios:
            energized = compute_energized_rails(m, sc)
            adj = self._build_adj(energized)
            rail_energized[sc.id] = dict(energized)
            unpowered_load_rails = [
                net for net in m.load_rail_nets
                if not is_ground_net(net) and net not in energized
            ]
            unpowered_vbus = [net for net in m.usb_vbus_nets if net not in energized]
            targets = sorted(set(unpowered_load_rails) | set(unpowered_vbus))

            per_bucket: Dict[Tuple[str, str, str, str], Finding] = {}

            # A. 未上电负载电源轨的倒灌路径搜索（源：所有当前有效电压 >= 1.5V 的非地充能网络）
            sources = [(net, v) for net, v in energized.items() if not is_ground_net(net) and v >= 1.5]
            for src_net, src_v in sources:
                for tgt_net in targets:
                    if src_net == tgt_net:
                        continue
                    # 不允许起点本身就是未上电目标或途经其它未上电目标轨把别的轨也算作源
                    paths = self._find_paths(adj, src_net, tgt_net, max_depth=7, cap=2500)
                    for path in paths:
                        # 排除路径中间穿过非源充电器输出电池轨等不合理分支？允许经电池源传递
                        if not path:
                            continue
                        # 若路径不含电阻、驱动、二极管或充电器，则不是实际电气支路连接
                        diode_drops = sum(br.drop_v for br in path if br.kind in ("diode", "esd_diode"))
                        has_esd = any(br.kind == "esd_diode" for br in path)
                        has_bridge = any(br.props.get("is_power_bridge") for br in path)
                        r_total = sum(max(1.0, br.resistance_ohm) for br in path if br.kind in ("resistor", "esd_diode", "diode", "logic_high_driver"))
                        r_total = max(1.0, r_total)
                        v_raise = max(0.0, src_v - diode_drops)
                        i_ma = max(0.0, (src_v - diode_drops - V_UNPOWERED_REF)) / r_total * 1000.0

                        # 过滤纯微弱耦合（无 ESD 且非低阻桥接时电压不足 1.2V 且电流 <50µA）
                        if not has_esd and not has_bridge and v_raise < 1.2:
                            continue
                        if not has_bridge and i_ma < 0.05:
                            continue

                        # 判定 key_component、修复类别与规则名
                        pullup_br = next((br for br in path if br.props.get("is_pullup")), None)
                        bridge_br = next((br for br in path if br.props.get("is_power_bridge")), None)
                        driver_br = next((br for br in path if br.kind == "logic_high_driver"), None)

                        # 电池到 VBUS 的反灌单独归类（若源为电池网络、目标为 USB VBUS）
                        is_bat_to_usb = (src_net in m.battery_nets and tgt_net in m.usb_vbus_nets and not has_esd)
                        rule = "BATTERY_TO_USB_BACKFEED" if is_bat_to_usb else "UNPOWERED_RAIL_BACKFEED"

                        if pullup_br is not None:
                            key_comp = pullup_br.component
                            fix_kind = "retarget_pullup"
                            auto_sup = True
                        elif bridge_br is not None and is_bat_to_usb:
                            key_comp = bridge_br.component
                            fix_kind = "remove_bridge"
                            auto_sup = True
                        elif driver_br is not None:
                            key_comp = driver_br.component
                            fix_kind = "manual_level_shift"
                            auto_sup = False
                        elif bridge_br is not None:
                            key_comp = bridge_br.component
                            fix_kind = "remove_bridge" if tgt_net in m.usb_vbus_nets else ""
                            auto_sup = bool(fix_kind)
                        else:
                            # 其它直连路径（如信号线无电阻直连）
                            key_comp = next((br.component for br in path if br.component and self.m.kb.profile(self.m.board.components[br.component]).role == "load_ic") or "", path[0].component)
                            fix_kind = ""
                            auto_sup = False

                        t_nom = m.rail_nominal_v.get(tgt_net, 3.3)
                        # 分级
                        if has_bridge and not has_esd:
                            sev = "critical" if i_ma >= 50 or v_raise > 1.5 else "high"
                        elif v_raise >= t_nom + 0.8 or i_ma >= 5.0:
                            sev = "critical"
                        elif i_ma >= 0.3 or v_raise > t_nom + 0.3:
                            sev = "high"
                        else:
                            sev = "warn"

                        path_str = _format_path(src_net, path)
                        comps_involved = []
                        for br in path:
                            if br.component and br.component not in comps_involved:
                                comps_involved.append(br.component)

                        exp = self._explain_backfeed(rule, sev, sc.label_zh, src_net, src_v, tgt_net, t_nom, v_raise, i_ma, diode_drops, r_total, key_comp, pullup_br, driver_br, path_str)
                        f = Finding(
                            rule=rule, severity=sev, scenario_id=sc.id, source_net=src_net, target_net=tgt_net,
                            path=path_str, components=comps_involved, estimated_current_ma=round(i_ma, 3),
                            explanation_zh=exp, key_component=key_comp, voltage_source=src_v,
                            total_resistance_ohm=round(r_total, 2), voltage_drop_budget_v=round(diode_drops, 3),
                            fix_kind=fix_kind, auto_supported=auto_sup,
                            evidence={
                                "v_source_v": src_v, "v_rail_nominal_v": t_nom, "v_raise_target_v": round(v_raise, 3),
                                "v_diode_drops_v": round(diode_drops, 3), "r_total_ohm": round(r_total, 3),
                                "v_unpowered_ref_v": V_UNPOWERED_REF, "has_esd_diode": has_esd,
                                "scenario_label": sc.label_zh,
                                "driver_ic": driver_br.component if driver_br else "",
                                "pullup_signal_net": pullup_br.props.get("signal_net") if pullup_br else "",
                                "pullup_rail_side_net": pullup_br.props.get("rail_side_net") if pullup_br else "",
                                "pullup_signal_pin_number": pullup_br.props.get("signal_pin_number") if pullup_br else "",
                                "pullup_rail_pin_number": pullup_br.props.get("rail_pin_number") if pullup_br else "",
                                "pullup_other_pin_net": pullup_br.props.get("signal_net") if pullup_br else "",
                                "scenario_conditions": {k: round(val, 2) for k, val in energized.items()},
                            },
                        )
                        k = (rule, src_net, tgt_net, key_comp)
                        prev = per_bucket.get(k)
                        if prev is None or f.estimated_current_ma > prev.estimated_current_ma:
                            per_bucket[k] = f

            # B. USB VBUS 直接向电池正极倒灌（USB 外部电源确实在位且电压高于锂电安全上限）
            src_usb_active = [net for net in m.usb_vbus_nets if net in sc.active_sources]
            if src_usb_active:
                for usb_net in src_usb_active:
                    usb_v = sc.active_sources.get(usb_net, energized.get(usb_net, 5.0))
                    if usb_v < 4.6:
                        continue  # VBUS 欠压（如 3.2V）不构成对电池的过压直充
                    for bat_net in m.battery_nets:
                        paths = self._find_paths(adj, usb_net, bat_net, max_depth=5, cap=2000)
                        for path in paths:
                            if any(br.kind == "charger" for br in path):
                                continue  # 经 TP4056 正常充电通道不算倒灌
                            bridge_br = next((br for br in path if br.kind == "resistor"), None)
                            if bridge_br is None:
                                continue
                            r_tot = max(1.0, sum(max(1.0, br.resistance_ohm) for br in path if br.kind == "resistor"))
                            key_comp = bridge_br.component
                            comps_involved = list(dict.fromkeys(br.component for br in path if br.component))
                            f = Finding(
                                rule="USB_TO_BATTERY_DIRECT", severity="critical", scenario_id=sc.id,
                                source_net=usb_net, target_net=bat_net,
                                path=_format_path(usb_net, path), components=comps_involved,
                                estimated_current_ma=round(max(0.0, usb_v - 3.7) / r_tot * 1000.0, 3),
                                explanation_zh=(
                                    f"在「{sc.label_zh}」工况下，USB 电源网络 {usb_net}（{usb_v:.2f}V）经非充电管理路径"
                                    f"（桥接器件 {key_comp}，路径 {' -> '.join(_format_path(usb_net, path))}）直接连到电池正极 {bat_net}。"
                                    f"这条路径绕过了 TP4056 充电 IC 的恒流/恒压与截止控制，空载或低内阻回路下电池正极节点将被拉向约 {usb_v:.1f}V（超过 1S 锂电 4.2V 恒压上限与 4.25V 保护阈值），存在过充安全隐患。"
                                ),
                                key_component=key_comp, voltage_source=usb_v, total_resistance_ohm=round(r_tot, 2),
                                fix_kind="remove_bridge", auto_supported=True,
                                evidence={
                                    "v_source_v": usb_v, "bridge_resistor_ohm": bridge_br.resistance_ohm,
                                    "bypassed_charger": True, "scenario_label": sc.label_zh,
                                },
                            )
                            k = ("USB_TO_BATTERY_DIRECT", usb_net, bat_net, key_comp)
                            prev = per_bucket.get(k)
                            if prev is None or f.estimated_current_ma > prev.estimated_current_ma:
                                per_bucket[k] = f

            findings.extend(per_bucket.values())
            scenario_reports.append({
                "id": sc.id,
                "label_zh": sc.label_zh,
                "active_sources": sc.active_sources,
                "unpowered_load_rails": unpowered_load_rails,
                "energized_rails": {k: round(v, 3) for k, v in energized.items()},
                "finding_count": len(per_bucket),
            })

        # C. EN 悬空与时序/使能检查（与具体工况无关的静态属性，附到 EACH? 只报告一次，scenario_id='STATIC'）
        findings.extend(self._check_en_constraints())

        summary = {
            "scenario_count": len(scenario_reports),
            "finding_total": len(findings),
            "by_rule": _count_by(findings, lambda f: f.rule),
            "by_severity": _count_by(findings, lambda f: f.severity),
            "auto_fixable_findings": sum(1 for f in findings if f.auto_supported),
            "manual_advice_findings": sum(1 for f in findings if f.fix_kind and not f.auto_supported),
        }
        return AnalysisResult(
            board_source=self.m.board.source,
            project_path=self.m.board.project_path,
            scenarios=scenario_reports,
            findings=findings,
            summary=summary,
            rail_energized=rail_energized,
        )

    def _explain_backfeed(self, rule, sev, sc_label, src_net, src_v, tgt_net, t_nom, v_raise, i_ma, drops, r_total, key_comp, pullup_br, driver_br, path_str) -> str:
        if rule == "BATTERY_TO_USB_BACKFEED":
            return (
                f"在「拔掉 USB（电池单供电）」工况下，电池正极网络 {src_net}（标称 {src_v:.2f}V）通过低阻跨接支路（桥接器件 {key_comp}）"
                f"向无外部供电的 USB VBUS 网络 {tgt_net} 倒灌电压。路径：{path_str}。"
                f"这会令 VBUS 及挂载在 VBUS 上的 USB 外设在未插线时被电池反向供电，并可能经 USB 端口向电脑接口倒灌。修复：隔离/断开 {key_comp} 桥接支路。"
            )
        extra = ""
        if pullup_br is not None:
            extra = f"根因是上拉电阻 {key_comp} 将信号网络 {pullup_br.props.get('signal_net')} 上拉到了非本域电源轨 {pullup_br.props.get('rail_side_net')}，而目标芯片供电轨为 {tgt_net}。"
        elif driver_br is not None:
            extra = f"根因是芯片 {driver_br.component}（当前供电轨带电）的输出脚 {driver_br.props.get('pin_name')} 推挽高电平经信号网络驱动到未上电芯片输入脚，需加电平转换器或串联限流电阻并评估钳位电流。"
        return (
            f"在「{sc_label}」工况下，电源轨 {tgt_net}（正常标称 {t_nom:.2f}V）未建立供电，"
            f"而另一电源域网络 {src_net}（{src_v:.2f}V）经跨域支路向它倒灌。路径：{path_str}。"
            f"未上电轨可能被抬升至约 {v_raise:.2f}V（已扣除二极管压降共 {drops:.2f}V），串联阻抗约 {r_total:.1f}Ω，"
            f"保守估算注入电流约 {i_ma:.3f}mA（参考未上电轨残余电位 {V_UNPOWERED_REF}V）。{extra}风险等级：{sev}。"
        )

    def _check_en_constraints(self) -> List[Finding]:
        out: List[Finding] = []
        m = self.m
        # 汇总所有稳压器件（LDO 与 Boost）的 EN/VIN/VOUT 信息
        boost_vout_by_des = {info["component"]: vout for vout, info in m.boost_by_vout.items()}
        regs = []
        for des, c in m.board.components.items():
            p = m.kb.profile(c)
            if p.role in ("regulator", "boost_converter") and p.en_pin:
                en_net = c.pins[p.en_pin].net if p.en_pin in c.pins else ""
                vin_net = c.pins[p.vin_pin].net if p.vin_pin in c.pins else ""
                vout_net = next((c.pins[pn].net for pn in p.vout_pins if pn in c.pins and c.pins[pn].net), "") if p.vout_pins else boost_vout_by_des.get(des, "")
                regs.append((des, c, p, en_net, vin_net, vout_net))

        for des, c, p, en_net, vin_net, vout_net in regs:
            if not en_net:
                out.append(Finding(
                    rule="FLOATING_ENABLE", severity="warn", scenario_id="STATIC",
                    source_net="", target_net=vin_net, path=[des], components=[des],
                    estimated_current_ma=0.0, key_component=des, auto_supported=False,
                    explanation_zh=f"稳压器 {des}（型号 {c.name}）的使能脚 {p.en_pin}（{c.pins[p.en_pin].name}）悬空，LDO 可能无法稳定开启，导致后级电源轨处于间歇半上电状态。",
                    fix_kind="manual_advice", evidence={"en_pin": p.en_pin},
                ))
                continue

            # 1) 分压阈值定量核查：收集接在 EN 网络上的上拉电阻（到非地电源网络）与下拉电阻（到地）
            pullups = []   # (res_des, r_ohm, rail_net)
            pulldowns = [] # (res_des, r_ohm)
            for br in m.branches:
                if br.kind != "resistor" or (br.src_net != en_net and br.dst_net != en_net):
                    continue
                other = br.dst_net if br.src_net == en_net else br.src_net
                if other == en_net or br.resistance_ohm <= 2.0:
                    continue
                if is_ground_net(other):
                    pulldowns.append((br.component, br.resistance_ohm))
                else:
                    pullups.append((br.component, br.resistance_ohm, other))

            if pullups and pulldowns:
                # 取第一组代表性分压对（多上拉节点方程在 compute_en_voltage 中精确处理，这里按主导上拉计算静态阈值）
                rt_des, r_top, pull_rail = pullups[0]
                _, r_bot = pulldowns[0]
                v_src = m.rail_nominal_v.get(pull_rail, 5.0 if pull_rail in m.usb_vbus_nets else (3.7 if pull_rail in m.battery_nets else 3.3))
                v_en = v_src * r_bot / (r_top + r_bot)
                if v_en < 1.2:
                    out.append(Finding(
                        rule="EN_DIVIDER_THRESHOLD_LOW", severity="warn", scenario_id="STATIC",
                        source_net=pull_rail, target_net=vout_net,
                        path=[pull_rail, rt_des, en_net, vout_net], components=[rt_des, des],
                        estimated_current_ma=0.0, key_component=rt_des, auto_supported=False,
                        explanation_zh=(
                            f"使能分压不足：稳压器 {des} 的 EN 网络 {en_net} 由 {pull_rail}（约 {v_src:.2f}V）经上拉电阻 {rt_des}（{r_top:.0f}Ω）"
                            f"与下拉电阻分压（{r_bot:.0f}Ω）驱动，计算得 EN 电压约 {v_en:.2f}V，低于 1.2V 典型使能门限（更低于保守 VIH 裕量 1.5V），"
                            f"稳压器可能无法开启，导致输出电源轨 {vout_net} 无法建立或处于半上电间歇状态。"
                        ),
                        fix_kind="manual_en_divider",
                        evidence={"r_top_ohm": r_top, "r_bot_ohm": r_bot, "v_pull_rail": v_src, "v_en_calculated": round(v_en, 3), "en_pin_net": en_net},
                    ))

            # 2) 跨电源域 EN 上拉依赖核查：EN 经电阻上拉到 USB VBUS，而芯片输入 VIN 来自电池（拔 USB 后即使电池有电也被关断）
            for rt_des, r_top, pull_rail in pullups:
                if pull_rail in m.usb_vbus_nets and vin_net in m.battery_nets and vin_net != pull_rail:
                    out.append(Finding(
                        rule="EN_CROSS_DOMAIN_USB_DEPENDENCY", severity="warn", scenario_id="BAT_ONLY_NO_USB",
                        source_net=pull_rail, target_net=vout_net,
                        path=[pull_rail, rt_des, en_net, des, vout_net], components=[rt_des, des],
                        estimated_current_ma=0.0, key_component=rt_des, auto_supported=False,
                        explanation_zh=(
                            f"跨电源域使能依赖：电池供电稳压器 {des}（VIN 接 {vin_net}）的 EN 脚却经电阻 {rt_des} 上拉到 USB 电源 {pull_rail}。"
                            f"后果是在「电池单供电（拔掉 USB）」工况下，EN 上拉电源消失，{des} 被关闭，后级电源轨 {vout_net} 在电池有电时也无法输出。"
                        ),
                        fix_kind="manual_retarget_en",
                        evidence={"en_pullup_resistor": rt_des, "en_pullup_net": pull_rail, "regulator_vin_net": vin_net},
                    ))
        return out


def _format_path(src_net: str, path: List[Branch]) -> List[str]:
    out = [src_net]
    for br in path:
        label = br.component if br.component else br.kind
        if br.kind == "esd_diode":
            label = f"{br.pin_ref}(ESD {br.drop_v}V)"
        elif br.kind == "logic_high_driver":
            label = f"{br.component}.{br.props.get('pin_name')}(推挽高电平)"
        out.append(f"{label} -> {br.dst_net}")
    return out


def _count_by(items, key_fn):
    out: Dict[str, int] = {}
    for it in items:
        k = key_fn(it)
        out[k] = out.get(k, 0) + 1
    return out
