"""预览几何、道路绘制片段和 GeoJSON 编码。"""
from __future__ import annotations

import json
from itertools import chain
from math import hypot, isfinite
from pathlib import Path
from typing import Any

import numpy as np

from .city_growth import GrowthIndex
from .cmm.model import NetworkKind
from .performance import perf_span, measured, current_recorder
from .road_hierarchy import ROAD_LEVEL_RANK, RoadLevel
from .traffic import DIRECTION_BACKWARD, DIRECTION_FORWARD


# 路况方向统计的属性前缀。
_TRAFFIC_BANDS = ((DIRECTION_FORWARD, "forward"), (DIRECTION_BACKWARD, "backward"))

METERS_PER_DEGREE = 111_195.0
_ROAD_WIDTH_EPSILON = 0.1


def world_to_geo(x: float, z: float) -> list[float]:
    """与正式渲染器一致：屏幕向右是负 Z，向上是正 X。"""
    return [-float(z) / METERS_PER_DEGREE, float(x) / METERS_PER_DEGREE]


def geo_bounds(bounds):
    x0, z0, x1, z1 = bounds
    return [world_to_geo(x0, z1), world_to_geo(x1, z0)]


def image_corners(bounds):
    """MapLibre 影像从左上角起顺时针排列。"""
    x0, z0, x1, z1 = bounds
    return [world_to_geo(x1, z1), world_to_geo(x1, z0),
            world_to_geo(x0, z0), world_to_geo(x0, z1)]


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


def _coordinates(paths):
    offsets = np.empty(len(paths) + 1, dtype=np.int64)
    offsets[0] = 0
    np.cumsum([len(path) for path in paths], out=offsets[1:])
    return np.asarray(list(chain.from_iterable(paths)), dtype=np.float64), offsets


@measured("preview.building_anchors")
def building_anchors(features):
    """建筑为单环；多环区域仍按完整的孔洞关系选择面内点。"""
    import shapely as sh
    for start in range(0, len(features), 4096):
        batch = features[start:start + 4096]
        coords, ends = _coordinates([item["geometry"]["coordinates"][0] for item in batch])
        polygons = sh.from_ragged_array(sh.GeometryType.POLYGON, coords, (ends, np.arange(len(ends))))
        points = sh.get_coordinates(sh.point_on_surface(polygons))
        for feature, point in zip(batch, points.tolist(), strict=True):
            feature["properties"]["navigationAnchor"] = point


@measured("preview.road_anchors")
def road_anchors(scene):
    """有路面的道路使用完整中心线中点，绘制切片和精度均不影响它。"""
    import shapely as sh
    roads = [road for road in scene.roads if road.footprint and len(road.footprint.points) >= 3]
    result = {}
    for start in range(0, len(roads), 1024):
        batch = roads[start:start + 1024]
        paths = [[(p.x, p.z) for p in road.points] for road in batch]
        coords, ends = _coordinates(paths)
        lines = sh.from_ragged_array(sh.GeometryType.LINESTRING, coords, (ends,))
        points = sh.get_coordinates(sh.line_interpolate_point(lines, .5, normalized=True))
        for road, (x, z) in zip(batch, points.tolist(), strict=True):
            result[road.id] = world_to_geo(x, z)
    return result


def _feature(feature_id: str, geometry: dict, **properties: Any) -> dict:
    if properties.get("geometryRole") == "area":
        from shapely.geometry import shape
        anchor = shape(geometry).representative_point()
        properties["navigationAnchor"] = [anchor.x, anchor.y]
    return {"type": "Feature", "id": feature_id,
            "properties": {"featureId": feature_id, **properties},
            "geometry": geometry}


def _polygons(coordinates):
    if len(coordinates) == 1:
        return {"type": "Polygon", "coordinates": coordinates[0]}
    return {"type": "MultiPolygon", "coordinates": coordinates}


def _polygon_geometry(points) -> dict | None:
    ring = [world_to_geo(point.x, point.z) for point in points]
    if len(ring) < 3:
        return None
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    return {"type": "Polygon", "coordinates": [ring]}


def _line_geometry(points) -> dict | None:
    coordinates = [world_to_geo(point.x, point.z) for point in points]
    if len(coordinates) < 2:
        return None
    return {"type": "LineString", "coordinates": coordinates}


def _traffic_features(segment, road=None) -> list[dict]:
    """共享一份中心线；方向统计和横向位置由查看器绘制。"""
    from shapely.geometry import LineString
    from .road_hierarchy import classify_traffic_segment

    points = segment.world_points()
    if len(points) < 2:
        return []
    road_width = float(segment.width if segment.width > 0 else sum(
        max(float(lane.width), 0.0) for lane in segment.lanes))
    level = road.level if road is not None else classify_traffic_segment(segment)
    properties = dict(
        segmentId=int(segment.segment_id), physicalWidth=float(road.width) if road is not None else road_width,
        styleKey=_road_style_key(road) if road is not None else f"{level.value}:ground",
        level=level.value,
        surface=road is not None and road.footprint is not None and len(road.footprint.points) >= 3,
        geometryRole="traffic", forwardCongestion=-1.0, backwardCongestion=-1.0,
        forwardWidth=0.0, backwardWidth=0.0, forwardOffset=0.0, backwardOffset=0.0)
    directional = {direction: [lane for lane in segment.lanes
        if lane.is_vehicle and lane.width > 0 and lane.direction == direction]
        for direction, _ in _TRAFFIC_BANDS}
    properties["splitDirections"] = all(directional.values())
    properties["forwardSide"] = 1 if (
        segment.direction_offset(DIRECTION_FORWARD, directional[DIRECTION_FORWARD]) >=
        segment.direction_offset(DIRECTION_BACKWARD, directional[DIRECTION_BACKWARD])) else -1
    buckets = segment.directional_lanes()
    congestion_by_direction = segment.directional_congestion(buckets)
    if not buckets:
        properties["splitDirections"] = False
        congestion = float(segment.seg_stats.weighted_avg_congestion)
        if isfinite(congestion) and 0.0 <= congestion <= 1.0:
            properties.update(forwardCongestion=congestion, forwardWidth=road_width)
    for direction, label in _TRAFFIC_BANDS:
        lanes = buckets.get(direction, ())
        total_width = sum(max(float(lane.width), 0.0) for lane in lanes)
        if total_width <= 0.0:
            continue
        properties[label + "Congestion"] = congestion_by_direction[direction]
        properties[label + "Width"] = total_width
        properties[label + "Offset"] = segment.direction_offset(direction, lanes)
    # 保留一份简化中心线，不为路况重新求交或按高度切段。
    line = LineString([(p.x, p.z) for p in points]).simplify(0.25, preserve_topology=False)
    geometry = {"type": "LineString", "coordinates": [
        world_to_geo(x, z) for x, z in line.coords]}
    return [_feature(f"traffic:{segment.segment_id}", geometry, **properties)]


def _traffic_collection(session) -> dict:
    features = []
    snapshot = session.traffic_snapshot()
    if snapshot is not None:
        roads = session.road_scene().roads_by_id
        for segment in snapshot.segments:
            features.extend(_traffic_features(segment, roads.get(segment.segment_id)))
    return {"type": "FeatureCollection", "features": features}


def _preview_3d_bridges(scene) -> list[dict]:
    from .preview_bridge_decks import attach_junction_decks

    ground_nodes = {
        node for road in scene.roads
        if road.segment.kind is NetworkKind.ROAD and road.mode == "ground"
        for node in (road.start_node_id, road.end_node_id)
    }
    # 沿源路段 XZ 弧长保留交叉区间，斜交范围沿用 RoadScene 的投影跨度。
    exclusions: dict[int, list[tuple[float, float]]] = {}
    for crossing in scene.crossings:
        upper = scene.roads_by_id[crossing.upper_segment_id]
        lower = scene.roads_by_id[crossing.lower_segment_id]
        if upper.mode != "elevated" or lower.mode == "tunnel":
            continue
        d, r = crossing.upper_distance, crossing.span * .5
        exclusions.setdefault(upper.id, []).append((d - r, d + r))
    bridges = [{
        "id": road.id, "start": road.start_node_id, "end": road.end_node_id,
        "groundStart": road.start_node_id in ground_nodes,
        "groundEnd": road.end_node_id in ground_nodes,
        "width": road.width, "styleKey": _road_style_key(road),
        "points": [[p.x, p.y, p.z] for p in road.points],
        **({"pierExclusions": exclusions[road.id]} if road.id in exclusions else {}),
    } for road in scene.roads
        if road.segment.kind is NetworkKind.ROAD and road.mode == "elevated" and road.width > 0]
    attach_junction_decks(bridges, scene.roads_by_id)
    return bridges


def _road_style_key(road) -> str:
    return f"{road.level.value}:{road.mode}"


def _road_sort_value(road, mean_y: float | None = None) -> float:
    """按实际高度确定道路绘制顺序；道路所属地面、高架或隧道模式不能单独决定交叉处上下关系。"""
    height = float(road.mean_y if mean_y is None else mean_y)
    mode_tie = {"tunnel": -1.0, "elevated": 1.0}.get(road.mode, 0.0)
    return height * 1000.0 + ROAD_LEVEL_RANK.get(road.level, 0) + mode_tie


def _points_from_node(road, node_id):
    if road.start_node_id == node_id:
        return tuple(road.points)
    if road.end_node_id == node_id:
        return tuple(reversed(road.points))
    return ()


def _compatible_chain_nodes(scene, road_ids: set[int]) -> dict[int, tuple[int, int]]:
    """查找可合并成一条 MapLibre 描边的二度节点。"""
    result = {}
    for junction in scene.junctions:
        if len(junction.segment_ids) != 2:
            continue
        first = scene.roads_by_id.get(junction.segment_ids[0])
        second = scene.roads_by_id.get(junction.segment_ids[1])
        if first is None or second is None:
            continue
        if first.id not in road_ids or second.id not in road_ids:
            continue
        if (_road_style_key(first) == _road_style_key(second)
                and abs(float(first.width) - float(second.width))
                <= _ROAD_WIDTH_EPSILON):
            result[junction.node_id] = (first.id, second.id)
    return result


def _road_chains(scene, roads=None):
    """跨普通二度节点拼接兼容的源路段。"""
    roads = tuple(scene.roads if roads is None else roads)
    road_ids = {road.id for road in roads}
    connections = _compatible_chain_nodes(scene, road_ids)
    visited: set[int] = set()
    chains = []

    def follow(first_id: int, start_node: int):
        records = []
        points = []
        road_id = first_id
        node_id = start_node
        while road_id not in visited:
            road = scene.roads_by_id.get(road_id)
            if road is None:
                break
            oriented = _points_from_node(road, node_id)
            if len(oriented) < 2:
                break
            visited.add(road_id)
            records.append(road)
            if points and (abs(float(points[-1].x) - float(oriented[0].x))
                  + abs(float(points[-1].z) - float(oriented[0].z)) <= 1e-6):
                points.extend(oriented[1:])
            else:
                points.extend(oriented)
            exit_node = (road.end_node_id if road.start_node_id == node_id
                         else road.start_node_id)
            pair = connections.get(exit_node)
            if pair is None:
                break
            next_id = pair[1] if pair[0] == road_id else pair[0]
            road_id, node_id = next_id, exit_node
        if records and len(points) >= 2:
            chains.append((records, tuple(points)))

    # 开放链从不兼容连接的端点开始。
    for road in roads:
        if road.id in visited:
            continue
        start = next((node for node in (road.start_node_id, road.end_node_id)
                      if node not in connections), None)
        if start is not None:
            follow(road.id, start)

    # 余下记录是闭合的兼容环。
    for road in roads:
        if road.id not in visited:
            follow(road.id, road.start_node_id)
    return chains


def _road_name(road):
    segment = road.segment
    return str(getattr(segment, "display_name", "") or getattr(segment, "custom_name", "") or "").strip()


def _road_chain_feature(records, points, chain_index: int):
    road = records[0]
    total_length = sum(max(float(item.length), 0.0) for item in records)
    if total_length > 0:
        physical_width = sum(item.width * item.length for item in records) / total_length
        mean_y = sum(item.mean_y * item.length for item in records) / total_length
    else:
        physical_width, mean_y = float(road.width), float(road.mean_y)
    road_name = next(filter(None, map(_road_name, records)), "")
    feature_id = f"road-chain:{chain_index}:{min(item.id for item in records)}"
    feature = _feature(
        feature_id, _line_geometry(points), roadId=int(road.id),
        segmentCount=len(records), level=road.level.value, mode=road.mode,
        styleKey=_road_style_key(road), physicalWidth=physical_width,
        lengthMeters=total_length, name=road_name,
        meanHeight=mean_y, sortKey=_road_sort_value(road, mean_y),
        geometryRole="road-edge", navigationAnchor=_road_navigation_anchor(points))
    if len(records) > 1:
        feature["properties"]["roadIds"] = [int(item.id) for item in records]
    if road.level is RoadLevel.QUAY:
        feature["properties"]["quayLine"] = True
    return feature


def _road_surface_feature(road, navigation_anchor=None, *, geometry=None):
    if geometry is None:
        geometry = _polygon_geometry(road.footprint.points)
        if geometry is None:
            return None
    return _feature(
        f"road-surface:{road.id}", geometry, roadId=int(road.id),
        level=road.level.value, mode=road.mode,
        styleKey=_road_style_key(road), physicalWidth=float(road.width),
        lengthMeters=float(road.length), name=_road_name(road),
        meanHeight=float(road.mean_y),
        sortKey=_road_sort_value(road), geometryRole="road-surface",
        navigationAnchor=navigation_anchor if navigation_anchor is not None else _road_navigation_anchor(road.points))


def _road_navigation_anchor(points):
    from shapely.geometry import LineString
    line = LineString([(point.x, point.z) for point in points])
    point = line.interpolate(.5, normalized=True)
    return world_to_geo(point.x, point.y)


@measured("preview.roads.order_features")
def _ordered_road_features(scene, order, *, footprint_factors, growth=None, anchors=None):
    from .preview_road_order import flat_piece_key, display_road_regions
    if anchors is None:
        anchors = road_anchors(scene)
    display = display_road_regions(scene, order, footprint_factors)
    flat_pieces = sorted((piece for pieces in order.pieces.values() for piece in pieces
                          if piece.flat_group is not None), key=flat_piece_key)
    flat_order = {(piece.road.id, piece.index): index for index, piece in enumerate(flat_pieces)}
    features = []
    fallback_by_rank = {}
    for road in scene.roads:
        pieces = order.pieces[road.id]
        surface = (road.footprint is not None
                   and len(road.footprint.points) >= 3)
        navigation_anchor = anchors.get(road.id)
        if not surface and len(pieces) == 1 and pieces[0].flat_group is None:
            fallback_by_rank.setdefault(pieces[0].rank, []).append(road)
            continue
        for piece in pieces:
            paints = display[road.id, piece.index]
            for paint_index, region in enumerate(paints):
                if surface:
                    if not region.rings:
                        continue
                    polygons = region.polygons or tuple((ring,) for ring in region.rings)
                    coordinates = [[[world_to_geo(x, z) for x, z in ring]
                                    for ring in polygon] for polygon in polygons]
                    feature = _road_surface_feature(road, navigation_anchor, geometry=_polygons(coordinates))
                    # 搜索沿中心线高亮。放在要素顶层，避免复制到路面边界属性中。
                    if feature["properties"]["name"]:
                        feature["searchLine"] = _line_geometry(piece.points if len(pieces) > 1 else road.points)
                    feature['properties'].update(styleKey=_road_style_key(region.road),
                        styleOwnerId=region.road.id)
                    if piece.paints:
                        feature['properties']['sourceStyleKey'] = _road_style_key(road)
                else:
                    feature = _road_chain_feature([road], piece.points, piece.index)
                    feature['properties']['geometryRole'] = 'road-piece'
                feature_id = f'road-fragment:{road.id}:{piece.index}'
                if piece.paints:
                    feature_id += f':paint:{paint_index}'
                feature['id'] = feature_id
                feature['properties'].update(featureId=feature_id, rank=piece.rank,
                                             fragmentIndex=piece.index)
                if piece.flat_group is not None:
                    feature['properties'].update(flatGroup=piece.flat_group,
                        sortKey=flat_order[road.id, piece.index])
                features.append(feature)
                if surface and region.boundaries:
                    features.append(_feature(
                        feature_id + ':boundary', {
                            'type': 'MultiLineString',
                            'coordinates': [[world_to_geo(x, z) for x, z in line]
                                            for line in region.boundaries],
                        }, **{**feature['properties'],
                              'featureId': feature_id + ':boundary',
                              'geometryRole': 'road-boundary'}))
    for rank, records in sorted(fallback_by_rank.items()):
        for index, (chain, points) in enumerate(_road_chains(scene, records)):
            feature = _road_chain_feature(chain, points, index)
            # 索引只在单个绘制等级内有效，稳定标识必须包含等级。
            feature_id = f"{feature['id']}:rank:{rank}"
            feature['id'] = feature_id
            feature['properties'].update(featureId=feature_id, rank=rank)
            if growth and len({growth.segments.get(r.id, 100) for r in chain}) > 1:
                parts = []
                for record in chain:
                    part = _road_chain_feature([record], record.points, 0)
                    part["properties"]["rank"] = rank
                    part["growthStart"] = growth.segments.get(record.id, 100)
                    parts.append(part)
                feature["growthParts"] = parts
            features.append(feature)
    if growth:
        for feature in features:
            if "growthParts" not in feature:
                feature["growthStart"] = growth.segments.get(feature["properties"]["roadId"], 100)
    return features, order.diagnostics


def _street_label_features(chains):
    for chain in chains:
        coordinates = []
        for point in chain.points:
            coord = world_to_geo(point.x, point.z)
            if not coordinates or coord != coordinates[-1]:
                coordinates.append(coord)
        if len(coordinates) >= 2:
            yield _feature(f"label:road:{chain.id}", {"type": "LineString", "coordinates": coordinates},
                           text=chain.text, labelType="road", priority=35 + ROAD_LEVEL_RANK[RoadLevel(chain.level)],
                           labelScope="road", roadLevel=chain.level, roadId=chain.id,
                           nameSource=chain.source.lower(), geometryRole="label")


def _growth_street_features(session):
    index = GrowthIndex.for_session(session)
    for feature in _street_label_features(index.street_chains(session)):
        feature["growthStart"] = index.segments.get(feature["properties"]["roadId"], 100)
        yield feature


def _rail_features(document, stages=None):
    from .layers.railway_layer import RailwayLayer
    layer = RailwayLayer()
    prefix = "track" if stages is None else "growth-track"
    for kind, chains in layer.dated_chains(document, stages).items():
        for i, (first, points, station, road_level) in enumerate(chains):
            geometry = _line_geometry(points)
            if geometry:
                feature = _feature(f"{prefix}:{kind}:{i}", geometry, railType=kind,
                                   station=station,
                                   lengthMeters=sum(hypot(a.x - b.x, a.z - b.z) for a, b in zip(points, points[1:])),
                                   geometryRole="road-tram" if road_level is not None else "track",
                                   **({"roadLevel": road_level} if road_level else {}))
                if stages is not None:
                    feature["growthStart"] = first
                yield feature


def _region_geometry(region, rings):
    coordinates = []
    for index in [region["outer"], *region["holes"]]:
        ring = [world_to_geo(x, z) for x, z in rings[index]]
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        signed = sum(a[0]*b[1] - b[0]*a[1] for a, b in zip(ring, ring[1:]))
        if (signed > 0) != (index == region["outer"]):
            ring.reverse()
        coordinates.append(ring)
    return {"type": "Polygon", "coordinates": coordinates}


def _ring_geometries(rings):
    """复用建成区环判断；凹多边形质心可能落在相邻区域或区域外，用边界顶点判断父环。"""
    from .built_area import _poly_area, _point_in_poly
    rings = sorted((np.asarray(r) for r in rings if len(r) >= 3),
                   key=_poly_area, reverse=True)
    # 先排除空间上不可能包含探测点的环，仍按面积从小到大找最近的父环。
    boxes = [(r[:, 0].min(), r[:, 0].max(), r[:, 1].min(), r[:, 1].max()) for r in rings]
    depths, regions = [], {}
    for i, ring in enumerate(rings):
        x, z = ring[0]
        parent = -1
        for j in range(i-1, -1, -1):
            left, right, top, bottom = boxes[j]
            if left <= x <= right and top <= z <= bottom and _point_in_poly(x, z, rings[j]):
                parent = j
                break
        depth = depths[parent] + 1 if parent >= 0 else 0
        depths.append(depth)
        if depth % 2 == 0:
            regions[i] = {"outer": i, "holes": []}
        else:
            regions[parent]["holes"].append(i)
    return [_region_geometry(reg, rings) for reg in regions.values()]


def _preview_area_square_meters(geometry):
    from .built_area import _poly_area

    coordinates = geometry['coordinates']
    polygons = (coordinates,) if geometry['type'] == 'Polygon' else coordinates
    area = sum(_poly_area(outer) - sum(map(_poly_area, holes)) for outer, *holes in polygons)
    return round(area * METERS_PER_DEGREE ** 2)


@measured("preview.geojson")
def _write_geojson(root: Path, name: str, features: list[dict],
                   revision: int, sources: dict) -> None:
    filename = f"{name}.geojson"
    recorder = current_recorder()
    # 场景目录在整包完成后才发布。只为一批要素保留 JSON 字符串和 UTF-8 副本。
    with (root / filename).open("wb") as stream:
        stream.write(b'{"type":"FeatureCollection","features":[')
        for start in range(0, len(features), 1024):
            with perf_span(recorder, f"preview.serialize.{name}"):
                batch = _json_bytes(features[start:start + 1024])
            with perf_span(recorder, f"preview.write.{name}"):
                if start:
                    stream.write(b",")
                stream.write(memoryview(batch)[1:-1])
        stream.write(b"]}")
        size = stream.tell()
    if recorder is not None:
        recorder.set_counter(f"source.{name}.features", len(features))
        recorder.set_counter(f"source.{name}.bytes", size)
    sources[name] = f"{filename}?revision={revision}"
