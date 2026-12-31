"""器件电气角色与参数模型库（同时支持离线 tags/属性与官方 CLI 网表属性）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .models import Component, PinInfo

GND_NAMES = {"GND", "AGND", "PGND", "DGND", "VSS", "B_MINUS", "B-", "GNDA", "GNDD", "0V", "EARTH", "PE"}


def is_ground_net(net: str) -> bool:
    if not net:
        return False
    u = net.strip().upper()
    return u in GND_NAMES or u.startswith("GND") or u.startswith("VSS")


def parse_resistance_ohm(*texts: str) -> Optional[float]:
    """解析常见阻值表示：5.1kΩ、0Ω、2K2、4R7、10k、1MΩ、100R 等。"""
    for t in texts:
        if not t:
            continue
        s = str(t).strip()
        if s.startswith("="):
            continue
        # 形式 4R7 / 2K2 / 5R1
        m = re.search(r"(\d+(?:\.\d+)?)\s*([RrKkMm])\s*(\d+)\b", s)
        if m and ("Ω" in s or "ohm" in s.lower() or len(s) <= 12):
            base = float(f"{m.group(1)}.{m.group(3)}")
            mult = m.group(2).upper()
            factor = 1.0 if mult == "R" else (1e3 if mult == "K" else 1e6)
            # 排除 0603 型号编码误判（如 0603WAF...）
            if len(m.group(1)) <= 2:
                return base * factor
        # 形式 5.1kΩ / 0Ω / 100R / 10 kΩ
        m2 = re.search(r"(\d+(?:\.\d+)?)\s*(k|K|M|m)?\s*(Ω|ohm|R|Ω)?", s, re.IGNORECASE if "ohm" in s.lower() else 0)
        if m2:
            token = m2.group(0)
            # 跳过封装/型号纯数字如 0603
            if not m2.group(2) and not m2.group(3) and len(m2.group(1)) >= 3 and s.startswith("0"):
                continue
            val = float(m2.group(1))
            suf = m2.group(2) or ""
            if suf in ("k", "K"):
                val *= 1e3
            elif suf == "M":
                val *= 1e6
            elif suf == "m":
                val *= 1e-3
            # 对 "0603WAF5101T5E" 这类型号不带 Ω/R 的串不做阻值猜测
            if not m2.group(3) and not suf and re.search(r"[A-Za-z]", s):
                continue
            return val
    return None


def parse_cap_voltage(description: str, value: str) -> Optional[float]:
    m = re.search(r"([\d.]+)\s*V\b", (description or "") + " " + (value or ""))
    return float(m.group(1)) if m else None


def _norm_pname(name: str) -> str:
    return (name or "").strip().upper()


@dataclass
class CompProfile:
    role: str                     # resistor / capacitor / inductor / diode / led / charger / regulator / protector / load_ic / usb_connector / battery_connector / connector / other
    kind_label: str = ""
    ohms: Optional[float] = None
    vf: float = 0.0
    vout_nom: Optional[float] = None
    vin_pin: str = ""
    vout_pins: List[str] = field(default_factory=list)
    gnd_pins: List[str] = field(default_factory=list)
    en_pin: str = ""
    bat_pin: str = ""
    vcc_pin: str = ""
    vdd_pins: List[str] = field(default_factory=list)
    signal_pins: List[str] = field(default_factory=list)
    anode_pin: str = ""
    cathode_pin: str = ""
    fb_pin: str = ""
    vref_v: Optional[float] = None


def _find_pins_by_name(comp: Component, pred) -> List[str]:
    out = []
    for pn, p in comp.pins.items():
        nm = _norm_pname(p.name)
        if pred(nm, pn):
            out.append(str(pn))
    return sorted(out)


def _pin_type_norm(p: PinInfo) -> str:
    return (p.pin_type or "").strip().upper()


class DeviceKB:
    def __init__(self) -> None:
        self.cache: Dict[str, CompProfile] = {}

    def profile(self, comp: Component) -> CompProfile:
        key = f"{comp.designator}|{comp.name}|{comp.value}|{comp.supplier_part}"
        if key in self.cache:
            return self.cache[key]
        prof = self._classify(comp)
        self.cache[key] = prof
        return prof

    def _classify(self, comp: Component) -> CompProfile:
        name_u = f"{comp.name} {comp.manufacturer_part}".upper()
        val = comp.value or ""
        desc = comp.description or ""
        tags = set(comp.props.get("_tags") or [])
        des = comp.designator.upper()

        gnd_pins = _find_pins_by_name(comp, lambda nm, pn: nm in GND_NAMES or nm.startswith("GND") or nm.startswith("VSS") or nm in ("GND/ADJ", "ADJ/VSS"))
        vdd_pins = _find_pins_by_name(
            comp,
            lambda nm, pn: nm in ("VCC", "VDD", "AVCC", "VDDIO", "VDD_1", "VDD_2") or nm.startswith("VCC/") or nm.startswith("VDD/"),
        )

        # 电阻（排除其它误含阻值字符串的型号）
        ohms = parse_resistance_ohm(val, desc.split(";")[1] if "阻值:" in desc else "", comp.name)
        if ("电阻" in str(tags) or "RESISTOR" in name_u or (des.startswith("R") and ohms is not None and "电容" not in desc)) and ohms is not None:
            return CompProfile(role="resistor", kind_label="电阻", ohms=ohms)

        # 电容 / 电感
        if "电容" in str(tags) or (des.startswith("C") and any(u in val for u in ("uF", "nF", "pF", "μF"))):
            return CompProfile(role="capacitor", kind_label="电容")
        if "电感" in str(tags) or (des.startswith("L") and "电感" in desc):
            return CompProfile(role="inductor", kind_label="电感")

        # USB 连接器
        is_usb = "USB" in str(tags) or "TYPE-C" in name_u or "USB" in name_u or any("VBUS" in _norm_pname(p.name) for p in comp.pins.values())
        if is_usb and ("连接器" in str(tags) or "TYPE-C" in name_u or "USB" in name_u):
            return CompProfile(role="usb_connector", kind_label="USB 连接器")

        # 电池/电源 2 针连接器（PH2.0 等）
        if "连接器" in str(tags) or "PH2.0" in name_u or "CONN" in name_u or "排针" in desc:
            return CompProfile(role="battery_connector", kind_label="电源连接器")

        # 充电芯片 TP4056 系列
        if "4056" in name_u or "充电" in str(tags) and "电池管理" in str(tags):
            bat_pins = _find_pins_by_name(comp, lambda nm, pn: nm == "BAT")
            vcc_pins = _find_pins_by_name(comp, lambda nm, pn: nm == "VCC")
            return CompProfile(
                role="charger", kind_label="锂电池充电芯片",
                bat_pin=bat_pins[0] if bat_pins else "",
                vcc_pin=vcc_pins[0] if vcc_pins else "",
            )

        # 电池保护 IC（XB7608 系列）
        if "7608" in name_u:
            return CompProfile(role="protector", kind_label="电池保护芯片", vdd_pins=vdd_pins, gnd_pins=gnd_pins)

        # 机械/拨动电源开关（注意 Source API 放置时位号前缀可能为 U）
        if "开关" in str(tags) or "SS12D" in name_u or "SS-12D" in name_u or "SS-22D" in name_u:
            return CompProfile(role="switch", kind_label="电源开关")

        # 非同步 Boost 升压变换器（MT3608 / SX1308 等，典型引脚 SW/GND/FB/EN/IN）
        boost_in = _find_pins_by_name(comp, lambda nm, pn: nm in ("IN", "VIN"))
        boost_sw = _find_pins_by_name(comp, lambda nm, pn: nm == "SW")
        boost_fb = _find_pins_by_name(comp, lambda nm, pn: nm == "FB")
        boost_en = _find_pins_by_name(comp, lambda nm, pn: nm in ("EN", "CE", "SHDN", "ENABLE"))
        is_boost = bool(boost_sw and boost_fb and boost_in) and (
            "3608" in name_u or "1308" in name_u or "升压" in desc or "BOOST" in name_u or "升压" in str(tags)
        )
        if is_boost:
            return CompProfile(
                role="boost_converter", kind_label="升压变换器(Boost)",
                vin_pin=boost_in[0], en_pin=boost_en[0] if boost_en else "",
                fb_pin=boost_fb[0], vref_v=0.6, gnd_pins=gnd_pins,
            )

        # LDO / 线性稳压器
        is_ldo = "线性稳压器" in str(tags) or "LDO" in name_u or (
            "VIN" in [_norm_pname(p.name) for p in comp.pins.values()] and
            any("VOUT" in _norm_pname(p.name) for p in comp.pins.values())
        )
        if is_ldo:
            vin_p = _find_pins_by_name(comp, lambda nm, pn: nm == "VIN" or nm == "VDD_IN")
            vout_p = _find_pins_by_name(comp, lambda nm, pn: "VOUT" in nm)
            en_p = _find_pins_by_name(comp, lambda nm, pn: nm in ("EN", "CE", "SHDN", "ENABLE"))
            vout_nom = None
            m = re.search(r"输出电压[:：]\s*([\d.]+)\s*V", desc)
            if m:
                vout_nom = float(m.group(1))
            else:
                m2 = re.search(r"C(\d{2})\b", name_u)
                if m2 and m2.group(1).startswith("33"):
                    vout_nom = 3.3
                elif "3V3" in name_u:
                    vout_nom = 3.3
            return CompProfile(
                role="regulator", kind_label="稳压器(LDO/DC-DC)", vout_nom=vout_nom,
                vin_pin=vin_p[0] if vin_p else "", vout_pins=vout_p, gnd_pins=gnd_pins,
                en_pin=en_p[0] if en_p else "",
            )

        # 二极管 / 肖特基 / LED（引脚名 A/K 或 +/-）
        a_pins = _find_pins_by_name(comp, lambda nm, pn: nm in ("A", "ANODE", "+"))
        k_pins = _find_pins_by_name(comp, lambda nm, pn: nm in ("K", "CATHODE", "-"))
        if len(comp.pins) == 2 and a_pins and k_pins:
            if "LED" in name_u or "发光" in desc or "LED" in str(tags) or des.startswith("LED"):
                return CompProfile(role="led", kind_label="LED", vf=2.0, anode_pin=a_pins[0], cathode_pin=k_pins[0])
            vf = 0.4 if ("SS14" in name_u or "5819" in name_u or "肖特基" in desc or "肖特基" in str(tags)) else 0.7
            return CompProfile(role="diode", kind_label="二极管/肖特基", vf=vf, anode_pin=a_pins[0], cathode_pin=k_pins[0])

        # 负载 IC：电源芯片/充电/保护之外的集成电路（MCU、EEPROM、USB 串口、逻辑等）
        has_ic_pin = len(comp.pins) >= 4 and (vdd_pins or gnd_pins or des.startswith("U") or des.startswith("IC"))
        if has_ic_pin and ("连接器" not in str(tags)):
            # 信号脚：排除电源、地和明确 NC 脚
            sig_pins = []
            for pn, p in comp.pins.items():
                nm = _norm_pname(p.name)
                if pn in gnd_pins or pn in vdd_pins:
                    continue
                if nm in ("NC", "NC.", "N.C.") or p.no_connect:
                    continue
                sig_pins.append(str(pn))
            return CompProfile(
                role="load_ic", kind_label="负载集成电路",
                vdd_pins=vdd_pins, gnd_pins=gnd_pins, signal_pins=sig_pins,
            )

        return CompProfile(role="other", kind_label="其它", gnd_pins=gnd_pins, vdd_pins=vdd_pins)
