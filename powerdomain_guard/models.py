"""核心数据模型（纯标准库，跨平台可序列化为 JSON）。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Set


@dataclass
class PinInfo:
    number: str
    name: str = ""
    net: str = ""                 # 空字符串表示未连接
    pin_type: str = ""            # 归一化后的引脚电气类型: IN / OUT / BI / OD / OC / PWR / TRI / NC / ''
    x: float = 0.0
    y: float = 0.0
    no_connect: bool = False


@dataclass
class Component:
    designator: str
    primitive_id: str = ""
    name: str = ""                # 器件/符号名称
    supplier_part: str = ""       # 立创 C 编号
    manufacturer_part: str = ""   # 制造商型号
    value: str = ""
    description: str = ""
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    pins: Dict[str, PinInfo] = field(default_factory=dict)  # key: pinNumber
    props: Dict[str, Any] = field(default_factory=dict)

    def pin_nets(self, pin_numbers) -> List[str]:
        return [self.pins[str(n)].net for n in pin_numbers if str(n) in self.pins and self.pins[str(n)].net]


@dataclass
class BoardData:
    source: str                   # 'eprj3' 或 'cli'
    project_path: str = ""
    schematic_name: str = ""
    page_name: str = ""
    project_id: str = ""
    components: Dict[str, Component] = field(default_factory=dict)  # key: designator
    baseline_netlist: Optional[dict] = None  # 若由官方 CLI 网表核对时保留的原始结构

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.baseline_netlist is not None:
            # 体积大且无需重复内嵌
            d["baseline_netlist"] = "<present>"
        return d


@dataclass
class Branch:
    """两个网络之间的一条电气支路。direction 为允许电流流动的方向（bidirectional 时双向）。"""

    kind: str                     # resistor / diode / regulator_in_out / charger / switch / esd_diode / logic_high_driver
    src_net: str                  # 电流流出端（二极管阳极、驱动端、稳压器输入）
    dst_net: str                  # 电流流入端（二极管阴极、被驱动网络、稳压器输出）
    bidirectional: bool = False
    resistance_ohm: float = 0.0
    drop_v: float = 0.0           # 压降（二极管 Vf、开关管压降等）
    component: str = ""           # 关联位号（如 R7、U1、D1）
    pin_ref: str = ""             # 关联引脚（如 U3.7）
    rule_tag: str = ""            # esd / pullup / bridge / driver / powerpath
    props: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Scenario:
    id: str
    label_zh: str
    active_sources: Dict[str, float]      # 当前有效激励电压源 {net: 电压(V)}
    source_kind: str = "normal"           # normal / single_rail_off / rail_off / brownout
    target_off_net: str = ""              # 当某电源轨未使能/掉电时对应的网络名
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class FixPlanItem:
    rule: str
    scenario_ids: List[str]
    kind: str                     # retarget_pullup / remove_bridge / isolate_bridge / manual_advice
    target_designator: str = ""
    pin_number: str = ""
    old_net: str = ""
    new_net: str = ""
    other_pin_net: str = ""
    reason_zh: str = ""
    expected_effect_zh: str = ""
    auto_supported: bool = False
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Finding:
    rule: str
    severity: str                 # critical / high / warn
    scenario_id: str
    source_net: str
    target_net: str
    path: List[str]               # 可读路径节点序列: net -> R7 -> net ...
    components: List[str]         # 涉及位号
    estimated_current_ma: float
    explanation_zh: str
    key_component: str = ""       # 触发该问题的核心器件位号（用于验收比对）
    voltage_source: float = 0.0
    total_resistance_ohm: float = 0.0
    voltage_drop_budget_v: float = 0.0
    fix_kind: str = ""
    auto_supported: bool = False
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def to_jsonable(obj: Any) -> Any:
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    if hasattr(obj, "__dataclass_fields__"):
        return asdict(obj)
    if isinstance(obj, (set, frozenset)):
        return sorted(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")
