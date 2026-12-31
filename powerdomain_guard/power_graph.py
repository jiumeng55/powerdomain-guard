"""由 BoardData 构建电源域支路图（Branch 列表）与电源轨/源节点信息。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set

from .device_kb import DeviceKB, is_ground_net
from .models import BoardData, Branch, Component


@dataclass
class PowerGraphModel:
    board: BoardData
    kb: DeviceKB
    branches: List[Branch] = field(default_factory=list)
    usb_vbus_nets: List[str] = field(default_factory=list)       # USB VBUS 电源轨网络（5.0V）
    battery_nets: List[str] = field(default_factory=list)        # 电池正极节点网络（如 BAT+、VBAT）
    battery_neg_nets: List[str] = field(default_factory=list)    # 电池负极网络（如 B_MINUS）
    load_rail_nets: List[str] = field(default_factory=list)      # 负载 IC 供电电源轨网络（VCC/VDD 所接网络）
    load_ic_info: Dict[str, dict] = field(default_factory=dict)  # designator -> {vdd_nets, signal_nets}
    rail_nominal_v: Dict[str, float] = field(default_factory=dict)
    regulator_by_vout: Dict[str, str] = field(default_factory=dict)  # vout_net -> 稳压器位号
    boost_by_vout: Dict[str, dict] = field(default_factory=dict)     # vout_net -> {component, vin_net, en_net, vout_nom, vout_source}
    signal_nets_all: List[str] = field(default_factory=list)
    net_to_designators: Dict[str, List[str]] = field(default_factory=dict)

    def comp_by_role(self, role: str) -> List[str]:
        return [des for des, info in self.load_ic_info.items() if info.get("role") == role]


def build_power_graph(board: BoardData, kb: DeviceKB | None = None) -> PowerGraphModel:
    kb = kb or DeviceKB()
    m = PowerGraphModel(board=board, kb=kb)
    profs = {des: kb.profile(c) for des, c in board.components.items()}

    # 1. 收集源网络与负载轨网络
    for des, c in board.components.items():
        p = profs[des]
        for pn, pin in c.pins.items():
            if not pin.net:
                continue
            m.net_to_designators.setdefault(pin.net, []).append(des)

        if p.role == "usb_connector":
            for pin in c.pins.values():
                if pin.net and "VBUS" in (pin.name or "").upper():
                    if pin.net not in m.usb_vbus_nets:
                        m.usb_vbus_nets.append(pin.net)
                    m.rail_nominal_v[pin.net] = 5.0

        if p.role == "battery_connector":
            # 电池连接器非 USB 电源口：pin '1' 为正极（优先非地 pin 作为正极），其余为负极/回流
            non_gnd_pins = [(pn, pin.net) for pn, pin in sorted(c.pins.items()) if pin.net and not is_ground_net(pin.net)]
            if non_gnd_pins:
                # 若包含 pin '1' 优先 pin '1'
                p1_net = c.pins.get("1").net if c.pins.get("1") and c.pins["1"].net else non_gnd_pins[0][1]
                if p1_net not in m.battery_nets:
                    m.battery_nets.append(p1_net)
                m.rail_nominal_v.setdefault(p1_net, 3.7)
            for _pn, net in non_gnd_pins:
                if net != p1_net and net not in m.battery_neg_nets:
                    m.battery_neg_nets.append(net)

        if p.role == "regulator" and p.vout_nom:
            for pn in p.vout_pins:
                net = c.pins[pn].net if pn in c.pins else ""
                if net:
                    m.rail_nominal_v[net] = p.vout_nom
                    m.regulator_by_vout[net] = des

        if p.role == "boost_converter":
            vin_net = c.pins[p.vin_pin].net if p.vin_pin in c.pins else ""
            en_net = c.pins[p.en_pin].net if p.en_pin and p.en_pin in c.pins else ""
            fb_net = c.pins[p.fb_pin].net if p.fb_pin in c.pins else ""
            r_top, top_net, r_bot = _find_fb_divider(board, kb, fb_net)
            vout_net = top_net if top_net and not is_ground_net(top_net) else ""
            vout_nom = None
            vout_source = ""
            if vout_net and r_top and r_bot and p.vref_v is not None:
                vout_nom = round(p.vref_v * (1.0 + r_top / r_bot), 3)
                vout_source = "fb_divider"
            elif vout_net:
                vout_nom = _infer_rail_voltage(vout_net, c)
                vout_source = "net_name_fallback"
            if vout_net and vout_nom:
                m.rail_nominal_v[vout_net] = vout_nom
                m.regulator_by_vout[vout_net] = des
                m.boost_by_vout[vout_net] = {
                    "component": des, "vin_net": vin_net, "en_net": en_net,
                    "vout_nom": vout_nom, "vout_source": vout_source,
                    "r_fb_top_ohm": r_top, "r_fb_bot_ohm": r_bot, "vref_v": p.vref_v,
                }
                if vout_net not in m.load_rail_nets:
                    m.load_rail_nets.append(vout_net)

        if p.role == "load_ic":
            vdd_nets = sorted({c.pins[pn].net for pn in p.vdd_pins if pn in c.pins and c.pins[pn].net})
            signal_nets = sorted({c.pins[pn].net for pn in p.signal_pins if pn in c.pins and c.pins[pn].net and not is_ground_net(c.pins[pn].net)})
            m.load_ic_info[des] = {"vdd_nets": vdd_nets, "signal_nets": signal_nets, "role": _sub_role(c)}
            for net in vdd_nets:
                if net not in m.load_rail_nets:
                    m.load_rail_nets.append(net)
                m.rail_nominal_v.setdefault(net, _infer_rail_voltage(net, c))

    # 2. 构建电气支路
    for des, c in board.components.items():
        p = profs[des]

        if p.role == "resistor":
            ohm = p.ohms if p.ohms is not None else 10000.0
            pins_sorted = [pn for pn in sorted(c.pins.keys()) if c.pins[pn].net][:2]
            if len(pins_sorted) == 2:
                net_a = c.pins[pins_sorted[0]].net
                net_b = c.pins[pins_sorted[1]].net
                if net_a != net_b:
                    m.branches.append(Branch(
                        kind="resistor", src_net=net_a, dst_net=net_b, bidirectional=True,
                        resistance_ohm=ohm, drop_v=0.0, component=des,
                        props={"pin_a": pins_sorted[0], "pin_b": pins_sorted[1], "value": c.value, "ohm": ohm},
                    ))

        elif p.role in ("diode", "led"):
            an = c.pins[p.anode_pin].net if p.anode_pin in c.pins else ""
            ca = c.pins[p.cathode_pin].net if p.cathode_pin in c.pins else ""
            if an and ca and an != ca:
                m.branches.append(Branch(
                    kind="diode", src_net=an, dst_net=ca, bidirectional=False,
                    resistance_ohm=1.0, drop_v=p.vf, component=des,
                    props={"kind_label": p.kind_label},
                ))

        elif p.role in ("inductor", "switch"):
            nets = list(dict.fromkeys(
                c.pins[pn].net for pn in sorted(c.pins.keys())
                if c.pins[pn].net and not is_ground_net(c.pins[pn].net)
            ))
            if len(nets) >= 2 and nets[0] != nets[1]:
                m.branches.append(Branch(
                    kind=p.role, src_net=nets[0], dst_net=nets[1],
                    bidirectional=True, resistance_ohm=0.2, drop_v=0.0, component=des,
                    props={"value": c.value, "role": p.role},
                ))

        elif p.role == "charger":
            vin_net = c.pins[p.vcc_pin].net if p.vcc_pin in c.pins else ""
            bat_net = c.pins[p.bat_pin].net if p.bat_pin in c.pins else ""
            if vin_net and bat_net and vin_net != bat_net:
                # TP4056 充电方向：VCC -> BAT；反向由充电芯片内部阻断（datasheet BAT 静态漏电 µA 级）
                m.branches.append(Branch(
                    kind="charger", src_net=vin_net, dst_net=bat_net, bidirectional=False,
                    resistance_ohm=0.5, drop_v=0.05, component=des,
                    rule_tag="charger", props={"reverse_blocking": True, "note": "TP4056 VBUS 掉电时阻断 BAT 回流，仅 µA 级静态电流"},
                ))

        elif p.role == "regulator":
            vin_net = c.pins[p.vin_pin].net if p.vin_pin in c.pins else ""
            en_net = c.pins[p.en_pin].net if p.en_pin and p.en_pin in c.pins else ""
            for pn in p.vout_pins:
                vout_net = c.pins[pn].net if pn in c.pins else ""
                if vin_net and vout_net and vin_net != vout_net:
                    m.branches.append(Branch(
                        kind="regulator", src_net=vin_net, dst_net=vout_net, bidirectional=False,
                        resistance_ohm=1.5, drop_v=0.2, component=des, rule_tag="ldo",
                        props={
                            "vout_nom": p.vout_nom, "en_net": en_net, "en_pin": p.en_pin,
                            "pin_number": pn, "reverse_limited": True,
                        },
                    ))

        elif p.role == "load_ic":
            info = m.load_ic_info[des]
            vdd_nets = info["vdd_nets"]
            # 对每个供电轨（多 VCC 时逐轨）建模 IO ESD 上二极管：信号网络(阳极) -> IC 电源轨(阴极)
            for vdd_net in vdd_nets:
                for pn in p.signal_pins:
                    pin = c.pins.get(pn)
                    if not pin or not pin.net or is_ground_net(pin.net):
                        continue
                    m.branches.append(Branch(
                        kind="esd_diode", src_net=pin.net, dst_net=vdd_net, bidirectional=False,
                        resistance_ohm=5.0, drop_v=0.6, component=des, pin_ref=f"{des}.{pn}", rule_tag="esd",
                        props={"ic_designator": des, "pin_number": pn, "pin_name": pin.name, "pin_type": pin.pin_type},
                    ))

            # 推挽/高电平驱动源建模：仅对明确输出功能脚（TXD/OUT/TX）或 Pin Type 为 OUT 的脚，且非 I²C/OD 开漏脚
            for pn in p.signal_pins:
                pin = c.pins.get(pn)
                if not pin or not pin.net or is_ground_net(pin.net):
                    continue
                nm = (pin.name or "").upper()
                pt = (pin.pin_type or "").upper()
                is_open_drain = pt in ("OD", "OC") or any(k in nm for k in ("SDA", "SCL", "OPEN", "OD_"))
                is_pushpull_pin = pt == "OUT" or nm.startswith(("TXD", "TX", "OUT")) or nm in ("Y", "DO", "SO", "MOSI", "MISO")
                # 电源轨 > 信号驱动的模型：源 IC 供电网络 -> 引脚网络
                if is_pushpull_pin and not is_open_drain and vdd_nets:
                    src_rail = vdd_nets[0]
                    if src_rail != pin.net:
                        m.branches.append(Branch(
                            kind="logic_high_driver", src_net=src_rail, dst_net=pin.net, bidirectional=False,
                            resistance_ohm=30.0, drop_v=0.1, component=des, pin_ref=f"{des}.{pn}", rule_tag="driver",
                            props={"ic_designator": des, "pin_number": pn, "pin_name": pin.name, "driver": "pushpull"},
                        ))

    # 标记上拉电阻：一端在电源轨（USB VBUS、稳压器 VOUT 或电池正极轨），另一端连接负载 IC 信号网络
    rail_candidates = set(m.usb_vbus_nets) | set(m.rail_nominal_v.keys())
    signal_net_set = {s for info in m.load_ic_info.values() for s in info["signal_nets"]}
    for br in m.branches:
        if br.kind != "resistor":
            continue
        a, b = br.src_net, br.dst_net
        if a in rail_candidates and b in signal_net_set:
            br.props["is_pullup"] = True
            br.props["rail_side_net"] = a
            br.props["signal_net"] = b
        elif b in rail_candidates and a in signal_net_set:
            br.props["is_pullup"] = True
            br.props["rail_side_net"] = b
            br.props["signal_net"] = a
        if br.props.get("is_pullup"):
            comp = board.components[br.component]
            sig_pin_num = next((pn for pn, pi in comp.pins.items() if pi.net == br.props["signal_net"]), "")
            rail_pin_num = next((pn for pn, pi in comp.pins.items() if pi.net == br.props["rail_side_net"]), "")
            br.props["signal_pin_number"] = sig_pin_num
            br.props["rail_pin_number"] = rail_pin_num
            # 跨电源轨低阻桥接标记（两端都是非地电源轨且阻值很小）
        if a in rail_candidates and b in rail_candidates and (br.resistance_ohm or 0) <= 10.0 and a != b:
            br.props["is_power_bridge"] = True

    m.signal_nets_all = sorted(signal_net_set)
    m.load_rail_nets.sort()
    m.usb_vbus_nets.sort()
    m.battery_nets.sort()
    return m


def _find_fb_divider(board: BoardData, kb: DeviceKB, fb_net: str):
    """从 FB 网络上的电阻网络中找出上拉采样电阻 R_top 与下拉到地电阻 R_bot。"""
    r_top = r_bot = top_net = None
    if not fb_net:
        return None, None, None
    for des, c in board.components.items():
        p = kb.profile(c)
        if p.role != "resistor" or not p.ohms:
            continue
        nets = [pi.net for pi in c.pins.values() if pi.net]
        if fb_net not in nets or len(nets) < 2:
            continue
        other = nets[1] if nets[0] == fb_net else nets[0]
        if is_ground_net(other):
            r_bot = p.ohms
        elif r_top is None:
            r_top, top_net = p.ohms, other
    return r_top, top_net, r_bot


def _sub_role(comp: Component) -> str:
    nm = (comp.name or "").upper()
    desc = comp.description or ""
    if "ATTINY" in nm or "STM32" in nm or "CH32" in nm or "STC8" in nm or "MCU" in nm or "单片机" in str(comp.props.get("_tags") or []) or "单片机" in desc or "CPU内核" in desc:
        return "mcu"
    return "peripheral_ic"


def _infer_rail_voltage(net: str, comp: Component) -> float:
    u = net.upper()
    if "3V3" in u or "3V" in u or "3.3" in u:
        return 3.3
    if "5V" in u or "5.0" in u:
        return 5.0
    if "1V8" in u or "1.8" in u:
        return 1.8
    return 3.3
