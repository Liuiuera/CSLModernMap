"""从 CMM 文件或旧版 CSLMap XML 直接读取 MapDocument。"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Mapping, NamedTuple
import gzip
import json
import re
import zlib
from xml.etree.ElementTree import ParseError

import numpy as np

from .. import __version__
from ..parser import (
    SegmentType,
    TERRAIN_SIZE,
    _load_element_tree,
    _parse_bool,
    _parse_zone_grid,
    parse_segment_types,
)
from ..road_hierarchy import classify_segment, segment_physical_width
from .model import (
    Building,
    DisplayName,
    District,
    Forest,
    GeomKind,
    Grid,
    LaneSummary,
    MapDocument,
    MapIssue,
    Metadata,
    NetworkKind,
    NetworkNode,
    NetworkSegment,
    Origin,
    Polygon,
    Polyline,
    ProceduralObject,
    RoadLevel,
    Route,
    SegmentMode,
    Stop,
    TransitKind,
    normalize_transit_kind,
    Terrain,
    TransitLine,
    Vec2,
    Vec3,
)
from .map_v41_common import (
    AdapterCapabilities,
    _building_role,
    _display_name,
    _network_kind,
    _stop_kind,
    _zone_kind,
)
from ..i18n import tr
from .file_format import MapFileError, check_cslmap
from .read_recovery import ReadRecovery


CMM_FILE_SUFFIXES = (".cmm", ".cmm.gz", ".json")

# 二代的辅助对象会作为子建筑导出。只匹配原始预制体名，保留实体停机坪。
_CS2_BUILDING_BLACKLIST = (
    "Airport01 Services",
    "BusDepot01 Electric Bus Maintenance",
    "CoalPowerPlant01 Advanced Furnace",
    "CoalPowerPlant01 Exhaust Filter",
    "Crematorium01 Refrigerator Expansion",
    "GasPowerPlant01 Advanced Furnace",
    "GasPowerPlant01 Exhaust Filter",
    "GeothermalPowerPlant01 Binary Cycle Power Station",
    "GroundwaterPumpingStation01 Advanced Filtering System",
    "Helipad Airspace - Small",
    "Helipad Airspace - Medium",
    "Helipad Airspace - Large",
    "Hospital01 Trauma Center",
    "Landfill01 Waste Recycling Unit",
    "Pack7-BusDepot01_Ext01",
    "Pack7-TramStation02_Ext01",
    "ParkingHall01 Car Wash",
    "PostSortingFacility01 Automated Sorting",
    "RadioMast01 Bandwidth Increase",
    "ServerFarm01 Fiber Optic Cable",
    "ServerFarm01 Server Upgrade",
    "SewageOutlet01 Chemical Purification",
    "TaxiDepot01 Dispatch Center",
    "TaxiDepot01 Electric Taxis",
    "TechnicalUniversity01 Workshop Upgrade",
    "TrainStation01 Subway Interface",
    "WindTurbine01 Advanced Rotor System",
)


class _SegmentRaw(NamedTuple):
    name: str
    icls: str
    width: float


def _read_metadata(root) -> tuple[str, str, float]:
    try:
        sea_level = float(root.findtext("SeaLevel", "0"))
    except ValueError:
        sea_level = 0.0
    return root.findtext("City", "").strip(), root.findtext("Generated", "").strip(), sea_level


def _position(elem) -> Vec3:
    return Vec3(elem.get("x", 0), elem.get("y", 0), elem.get("z", 0))


def _read_nodes(root, recovery=None) -> tuple[list[NetworkNode], dict[int, NetworkNode]]:
    """直接构造 NetworkNode，并记录节点级地上/地下模式用于路段判定。"""
    recovery = recovery or ReadRecovery()
    nodes: list[NetworkNode] = []
    for record_index, ne in enumerate(root.iterfind("Nodes/Node")):
        with recovery.record("node", ne.get("id"), f"node[{record_index}]"):
            node_id = int(ne.get("id", 0))
            pe = ne.find("Pos")
            ug = _parse_bool(ne.get("ug", "false"))
            og = _parse_bool(ne.get("og", "false"))
            mode = SegmentMode.TUNNEL if ug else (SegmentMode.GROUND if og else SegmentMode.ELEVATED)
            subsrv = ne.get("subsrv", "")
            nodes.append(NetworkNode(
                id=node_id,
                pos=_position(pe) if pe is not None else Vec3(0, 0, 0),
                mode_hint=mode,
                station_service=(_stop_kind(subsrv) if subsrv else None),
                source_raw=subsrv,
            ))
    return nodes, {node.id: node for node in nodes}


def _read_segments(
    root,
    segment_types: Mapping[str, SegmentType],
    nodes: Mapping[int, NetworkNode],
    recovery: ReadRecovery,
) -> list[NetworkSegment]:
    networks = []
    for record_index, se in enumerate(root.iterfind("Segments/Seg")):
        with recovery.record("network", se.get("id"), f"network[{record_index}]"):
            start = int(se.get("sn", 0))
            end = int(se.get("en", 0))
            raw = _SegmentRaw(se.findtext("Name", "").strip(), se.get("icls", ""), float(se.get("width", 0)))
            custom_name = se.findtext("CustomName", "").strip() or se.get("CustomName", se.get("customName", ""))
            seg_type = segment_types.get(raw.name) or segment_types.get(raw.icls)
            kind, transit_for = _network_kind(raw, seg_type)
            ends = [nodes[key] for key in (start, end) if key in nodes]
            points = tuple(_position(p) for p in se.iterfind("Points/P"))
            modes = {node.mode_hint for node in ends}
            mode = (SegmentMode.TUNNEL if SegmentMode.TUNNEL in modes else
                    SegmentMode.ELEVATED if SegmentMode.ELEVATED in modes else SegmentMode.GROUND)
            level = None
            if kind in (NetworkKind.ROAD, NetworkKind.BEAUTIFICATION):
                legacy_level = classify_segment(raw, seg_type)
                # QUAY 仅用于渲染显示；CMM 保持 BEAUTIFICATION，加载场景时再从源数据派生。
                level = (RoadLevel.BEAUTIFICATION
                         if legacy_level.value == "quay"
                         else RoadLevel[legacy_level.name])
            networks.append(NetworkSegment(
                id=int(se.get("id", 0)),
                kind=kind,
                start_id=start,
                end_id=end,
                geometry=Polyline(points or tuple(node.pos for node in ends)),
                mode=mode,
                width=segment_physical_width(raw, seg_type),
                level=level,
                lane_summary=(None if seg_type is None else LaneSummary(
                    seg_type.car_lane_count, seg_type.lane_dir)),
                transit_for=transit_for,
                path_segment_ids=([int(sg.text) for sg in se.iterfind("Path/Segs/Sg") if sg.text]
                                  if kind is NetworkKind.STOP_LINE else []),
                platform="platform" in raw.name.casefold(),
                name=raw.name,
                display_name=custom_name,
                game_name=se.findtext("GameName") or se.get("game_name", ""),
                source_raw=raw.name,
            ))
    return networks


def _read_buildings(root, recovery: ReadRecovery) -> list[Building]:
    buildings: list[Building] = []
    child_by_parent: dict[int, list[int]] = {}
    for record_index, be in enumerate(root.iterfind("Buildings/Buil")):
        with recovery.record("building", be.get("id"), f"building[{record_index}]"):
            building_id = int(be.get("id", 0))
            service = be.get("srv", "")
            sub_service = be.get("subsrv", "")
            icls = be.get("icls", "")
            parent_raw = be.get("prntb", be.get("ParentBuildingId", be.get("parentbld", "")))
            child_raw = be.get("subb", be.get("SubBuildingId", be.get("subbld", "")))
            parent_id = _as_int(parent_raw) or None
            child_id = _as_int(child_raw) or None
            custom_name = be.get("myname", "")
            game_name = be.get("displayname", "")
            buildings.append(Building(
                id=building_id,
                name=be.get("name", ""),
                display_name=DisplayName(
                    custom_name or game_name,
                    "custom" if custom_name else "game" if game_name else "empty"),
                role=_building_role(service, sub_service, icls),
                footprint=Polygon(tuple(Vec2(p.get("x", 0), p.get("z", 0)) for p in be.iterfind("Points/P"))),
                parent_id=parent_id,
                child_ids=[],
                source_raw=" ".join(item for item in (service, sub_service, icls) if item),
                service=service,
                sub_service=sub_service,
                icls=icls,
                area_id=(-(int(be.get("park_id")) + 1) if be.get("park_id") not in (None, "0") else None),
                category_id=be.get("category_id", ""),
                category_name=be.get("category_name", ""),
                category_locale=be.get("category_locale", ""),
                growth_kind=be.get("growth_kind", "unknown"),
                growth_use=be.get("growth_use", ""),
            ))
            if parent_id is not None:
                child_by_parent.setdefault(parent_id, []).append(building_id)
            if child_id is not None:
                child_by_parent.setdefault(building_id, []).append(child_id)
    for building in buildings:
        building.child_ids = sorted(set(child_by_parent.get(building.id, [])))
    return buildings


def _read_districts(root, recovery=None) -> tuple[list[District], float, float]:
    recovery = recovery or ReadRecovery()
    districts: list[District] = []

    def areas(path, grid_name, *, park=False):
        grid, cell = _parse_zone_grid(root.findtext(grid_name, "").strip())
        for index, elem in enumerate(root.iterfind(path)):
            # 两类区域共享一个编号空间，公园用负数，网格仍按游戏原始编号查找。
            key = elem.get("id")
            location = f"park[{index}]" if park else f"district[{index}]"
            if park:
                number = _as_int(key)
                key = -(number + 1) if number is not None else None
            with recovery.record("district", key, location):
                raw_id = int(elem.get("id", 0))
                category = elem.findtext("type", "").strip() if park else elem.get("type", "")
                owner = elem.get("main_building_id") if park else None
                boundary = tuple(Vec2(p.get("x", 0), p.get("z", 0)) for p in elem.iterfind("P"))
                grid_points = [Vec2(x, z) for x, z in grid.get(raw_id, ())]
                districts.append(District(
                    id=-(raw_id + 1) if park else raw_id,
                    name=_display_name(elem.get("name", "")),
                    kind="PARK_ZONE" if park else "DISTRICT",
                    zone_kind=_zone_kind(category),
                    grid_points=grid_points,
                    grid_cell=cell,
                    boundary=Polygon(boundary) if boundary else None,
                    position=boundary[0] if boundary else grid_points[0] if grid_points else None,
                    owner_building_id=int(owner) if owner not in (None, "0") else None,
                    source_raw=category,
                ))
        return cell

    district_cell = areas("Districts/Dist", "DistrictGrid")
    park_cell = areas("Parks/Park", "ParkGrid", park=True)
    return districts, district_cell, park_cell


def _read_transports(
    root, nodes: Mapping[int, NetworkNode], recovery: ReadRecovery,
) -> tuple[list[TransitLine], list[Stop], list[Route]]:
    lines: list[TransitLine] = []
    routes: list[Route] = []
    stop_by_key: dict[tuple[int, TransitKind], Stop] = {}
    used_stop_ids: set[int] = set()
    for record_index, te in enumerate(root.iterfind("Transports/Trans")):
        with recovery.record("line", te.get("id"), f"transport[{record_index}]"):
            color = None
            color_elem = te.find("color")
            if color_elem is not None:
                color = tuple(int(color_elem.get(channel, 255)) for channel in ("r", "g", "b", "a"))
                if color == (255, 255, 255, 255):
                    color = None
            transport_id = int(te.get("id", 0))
            transport_type = te.get("type", "")
            transit_kind = normalize_transit_kind(transport_type)
            line = TransitLine(
                id=transport_id, name=te.get("name", ""), kind=transit_kind,
                user_color=color, bidirectional=None, branch="",
                source_raw=transport_type)
            # 先解析整条线路的站点编号，坏编号不能污染其他线路共享的站点或名称。
            visits = [(int(elem.get("node", 0)), elem.get("name", "")) for elem in te.iterfind("Stops/Stop")]
            route_stop_ids = []
            for node_id, name in visits:
                node = nodes.get(node_id)
                node_service = node.source_raw if node else ""
                stop_kind = _stop_kind(node_service, transit_kind)
                key = (node_id, stop_kind)
                stop = stop_by_key.get(key)
                if stop is None:
                    stop_id = node_id
                    if stop_id in used_stop_ids:
                        stop_id = node_id * 100 + list(TransitKind).index(stop_kind) + 1
                        while stop_id in used_stop_ids:
                            stop_id += 1
                    stop = Stop(
                        id=stop_id, network_node_id=node_id, kind=stop_kind,
                        name=_display_name(name),
                        position=node.pos if node else Vec3(0, 0, 0),
                        source_raw=node_service)
                    stop_by_key[key] = stop
                    used_stop_ids.add(stop_id)
                elif not stop.name.text and name:
                    stop.name = _display_name(name)
                route_stop_ids.append(stop.id)
            is_closed = len(route_stop_ids) > 1 and route_stop_ids[0] == route_stop_ids[-1]
            route = Route(
                id=transport_id * 2 + 1, line_id=transport_id,
                direction="loop" if is_closed else "outbound", stop_ids=route_stop_ids,
                is_closed=is_closed, geometry_kind=GeomKind.STOP_DIRECT,
                source_raw=transport_type)
            lines.append(line)
            routes.append(route)
    return lines, list(stop_by_key.values()), routes


# 常规导出值可安全写入 int32。分块验证分隔符，避免 fromstring 静默接受残缺数据。
_TERRAIN_PAIR = r"-?[0-9]{1,9}:-?[0-9]{1,9}"
_TERRAIN_CHUNK = re.compile(rf"{_TERRAIN_PAIR}(?:,{_TERRAIN_PAIR})*")


def _terrain_pairs(text: str, rows: int, cols: int) -> np.ndarray:
    count = rows * cols
    if text.count(",") + 1 != count:
        raise ValueError("terrain size mismatch")
    pairs = np.empty((count, 2), dtype=np.int32)
    start = offset = 0
    while start < len(text):
        end = text.find(",", start + 65536)
        if end < 0:
            end = len(text)
        chunk = text[start:end]
        if _TERRAIN_CHUNK.fullmatch(chunk):
            values = np.fromstring(chunk.replace(":", ","), dtype=np.int32, sep=",").reshape(-1, 2)
            pairs[offset:offset + len(values)] = values
            offset += len(values)
        else:
            # 兼容旧地图中的空白、正号和十位整数，保留原有的严格数值检查。
            bounds = np.iinfo(np.int32)
            for pair in chunk.split(","):
                height, depth = map(int, pair.split(":"))
                if not (bounds.min <= height <= bounds.max and bounds.min <= depth <= bounds.max):
                    raise ValueError("terrain value outside int32 range")
                pairs[offset] = height, depth
                offset += 1
        start = end + 1
    if offset != count:
        raise ValueError("incomplete terrain")
    return pairs.reshape(rows, cols, 2)


def _read_terrain(root) -> Terrain:
    """地形直接写入 numpy float32 数组，不产生百万级 Python float tuple。"""
    origin = Vec2(-8640.0, -8640.0)
    cell = 17280.0 / 1081.0
    rows = TERRAIN_SIZE
    cols = TERRAIN_SIZE
    terrains_root = root.find("Terrains")
    ter_elem = root.find("Terrains/Ter")
    if ter_elem is None:
        return Terrain(origin=origin, cell=cell, rows=rows, cols=cols)
    try:
        origin = Vec2(float(terrains_root.get("originX", "-8640")),
                      float(terrains_root.get("originZ", "-8640")))
        cell = float(terrains_root.get("cell", str(cell)))
        cols = int(terrains_root.get("cols", str(cols)))
        rows = int(terrains_root.get("rows", str(rows)))
        if rows <= 0 or cols <= 0 or cell <= 0:
            raise ValueError("rows, cols and cell must be positive")

        pairs = _terrain_pairs(ter_elem.text or "", rows, cols)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"Invalid Terrains/Ter: {error}") from error

    def grid(index):
        values = np.divide(pairs[:, :, index], 64, dtype=np.float32)
        return Grid(rows=rows, cols=cols, origin=origin, cell=cell, _values=values)

    return Terrain(height=grid(0), water_depth=grid(1), origin=origin, cell=cell, rows=rows, cols=cols)


def _read_forests(root, recovery: ReadRecovery) -> list[Forest]:
    forests = []
    for record_index, fe in enumerate(root.iterfind("Forests/Forest")):
        with recovery.record("forest", fe.get("id"), f"forest[{record_index}]"):
            text = (fe.text or "").strip()
            data = [int(v) for v in text.split(",") if v.strip()]
            forests.append(Forest(data=data))
    return forests


def _read_procedural_objects(root, recovery: ReadRecovery) -> list[ProceduralObject]:
    items = []
    for record_index, pe in enumerate(root.iterfind("ProceduralObjects/PO")):
        with recovery.record("procedural_object", pe.get("id"), f"procedural_object[{record_index}]"):
            x = float(pe.get("x", 0))
            z = float(pe.get("z", 0))
            scale = float(pe.get("s", "1"))
            try:
                color = tuple(int(pe.get(channel)) & 0xFF for channel in ("cr", "cg", "cb"))
            except (ValueError, TypeError):
                color = None
            items.append(ProceduralObject(
                id=int(pe.get("id", 0)),
                pos=Vec3(x, pe.get("y", 0), z),
                center_x=pe.get("cx") or x,
                center_z=pe.get("cz") or z,
                extent_x=pe.get("ex") or 0.5,
                extent_z=pe.get("ez") or 0.5,
                rotation_y=pe.get("ry", 0),
                scale=1.0 if scale < 0.01 else scale,
                prefab_name=pe.get("pfn", ""),
                source_type=pe.get("src", ""),
                color_rgb=color,
            ))
    return items


def _as_int(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class MapV41Loader:
    """XML → MapDocument 直接构造器。"""

    def __init__(self) -> None:
        self._capabilities = AdapterCapabilities()

    def capabilities(self) -> AdapterCapabilities:
        return self._capabilities

    def load(
        self,
        source: str | Path,
        *,
        validate: bool = True,
        progress: Callable[[float, str], None] | None = None,
    ) -> MapDocument:
        """直接从源 XML 读取并构建标准地图文档。"""
        def report(pct: float, msg: str) -> None:
            if progress:
                progress(pct, msg)

        source_path = Path(source)
        issues: list[MapIssue] = []
        recovery = ReadRecovery()

        report(0.02, tr("gui.progress.load.xml"))
        try:
            root = _load_element_tree(str(source_path))
        except (ParseError, LookupError, ValueError) as error:
            raise MapFileError("invalid_xml") from error

        # 各分区按依赖顺序读取，转换完成后及时释放 XML 子树。
        def release(*tags: str) -> None:
            for tag in tags:
                for section in root.iterfind(tag):
                    section.clear()

        format_issue = check_cslmap(root)
        issues.append(MapIssue("warn", format_issue, tr("gui.file.unversioned_xml"
            if format_issue == "MISSING_XML_VERSION" else "gui.file.legacy_xml")))

        report(0.08, tr("gui.progress.load.meta"))
        city_name, generated, sea_level = _read_metadata(root)

        report(0.15, tr("gui.progress.load.road_types"))
        segment_types = parse_segment_types(root)
        release("SegmentTypes")

        report(0.25, tr("gui.progress.load.nodes"))
        nodes, nodes_by_id = _read_nodes(root, recovery)
        release("Nodes")

        report(0.40, tr("gui.progress.load.segments"))
        networks = _read_segments(root, segment_types, nodes_by_id, recovery)
        release("Segments")

        report(0.55, tr("gui.progress.load.buildings"))
        buildings = _read_buildings(root, recovery)
        release("Buildings")

        report(0.65, tr("gui.progress.load.zones"))
        districts, district_cell, park_cell = _read_districts(root, recovery)
        release("Districts", "DistrictGrid", "Parks", "ParkGrid")

        report(0.75, tr("gui.progress.load.transit"))
        lines, stops, routes = _read_transports(root, nodes_by_id, recovery)
        release("Transports")

        report(0.82, tr("gui.progress.load.terrain"))
        try:
            terrain = _read_terrain(root)
        except ValueError as error:
            raise MapFileError("invalid_terrain") from error
        release("Terrains")

        report(0.90, tr("gui.progress.load.props"))
        forests = _read_forests(root, recovery)
        release("Forests")
        procedural_objects = _read_procedural_objects(root, recovery)
        release("ProceduralObjects")

        traffic = None
        json_text = root.findtext("TrafficSnapshotJson", "").strip()
        if json_text:
            try:
                from ..traffic import TrafficSnapshot
                traffic = TrafficSnapshot.load_from_string(json_text)
                report(0.94, tr("gui.progress.load.traffic", count=len(traffic.segments)))
            except Exception as exc:
                issues.append(MapIssue("warn", "TRAFFIC_PARSE", f"embedded traffic snapshot parse failed: {exc}"))

        counters = {
            "nodes": len(nodes),
            "networks": len(networks),
            "buildings": len(buildings),
            "districts": len(districts),
            "stops": len(stops),
            "transit_lines": len(lines),
            "routes": len(routes),
            "district_cell": district_cell,
            "park_cell": park_cell,
        }
        report(0.96, tr("gui.progress.load.document"))
        extensions = {}
        tile_grid = root.find("MapTileGrid")
        if tile_grid is not None:
            try:
                extensions["map_tile_grid"] = {
                    "columns": int(tile_grid.get("columns", 0)),
                    "rows": int(tile_grid.get("rows", 0)),
                    "tile_size_m": float(tile_grid.get("tileSize", 0)),
                    "origin": [float(tile_grid.get("originX", 0)),
                               float(tile_grid.get("originZ", 0))],
                    "source": "game",
                }
            except (TypeError, ValueError):
                pass  # 旧版或第三方 XML 仍可能使用标准游戏网格。
        document = MapDocument(
            schema_version="cmm-v1",
            metadata=Metadata(
                origin=Origin("cs1", f"CSLModernMap {__version__}",
                              city_name or source_path.name),
                exported_at=generated,
                counters=counters,
                source_path=str(source_path.resolve()),
            ),
            sea_level=sea_level,
            nodes=nodes,
            networks=networks,
            buildings=buildings,
            districts=districts,
            stops=stops,
            transit_lines=lines,
            routes=routes,
            terrain=terrain,
            forests=forests,
            procedural_objects=procedural_objects,
            traffic=traffic,
            issues=issues,
            extensions=extensions,
        )
        recovery.finish(document)
        if validate:
            document.validate()
        report(1.0, tr("gui.progress.load.done"))
        return document


def _exclude_cs2_buildings(document: MapDocument) -> None:
    excluded = {b.id for b in document.buildings if b.name in _CS2_BUILDING_BLACKLIST}
    if not excluded:
        return
    document.buildings = [b for b in document.buildings if b.id not in excluded]
    for building in document.buildings:
        if building.child_ids:
            building.child_ids = [i for i in building.child_ids if i not in excluded]
    for group in document.derived.facility_groups:
        group.member_building_ids = [i for i in group.member_building_ids if i not in excluded]
    if "buildings" in document.metadata.counters:
        document.metadata.counters["buildings"] = len(document.buildings)


def load_document(
    path: str | Path,
    progress: Callable[[float, str], None] | None = None,
    *,
    validate: bool = True,
) -> MapDocument:
    """将支持的地图文件加载为 MapDocument。"""
    try:
        return _load_document(path, progress, validate=validate)
    except (gzip.BadGzipFile, EOFError, zlib.error) as error:
        raise MapFileError("invalid_gzip") from error
    except UnicodeError as error:
        raise MapFileError("invalid_encoding") from error


def _load_document(path, progress, *, validate):
    source = Path(path)
    if source.name.casefold().endswith(CMM_FILE_SUFFIXES):
        if progress is not None:
            progress(0.1, tr("gui.progress.load.document"))
        try:
            document = MapDocument.from_json(source, recover_records=True)
        except (MapFileError, json.JSONDecodeError, UnicodeError):
            raise
        except (ValueError, TypeError, OverflowError) as error:
            raise MapFileError("invalid_cmm") from error
        document.metadata.source_path = str(source)
        if document.metadata.origin.game.lower() == "cs2":
            _exclude_cs2_buildings(document)
        if validate:
            document.validate()
        if progress is not None:
            progress(1.0, tr("gui.progress.load.done"))
        return document
    return MapV41Loader().load(path, validate=validate, progress=progress)
