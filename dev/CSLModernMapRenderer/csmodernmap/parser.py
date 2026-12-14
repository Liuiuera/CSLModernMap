"""CSLMap XML 解析器。

输入：CSLMapView 导出的 .mmap（XML 格式），支持 .gz 压缩。
道路类型和标准文档由 cmm.loader 直接解析，本模块提供 XML 读取和通用字段解析。

XML 结构（版本 4.1）：
    CSLExportXML
    ├── City / Generated / SeaLevel          # 元数据
    ├── Nodes / Node(id, elev, ug, og, srv, subsrv, dist)
    │       └── Pos(x, y, z)
    ├── Segments / Seg(id, sn, en, icls, width)
    │       ├── Name
    │       └── Points / P(x, y, z)
    ├── Terrains / Ter                        # text 为 key:value 编码
    ├── Buildings / Buil(id, name, srv, subsrv, icls)
    │       └── Points / P(x, y, z)
    ├── Districts / Dist(id, name) / P(x, y, z)
    ├── Parks / Park(id, name) / P(x, y, z) + type
    ├── Transports / Trans(id, name, type)
    │       ├── color(a, r, g, b)
    │       └── Stops / Stop(node)
    ├── Forests / Forest                       # text 为数字编码
    └── SegmentTypes / ST(name, highway)       # 道路类别定义
"""
from __future__ import annotations

import gzip
import xml.etree.ElementTree as ET
from pathlib import Path

from lxml import etree as LET

from .data import Point

# 地形文本节点可超过默认大小限制。
_LXML_PARSER = LET.XMLParser(huge_tree=True)

from .data import MapData, Point, SegmentType


def _load_element_tree(path: str) -> ET.Element:
    """读取 .mmap 或 .mmap.gz 文件，返回根元素。

    使用必需依赖 lxml，保留大文本节点与 gzip 支持。
    """
    p = Path(path)
    if p.suffix.lower() == ".gz":
        with gzip.open(p, "rb") as f:
            return LET.parse(f, parser=_LXML_PARSER).getroot()
    return LET.parse(str(p), parser=_LXML_PARSER).getroot()


def _parse_pos(elem: ET.Element) -> Point:
    return Point(
        x=float(elem.get("x", 0)),
        y=float(elem.get("y", 0)),
        z=float(elem.get("z", 0)),
    )


def _parse_points(parent: ET.Element) -> list:
    """解析父元素下的所有坐标点（P 元素）。"""
    points = []
    for pe in parent.findall("P"):
        points.append(_parse_pos(pe))
    return points


def _parse_bool(val: str) -> bool:
    return val.strip().lower() == "true"


def parse_segment_types(root: ET.Element, mapdata: MapData | None = None) -> dict[str, SegmentType] | None:
    """读取道路类型。旧调用写入 MapData，CMM 加载器直接使用返回的字典。"""
    result = {} if mapdata is None else mapdata.segment_types
    for st in root.iterfind("SegmentTypes/ST"):
        vehicles = set()
        directions = set()
        pedestrian = False
        car_lanes = 0
        left, right = float("inf"), float("-inf")
        for lane in st.iterfind("Lanes/Lane"):
            try:
                pos = float(lane.get("pos", 0))
                width = float(lane.get("width", 0))
            except ValueError:
                continue
            left = min(left, pos - width / 2)
            right = max(right, pos + width / 2)
            kind = lane.get("type", "").strip()
            if kind == "Pedestrian":
                pedestrian = True
            elif kind == "Vehicle":
                types = [item.strip() for item in lane.get("vType", "").split(",")]
                vehicles.update(types)
                car_lanes += types.count("Car")
                if "Car" in types or "Train" in types:
                    directions.add(lane.get("dir", "").strip())
        if vehicles & {"Blimp", "Ferry"}:
            continue
        name = st.get("name", "")
        info = SegmentType(
            name=name,
            highway=_parse_bool(st.get("highway", "")),
            road=bool(vehicles & {"Car", "Plane"}),
            width=max(int(right - left), 3) if right > left else 0.0,
            car_lane_count=car_lanes,
            lane_dir=int("Forward" in directions) - int("Backward" in directions),
            rail="Train" in vehicles,
            tram="Tram" in vehicles,
            metro="Metro" in vehicles,
            monorail="Monorail" in vehicles,
            cablecar="CableCar" in vehicles,
        )
        if not (info.road or info.highway or info.is_rail):
            info.beautification = pedestrian or "Bicycle" in vehicles
        result[name] = info
    if mapdata is None:
        return result


def _parse_zone_grid(text: str):
    """解析区划/功能区网格文本，返回 (by_id, cell)。

    格式：'cell=96;x,z,id;x,z,id;...'，每项为一个采样格点
    （世界坐标 x,z + 实体 id）。'cell=' 头的网格单元大小（米）
    返回给调用方；旧格式无头时 cell 为 0（渲染端回退推断）。
    """
    cell = 0.0
    if not text:
        return {}, cell
    parts = [p for p in text.split(";") if p]
    if not parts:
        return {}, cell
    if parts[0].startswith("cell="):
        try:
            cell = float(parts[0][5:])
        except ValueError:
            pass
        parts = parts[1:]
    by_id: dict[int, list] = {}
    for token in parts:
        seg = token.split(",")
        if len(seg) != 3:
            continue
        try:
            x, z, eid = float(seg[0]), float(seg[1]), int(seg[2])
        except ValueError:
            continue
        by_id.setdefault(eid, []).append((x, z))
    return by_id, cell


# 地形网格边长（反编译 CSLMapView 确认：TerrainBuilder.Size = 1081）
TERRAIN_SIZE = 1081


def parse_document(path: str, progress=None, *, validate: bool = True):
    """在应用边界直接将源 XML 解析为标准 CMM 文档，不经过旧版 MapData 往返转换。"""
    from .cmm.loader import load_document

    return load_document(path, progress=progress, validate=validate)
