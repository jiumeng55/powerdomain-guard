"""嘉立创EDA .eprj3 / .esch2 原生离线解析器。

实测格式要点（基于嘉立创EDA专业版 v4.1.148 真实工程验证）：
1. .eprj3 清单为 JSON 文件，图页源文件位于 sch/<原理图名>/<图页名>.esch2。
2. 源文件由多个 DOCHEAD 分段组成，段类型包括 SYMBOL / DEVICE / FOOTPRINT / SCH_PAGE；
   图页段引用的符号定义（含 PIN 与 Pin Type 属性）内嵌于同一文件的 SYMBOL 段中。
3. 记录为 JSON 对象流，用 '|' 分隔：
   - 有效记录：{"type":"COMPONENT","ticket":61,"id":"..."}||{...体记录...}|
   - 删除墓碑：{"type":"COMPONENT","ticket":507,"id":"..."}|||（无体记录）
4. 同一 (type, id) 按 ticket 后写覆盖前写（LWW），墓碑表示记录已删除。
5. 导线组 WIRE 的 id 等于内部线段 LINE 记录的 lineGroup；导线网络为挂在该导线 id 上
   key='NET' 的 ATTR 值，网络标签锚点坐标同时参与几何并查集。
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import BoardData, Component, PinInfo


def normalize_pin_type(raw: str) -> str:
    s = (raw or "").strip().upper().replace(" ", "").replace("_", "")
    mapping = {
        "IN": "IN", "INPUT": "IN",
        "OUT": "OUT", "OUTPUT": "OUT",
        "BI": "BI", "BIDIRECTIONAL": "BI", "IO": "BI",
        "OC": "OD", "OD": "OD", "OPENCOLLECTOR": "OD", "OPENDRAIN": "OD",
        "TRI": "TRI", "TRISTATE": "TRI",
        "PASS": "PASS", "PASSIVE": "PASS",
        "PWR": "PWR", "POWER": "PWR",
        "NC": "NC", "NOPIN": "NC",
        "UNDEFINED": "", "NONE": "",
    }
    return mapping.get(s, s)


def _read_line_record(line: str) -> Tuple[Optional[dict], Optional[dict]]:
    line = line.strip()
    if not line.startswith("{"):
        return None, None
    dec = json.JSONDecoder()
    try:
        h, end = dec.raw_decode(line, 0)
    except Exception:
        return None, None
    body = None
    i = line.find("||", end)
    if i != -1:
        rest = line[i + 2:].lstrip("| \t")
        if rest.startswith("{"):
            try:
                body, _ = dec.raw_decode(rest, 0)
            except Exception:
                body = None
    return h, body


class _UnionFind:
    def __init__(self) -> None:
        self.p: Dict[Any, Any] = {}

    def find(self, x: Any) -> Any:
        self.p.setdefault(x, x)
        root = x
        while self.p[root] != root:
            root = self.p[root]
        while x != root:
            nxt = self.p[x]
            self.p[x] = root
            x = nxt
        return root

    def union(self, a: Any, b: Any) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def _pt(x: float, y: float) -> Tuple[float, float]:
    return (round(float(x), 3), round(float(y), 3))


def _point_on_seg(p: Tuple[float, float], x1: float, y1: float, x2: float, y2: float, tol: float = 1e-3) -> bool:
    px, py = p
    cross = (x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)
    if abs(cross) > tol * max(1.0, math.hypot(x2 - x1, y2 - y1)):
        return False
    dot = (px - x1) * (px - x2) + (py - y1) * (py - y2)
    return dot <= tol * max(1.0, (x2 - x1) ** 2 + (y2 - y1) ** 2)


def _transform_pin(px: float, py: float, rotation: float, mirror: bool) -> Tuple[float, float]:
    x = -px if mirror else px
    r = math.radians(rotation or 0.0)
    return (x * math.cos(r) - py * math.sin(r), x * math.sin(r) + py * math.cos(r))


def parse_esch2_sections(path: Path) -> List[dict]:
    """读取 .esch2 文件并完成墓碑过滤与 ticket 覆盖，返回各段的有效记录。"""
    sections_state: Dict[str, dict] = {}
    order: List[str] = []
    cur_uuid: Optional[str] = None
    cur_type: Optional[str] = None
    anon_idx = 0

    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        if not ln.lstrip().startswith("{"):
            continue
        h, body = _read_line_record(ln)
        if h is None:
            continue
        if h.get("type") == "DOCHEAD":
            if isinstance(body, dict):
                cur_uuid = str(body.get("uuid") or f"__anon_{anon_idx}")
                cur_type = body.get("docType")
                anon_idx += 1
                if cur_uuid not in sections_state:
                    sections_state[cur_uuid] = {"docType": cur_type, "records": {}}
                    order.append(cur_uuid)
            continue
        if cur_uuid is None:
            continue
        t, rid = h.get("type"), h.get("id")
        if t is None or rid is None:
            continue
        ticket = h.get("ticket", 0) or 0
        key = (str(t), str(rid))
        recs = sections_state[cur_uuid]["records"]
        prev = recs.get(key)
        if prev is None or ticket >= prev[0]:
            recs[key] = (ticket, body)

    out = []
    for u in order:
        by_t: Dict[str, Dict[str, dict]] = defaultdict(dict)
        for (t, rid), (_tk, b) in sections_state[u]["records"].items():
            if b is not None:
                by_t[t][rid] = b
        out.append({"uuid": u, "docType": sections_state[u]["docType"], "by_t": by_t})
    return out


def _build_symbols(sections: List[dict]) -> Dict[str, dict]:
    symbols: Dict[str, dict] = {}
    for sec in sections:
        if sec["docType"] != "SYMBOL":
            continue
        by_t = sec["by_t"]
        pin_attrs: Dict[str, Dict[str, Any]] = defaultdict(dict)
        for b in by_t.get("ATTR", {}).values():
            pid = b.get("parentId")
            if pid and b.get("key"):
                pin_attrs[str(pid)][str(b.get("key"))] = b.get("value")
        per_part: Dict[str, Dict[str, tuple]] = defaultdict(dict)
        all_pins: Dict[str, tuple] = {}
        for pid, pb in by_t.get("PIN", {}).items():
            pa = pin_attrs.get(pid, {})
            pnum = str(pa.get("Pin Number") if pa.get("Pin Number") is not None else pb.get("pinNumber", ""))
            pname = str(pa.get("Pin Name") if pa.get("Pin Name") is not None else "")
            ptype = normalize_pin_type(str(pa.get("Pin Type") or pb.get("pinType") or ""))
            info = (float(pb.get("x", 0)), float(pb.get("y", 0)), pname, ptype)
            if pnum:
                per_part[str(pb.get("partId") or "")][pnum] = info
                all_pins[pnum] = info
        symbols[sec["uuid"]] = {"per_part": dict(per_part), "all": all_pins}
    return symbols


def parse_esch2(path: Path) -> Dict[str, dict]:
    """解析单个 .esch2 中的图页段，返回 designator -> 原始器件字典（含 pin_objs）。"""
    sections = parse_esch2_sections(Path(path))
    symbols = _build_symbols(sections)
    device_meta: Dict[str, dict] = {}
    for sec in sections:
        if sec["docType"] == "DEVICE" and sec["by_t"].get("META"):
            device_meta[sec["uuid"]] = next(iter(sec["by_t"]["META"].values()))
    merged: Dict[str, dict] = {}

    for sec in sections:
        if sec["docType"] != "SCH_PAGE":
            continue
        by_t = sec["by_t"]
        attrs = by_t.get("ATTR", {})
        comp_attrs: Dict[str, Dict[str, Any]] = defaultdict(dict)
        label_points: List[Tuple[Tuple[float, float], str]] = []
        for b in attrs.values():
            parent, key = b.get("parentId"), b.get("key")
            if parent and key:
                comp_attrs[str(parent)][str(key)] = b.get("value")
            if key == "NET" and b.get("x") is not None and b.get("y") is not None and b.get("value"):
                label_points.append((_pt(b["x"], b["y"]), str(b["value"])))

        wires = by_t.get("WIRE", {})
        lines = by_t.get("LINE", {})
        wire_net: Dict[str, str] = {}
        for wid in wires:
            for b in attrs.values():
                if str(b.get("parentId") or "") == wid and b.get("key") == "NET" and b.get("value"):
                    wire_net[wid] = str(b["value"])

        # 分组：键为线段组 wid，值为 (线段列表, 网络名)
        group_segs: Dict[str, List[Tuple[float, float, float, float]]] = defaultdict(list)
        uf = _UnionFind()
        for lb in lines.values():
            wid = str(lb.get("lineGroup") or "")
            x1, y1, x2, y2 = float(lb["startX"]), float(lb["startY"]), float(lb["endX"]), float(lb["endY"])
            group_segs[wid].append((x1, y1, x2, y2))
            uf.union(_pt(x1, y1), _pt(x2, y2))

        root_nets: Dict[Any, set] = defaultdict(set)
        for wid, net in wire_net.items():
            for x1, y1, x2, y2 in group_segs.get(wid, []):
                root_nets[uf.find(_pt(x1, y1))].add(net)
        for p, net in label_points:
            root_nets[uf.find(p)].add(net)

        def net_of_point(x: float, y: float) -> str:
            p = _pt(x, y)
            nets = set(root_nets.get(uf.find(p), set()))
            if not nets:
                for segs in group_segs.values():
                    for x1, y1, x2, y2 in segs:
                        if _point_on_seg(p, x1, y1, x2, y2):
                            r = uf.find(_pt(x1, y1))
                            nets.update(root_nets.get(r, set()))
                            break
                    if nets:
                        break
            return sorted(nets)[0] if nets else ""

        for cid, cb in by_t.get("COMPONENT", {}).items():
            ca = comp_attrs.get(cid, {})
            # 图纸边框/纯图形图元也使用 COMPONENT 记录（partId 形如 pid...），无 Designator 且无电气引脚，跳过
            if not ca.get("Designator") and str(cb.get("partId") or "").startswith("pid"):
                continue
            des = str(ca.get("Designator") or cb.get("designator") or cid)
            sym_uuid = str(ca.get("Symbol") or cb.get("symbolUuid") or "")
            rx, ry = float(cb.get("x", 0)), float(cb.get("y", 0))
            rot = float(cb.get("rotation", 0) or 0)
            mir = bool(cb.get("isMirror", False))
            sym = symbols.get(sym_uuid, {"per_part": {}, "all": {}})
            part_id = str(cb.get("partId") or "")
            pin_defs = sym["per_part"].get(part_id) or sym["all"]
            pin_objs: Dict[str, PinInfo] = {}
            for pnum, (px, py, pname, ptype) in pin_defs.items():
                dx, dy = _transform_pin(px, py, rot, mir)
                nx, ny = rx + dx, ry + dy
                pin_objs[str(pnum)] = PinInfo(
                    number=str(pnum), name=pname, net=net_of_point(nx, ny),
                    pin_type=ptype, x=nx, y=ny,
                )
            dm = device_meta.get(str(ca.get("Device") or ""), {})
            merged_props = dict(dm.get("attributes") or {})
            for k, v in ca.items():
                if v is not None:
                    merged_props[k] = v
            merged_props["DeviceName"] = dm.get("title") or merged_props.get("DeviceName") or ""
            merged_props["_tags"] = dm.get("tags") or []
            merged[des] = {
                "cid": cid,
                "partId": part_id,
                "symbolUuid": sym_uuid,
                "x": rx,
                "y": ry,
                "rotation": rot,
                "props": merged_props,
                "pin_objs": pin_objs,
            }
    return merged


def _clean_str(v: Any) -> str:
    s = str(v or "")
    return "" if s.startswith("=") else s


def _component_from_props(des: str, props: Dict[str, Any], pins: Dict[str, PinInfo], **kw) -> Component:
    mfr_part = _clean_str(props.get("Manufacturer Part"))
    dev_name = _clean_str(props.get("DeviceName")) or mfr_part or _clean_str(props.get("Device"))
    value = _clean_str(props.get("Value")) or mfr_part or dev_name
    desc = _clean_str(props.get("Description")) or _clean_str(props.get("LCSC Part Name"))
    return Component(
        designator=des,
        primitive_id=str(props.get("Unique ID") or kw.get("primitive_id") or ""),
        name=dev_name or _clean_str(props.get("Name")),
        supplier_part=_clean_str(props.get("Supplier Part")),
        manufacturer_part=mfr_part,
        value=value,
        description=desc,
        x=float(kw.get("x", 0.0)),
        y=float(kw.get("y", 0.0)),
        rotation=float(kw.get("rotation", 0.0) or 0.0),
        pins=pins,
        props=props,
    )


def load_eprj3(project: str | Path) -> BoardData:
    """离线加载 .eprj3 工程（传入 .eprj3 清单文件路径或工程目录）。"""
    p = Path(project)
    if p.is_dir():
        manifests = [f for f in sorted(p.glob("*.eprj3")) if f.is_file()]
        if not manifests:
            raise FileNotFoundError(f"目录下未找到 .eprj3 清单文件: {p}")
        manifest_path = manifests[0]
        project_dir = p
    else:
        manifest_path = p
        project_dir = p.parent

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sch_root = project_dir / "sch"
    sch_files = sorted(sch_root.glob("*/*.esch2")) if sch_root.is_dir() else sorted(project_dir.rglob("*.esch2"))
    if not sch_files:
        raise FileNotFoundError(f"未找到 sch/**/*.esch2 图页源文件: {project_dir}")

    components: Dict[str, Component] = {}
    for f in sch_files:
        for des, raw in parse_esch2(f).items():
            components[des] = _component_from_props(
                des, raw["props"], raw["pin_objs"],
                primitive_id=raw["cid"], x=raw["x"], y=raw["y"], rotation=raw["rotation"],
            )

    return BoardData(
        source="eprj3",
        project_path=str(manifest_path.resolve()).replace("\\", "/"),
        schematic_name=sch_files[0].parent.name if len(sch_files) == 1 else "MultipleSchematics",
        page_name=sch_files[0].stem if len(sch_files) == 1 else sch_files[0].stem,
        project_id=str(manifest.get("owner_uuid") or ""),
        components=components,
    )


def load_from_netlist(netlist: dict, project_path: str = "", pin_types: Optional[dict] = None) -> BoardData:
    """把官方 CLI getNetlistFile 导出的 JSON 网表转换为 BoardData。

    pin_types 以位号（Designator）为一级键：{designator: {pinNumber: pinType}}。
    """
    pin_types = pin_types or {}
    comps: Dict[str, Component] = {}
    for _gkey, entry in (netlist.get("components") or {}).items():
        props = entry.get("props") or {}
        des = str(props.get("Designator") or "")
        if not des:
            continue
        pt_map = pin_types.get(des) or {}
        pins: Dict[str, PinInfo] = {}
        for pnum, pi in (entry.get("pinInfoMap") or {}).items():
            pn = str(pnum)
            ptype = normalize_pin_type(str(pi.get("pinClass") or pt_map.get(pn) or ""))
            pins[pn] = PinInfo(
                number=pn,
                name=str(pi.get("name") or pn),
                net=str(pi.get("net") or ""),
                pin_type=ptype,
            )
        comps[des] = _component_from_props(des, props, pins, primitive_id=str(props.get("Unique ID") or _gkey))
    return BoardData(
        source="cli",
        project_path=project_path,
        components=comps,
        baseline_netlist=netlist,
    )
