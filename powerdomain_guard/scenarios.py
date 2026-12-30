"""动态上下电工况生成与电源轨充能不动点计算。"""

from __future__ import annotations

from typing import Dict, List, Set, Tuple

from .device_kb import is_ground_net
from .models import BoardData, Scenario
from .power_graph import PowerGraphModel


def build_scenarios(m: PowerGraphModel) -> List[Scenario]:
    """生成 5 类有明确工程含义的供电工况。"""
    scenarios: List[Scenario] = []
    usb_src = {net: 5.0 for net in m.usb_vbus_nets}
    bat_src = {net: 3.7 for net in m.battery_nets}

    # 1. 双电源正常上电（USB 5V 与电池同时在位）
    scenarios.append(Scenario(
        id="BOTH_POWERED", label_zh="双电源正常上电（USB 插入 + 电池在位）",
        active_sources={**usb_src, **bat_src}, source_kind="normal",
        meta={"disabled_rails": []},
    ))

    # 2. USB 单供电（无电池或电池未接入）
    scenarios.append(Scenario(
        id="USB_ONLY_NO_BAT", label_zh="USB 单供电（仅插 USB，电池未接入）",
        active_sources={**usb_src}, source_kind="normal",
        meta={"disabled_rails": []},
    ))

    # 3. 电池单供电（拔掉 USB）
    scenarios.append(Scenario(
        id="BAT_ONLY_NO_USB", label_zh="电池单供电（拔掉 USB，VBUS 无外部电源）",
        active_sources={**bat_src}, source_kind="normal",
        meta={"disabled_rails": []},
    ))

    # 4. 各后级稳压输出轨未建立/关断（LDO 过流保护、未使能或时序延迟），而前级电源仍在
    ldo_vouts = sorted(set(m.regulator_by_vout.keys()))
    if not ldo_vouts:
        # 无稳压器时也保留一个明确的 USB 掉电边界工况
        scenarios.append(Scenario(
            id="RAIL_OFF:BOTH", label_zh="无后级稳压器（保留边界工况）",
            active_sources={**bat_src}, source_kind="rail_off",
            meta={"disabled_rails": []},
        ))
    else:
        for vout in ldo_vouts:
            scenarios.append(Scenario(
                id=f"RAIL_OFF:{vout}",
                label_zh=f"后级电源轨 {vout} 未建立/被关断（稳压器 LDO 未输出，其余前级电源正常）",
                active_sources={**usb_src, **bat_src}, source_kind="rail_off",
                target_off_net=vout,
                meta={"disabled_rails": [vout]},
            ))

    # 5. USB VBUS 欠压（线阻压降或充电器预充导致 VBUS 跌至约 3.2V，低于 LDO 正常稳定压差要求）
    vbus_brown = {net: 3.2 for net in m.usb_vbus_nets}
    scenarios.append(Scenario(
        id="VBUS_BROWNOUT", label_zh="USB VBUS 欠压跌落（VBUS 跌至约 3.2V，电池在位）",
        active_sources={**vbus_brown, **bat_src}, source_kind="brownout",
        meta={"disabled_rails": [], "usb_voltage_override": 3.2},
    ))
    return scenarios


def compute_energized_rails(m: PowerGraphModel, sc: Scenario) -> Dict[str, float]:
    """计算给定工况下由正常电源支路充能的网络电压（不含信号 ESD 寄生通路）。"""
    energized: Dict[str, float] = {}
    for net, v in sc.active_sources.items():
        if not is_ground_net(net) and v > 0.5:
            energized[net] = max(energized.get(net, 0.0), float(v))
    disabled_rails = set(sc.meta.get("disabled_rails") or [])

    # 预收集 LDO EN 分压电阻关系（EN 通过电阻接至电源轨时，电源轨带电则 EN 被拉高，认为 EN 有效）
    ldo_by_des = {}
    for des, c in m.board.components.items():
        p = m.kb.profile(c)
        if p.role == "regulator":
            ldo_by_des[des] = (p, c)

    for _ in range(25):
        changed = False
        for br in m.branches:
            # 注意：不把跨电源桥接电阻视为“正常供电充能”，否则桥接故障会被掩盖成 VBUS 正常供电
            if br.kind == "diode":
                # 电源路径二极管：阳极端带电则向阴极单向输送
                if br.src_net in energized and not is_ground_net(br.dst_net):
                    nv = max(0.0, energized[br.src_net] - br.drop_v)
                    if nv > energized.get(br.dst_net, 0.0) + 1e-6:
                        energized[br.dst_net] = nv
                        changed = True
            elif br.kind == "charger":
                # TP4056 输入 VCC 电压 >= 4.4V 时向电池网络输出受控充电（~4.2V 恒压上限）
                if br.src_net in energized and energized[br.src_net] >= 4.4 and not is_ground_net(br.dst_net):
                    nv = 4.2 if br.dst_net in m.battery_nets else energized[br.src_net] - br.drop_v
                    if nv > energized.get(br.dst_net, 0.0) + 1e-6:
                        energized[br.dst_net] = nv
                        changed = True
            elif br.kind == "regulator":
                vout = br.dst_net
                if vout in disabled_rails:
                    continue
                if br.src_net not in energized:
                    continue
                vin_v = energized[br.src_net]
                vnom = float(br.props.get("vout_nom") or 3.3)
                # VBUS 欠压导致 LDO 进入线性压差（dropout）区：输出按输入减约 0.4V 跌落（如 3.2V -> 2.8V），
                # 属于欠压状态但仍带电（非未上电悬空轨），不判为跨域倒灌目标。
                if sc.source_kind == "brownout" and vin_v < vnom + 0.4:
                    nv = max(0.0, min(vnom, vin_v - 0.4))
                    if nv > energized.get(vout, 0.0) + 1e-6:
                        energized[vout] = nv
                        changed = True
                    continue
                en_net = br.props.get("en_net") or ""
                if en_net and is_ground_net(en_net):
                    continue
                if en_net and en_net not in energized and en_net != br.src_net:
                    # EN 由独立上拉电阻连接至电源轨的情况，放宽检查；完全悬空的 EN 视为未使能
                    pull_sources = _en_pulled_high_sources(m, en_net)
                    if not (pull_sources & set(energized.keys())):
                        continue
                nv = vnom
                if nv > energized.get(vout, 0.0) + 1e-6:
                    energized[vout] = nv
                    changed = True
        if not changed:
            break
    return energized


def _en_pulled_high_sources(m: PowerGraphModel, en_net: str) -> set:
    out = set()
    for br in m.branches:
        if br.kind == "resistor" and (br.src_net == en_net or br.dst_net == en_net):
            other = br.dst_net if br.src_net == en_net else br.src_net
            if not is_ground_net(other):
                out.add(other)
    return out
