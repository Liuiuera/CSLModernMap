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

from dataclasses import dataclass
import gzip
import io
import re
import xml.etree.ElementTree as ET
from pathlib import Path


@dataclass
class SegmentType:
    """道路/轨道类型定义（对应 XML SegmentTypes/ST）。

    由车道数据推导（对应 CSLMapView SegmentManager.Init）：
    - highway: ST highway="true"
    - road: 车道含 Car 车辆
    - beautification: 纯步行/自行车道（Pedestrian/Bicycle）
    - rail/tram/metro/monorail/cablecar: 车道 vType 分别含
      Train/Tram/Metro/Monorail/CableCar（对应 WayType 轨道位）
    - width: 车道总宽度（游戏内米），= max(最右lane右缘 - 最左lane左缘, 3)
    """

    name: str = ""
    highway: bool = False
    road: bool = False
    beautification: bool = False
    width: float = 0.0
    # Vehicle + Car 车道数；道路层级以此为第一判据，旧数据缺失时为 0。
    car_lane_count: int = 0
    # 车道交通方向（相对段方向 sn→en）：1=单向 Forward，-1=单向 Backward，0=双向/未知。
    # 由 ST Lanes 的 dir 属性推导（匝道等单向段用）：高速出入口方向判定依赖此值，
    # 否则把"段方向=交通方向"当作假设（mod 匝道/游戏纠正方向时会判定反）。
    lane_dir: int = 0
    rail: bool = False          # 火车铁路（WayType.Rail）
    tram: bool = False          # 有轨电车（WayType.Tram）
    metro: bool = False         # 地铁轨道（WayType.Metro）
    monorail: bool = False      # 单轨（WayType.Monorail）
    cablecar: bool = False      # 缆车（WayType.CableCar）

    @property
    def is_rail(self) -> bool:
        """是否任意轨道类型。"""
        return self.rail or self.tram or self.metro or self.monorail or self.cablecar


def _load_element_tree(path: str) -> ET.Element:
    """从二进制流读取，保留 XML 声明的编码与 gzip 支持。"""
    p = Path(path)
    with (gzip.open(p, "rb") if p.suffix.lower() == ".gz" else p.open("rb")) as stream:
        # Expat 不直接支持旧版东亚多字节编码。只转码明确声明的文本编码。
        header = stream.read(512)
        stream.seek(0)
        declared = re.match(br"""<\?xml\s+[^?]*?encoding\s*=\s*["']([\w.-]+)["']""", header)
        if declared:
            encoding = declared[1].decode("ascii").lower().replace("-", "_")
            if encoding in {"gbk", "gb2312", "gb18030", "big5", "cp936", "cp950",
                            "shift_jis", "cp932", "euc_jp", "euc_kr", "cp949"}:
                with io.TextIOWrapper(stream, encoding=encoding) as text:
                    return ET.parse(text, parser=ET.XMLParser(encoding="utf-8")).getroot()
        return ET.parse(stream).getroot()


def _parse_bool(val: str) -> bool:
    return val.strip().lower() == "true"


def parse_segment_types(root: ET.Element) -> dict[str, SegmentType]:
    """从 XML 车道定义推导输入路段类型。"""
    result = {}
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
    """在应用边界直接将源 XML 解析为标准 CMM 文档。"""
    from .cmm.loader import load_document

    return load_document(path, progress=progress, validate=validate)
