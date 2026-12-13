"""按源站序乘车，沿双向道路步行；不依赖班次或步行车道数据。"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from copy import deepcopy
from dataclasses import replace
from itertools import accumulate, pairwise
from math import dist, isfinite
import hashlib
import json
import struct

from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

# AFObject/CSLModernMap bc7a7eb7b: km/h, acceleration, braking, dwell, wait, running factor.
TIME_MODEL = {
    "id": "cs1-transit-time-v1", "walkSecondsPerMeter": .96, "stationTransferSeconds": 60,
    "minimumTransferMeters": 100, "lessWalkingFactor": 1.5, "extraTransferSeconds": 300,
    "vehicles": {"TRAIN": [120, .8, .8, 45, 90, 1.1], "METRO": [80, 1, 1, 30, 60, 1.1],
                 "MONORAIL": [50, 1, 1, 30, 60, 1.1], "BUS": [40, .8, 1, 20, 60, 1.5]},
}

WALK_FACTOR = 3
BOARDING_COST = 500
TRANSIT_PREFERENCES = {
    "balanced": {"walkFactor": WALK_FACTOR, "boardingCost": BOARDING_COST},
    "less-walking": {"walkFactor": 6, "boardingCost": BOARDING_COST},
    "fewer-transfers": {"walkFactor": WALK_FACTOR, "boardingCost": 1500},
}


def candidate_id(graph_revision, traversals):
    signature = json.dumps([[part["edgeId"], *[struct.pack(
        ">d", 0 if part[key] == 0 else part[key]).hex() for key in ("fromFraction", "toFraction")]]
        for part in traversals], ensure_ascii=False, separators=(",", ":"))
    return "transit:" + hashlib.sha256(f"{graph_revision}\n{signature}".encode("utf-8")).hexdigest()


# Adapted from AFObject/CSLModernMap 0c3ecef959.
def _offsets(points):
    return list(accumulate((dist(a, b) for a, b in pairwise(points)), initial=0.0))


def _path_projection(stop, points, offsets, limit=float("inf"), *, reverse=False):
    """从指定一端寻找最近三维投影，里程始终按原折线方向记录。"""
    best = (float("inf"), 0.0, None)
    indices = range(len(points)-1, 0, -1) if reverse else range(len(points)-1)
    step = -1 if reverse else 1
    for i in indices:
        remaining = limit - (offsets[-1] - offsets[i] if reverse else offsets[i])
        if remaining <= 0:
            break
        j = i + step
        length = abs(offsets[j] - offsets[i])
        if not length:
            continue
        a, b = points[i], points[j]
        vector = [v - u for u, v in zip(a, b)]
        projection = sum((s - u) * d for s, u, d in zip(stop, a, vector)) / length
        along = max(0.0, min(length, remaining, projection))
        if along == length:
            point, offset = b, offsets[j]
        else:
            point = [u + d * along / length for u, d in zip(a, vector)]
            offset = offsets[i] + step * along
        error = dist(stop, point)
        if error < best[0]:
            best = error, offset, point
    return best


def _trim_ride(points, start, end):
    offsets = _offsets(points)
    _, first, _ = _path_projection(start, points, offsets, 200.0)
    _, last, _ = _path_projection(end, points, offsets, 200.0, reverse=True)
    if first >= last:
        # 重叠搜索窗无法确认裁剪次序时保留有来源的区间。
        return [start, *points, end]
    return _section(points, offsets, first, last, start, end)


def _section(points, offsets, a, b, first, last):
    return [first, *points[bisect_right(offsets, a):bisect_left(offsets, b)], last]


def _station_objects(document, stops, nodes):
    buildings = {b.id: b for b in document.buildings}
    owners, members, outlines, footprint_owners = {}, {}, [], []
    facility_ids = {b.id for b in buildings.values() if str(b.role) == "TRANSIT_STATION"}
    facility_ids.update(s.station_group["entity_id"] for s in stops.values() if s.station_group)
    for building in buildings.values():
        parent = building
        station_id = None
        seen = set()
        while parent is not None and parent.id not in seen:
            seen.add(parent.id)
            if parent.id in facility_ids:
                station_id = parent.id
            parent = buildings.get(parent.parent_id)
        if parent is not None or station_id is None:
            continue
        owner = str(station_id)
        owners[str(building.id)] = owner
        members.setdefault(owner, []).append(str(building.id))
        if building.base_elevation_m is not None and len(building.footprint.points) >= 3:
            outlines.append(Polygon([(p.x, p.z) for p in building.footprint.points]))
            footprint_owners.append((owner, building.base_elevation_m))

    index = STRtree(outlines)
    objects = {}
    for node, position in nodes.items():
        if not node.startswith("stop:"):
            continue
        ident = node[5:]
        group = stops[ident].station_group
        if group is not None:
            building = str(group["entity_id"])
            owner = owners.get(building, building)
        else:
            x, y, z = position
            hits = {footprint_owners[i][0] for i in index.query(Point(x, z), predicate="covered_by")
                    if abs(y - footprint_owners[i][1]) <= 2.0}
            owner = hits.pop() if len(hits) == 1 else "platform:" + ident
        obj = objects.setdefault(owner, {"platforms": [], "buildingIds": members.get(owner, [])})
        obj["platforms"].append(ident)
    return objects


def compile_transit(document, roads):
    from ...cmm.document_view import MapDocumentView
    from ..transit.name import resolve_stop_names
    from ..transit.geometry import track_path_index, track_chain_points
    from ..transit.loop import has_stop_line_closure
    from ...transit import type_def

    nodes, geometries, edges = {}, {}, []
    game = document.metadata.origin.game.casefold()
    cs1 = game == "cs1"
    used_stops = {str(s) for route in document.routes for s in route.stop_ids}
    if used_stops:
        view = MapDocumentView(document)
        source_stops = (tuple(replace(stop, _identity_space="cs2-stop") for stop in document.stops)
                        if game == "cs2" else document.stops)
        stops = {str(s.id): s for s in resolve_stop_names(view, source_stops)}
        road_shapes = [LineString([(p[0], p[2]) for p in road["points"]]) for road in roads]
        tree = STRtree(road_shapes)
    anchors = {}
    road_offsets = {}

    def project(stop, index):
        points = roads[index]["points"]
        if index not in road_offsets:
            road_offsets[index] = _offsets(points)
        error, offset, point = _path_projection(stop, points, road_offsets[index])
        return error, index, offset, point

    def add(ref, start, end, points, *, name="", mode="WALK", reverse=False, length=None, **facts):
        nodes[start], nodes[end] = points[0], points[-1]
        geometries[ref] = points
        base = dict(sourceSegmentId=ref, geometryRef=ref,
                    lengthM=length if length is not None else sum(dist(a, b) for a, b in pairwise(points)),
                    modeAccess="allowed", directionEvidence=("station-membership" if "stationObject" in facts else
                        "road-walking-assumption" if mode == "WALK" else "exported-stop-order"),
                    name=name, mode=mode, level="", **facts)
        edges.append(dict(base, id=ref+":f", fromNode=start, toNode=end, reverse=False))
        if reverse:
            edges.append(dict(base, id=ref+":b", fromNode=end, toNode=start, reverse=True))

    for ident in sorted(used_stops):
        stop = stops.get(ident)
        if stop is None:
            continue
        pos = [stop.position.x, stop.position.y, stop.position.z]
        if not all(isfinite(v) for v in pos):
            continue
        node = "stop:"+ident
        nodes[node] = pos
        if not roads:
            continue
        point = Point(pos[0], pos[2])
        index = int(tree.nearest(point))
        # 站台到道路的短连接只表示出入口接驳；其余步行均走道路。
        if road_shapes[index].distance(point) > 300:
            continue
        best = project(pos, index)
        # 平面交叠的上下层道路仍是独立路网。仅比较可能更近的三维投影。
        for candidate in tree.query(point, predicate="dwithin", distance=min(300.0, best[0])):
            if candidate != index:
                best = min(best, project(pos, int(candidate)))
        _, index, offset, snapped = best
        road = roads[index]
        total = road_offsets[index][-1]
        anchor = road["fromNode"] if offset == 0 else road["toNode"] if offset == total else "access:"+ident
        anchors.setdefault(index, []).append((offset, anchor, snapped))
        add("access:"+ident, anchor, node, [snapped, pos], mode="ACCESS", reverse=True)

    for index, road in enumerate(roads):
        points, cuts = road["points"], anchors.get(index)
        if not cuts:
            add(f"walk:{road['id']}:0", road["fromNode"], road["toNode"], points,
                name=road["name"], length=road["lengthM"], reverse=True, roadMode=road["mode"])
            continue
        offsets = road_offsets[index]
        cuts.extend([(0.0, road["fromNode"], points[0]), (offsets[-1], road["toNode"], points[-1])])
        cuts.sort()
        for part, ((a, start, first), (b, end, last)) in enumerate(pairwise(cuts)):
            if start == end and a == b:
                continue
            # 重合站台保留不同节点及其间的零长度连接。
            add(f"walk:{road['id']}:{part}", start, end, _section(points, offsets, a, b, first, last),
                name=road["name"], length=b-a, reverse=True, roadMode=road["mode"])

    result = {"nodes": nodes, "geometries": geometries, "edges": edges, "stationObjects": {},
              "costModel": {"id": "transit-roads-v3", "timeModel": deepcopy(TIME_MODEL), "preferences": {
                  key: dict(value) for key, value in TRANSIT_PREFERENCES.items()}}}
    if not used_stops:
        return result

    result["stationObjects"] = _station_objects(document, stops, nodes)
    for owner, obj in result["stationObjects"].items():
        platforms = obj["platforms"]
        center = [sum(nodes["stop:"+s][i] for s in platforms) / len(platforms) for i in range(3)]
        for ident in platforms:
            # 设施成员关系只证明站内连通，站台到中心的直线不是实测步行距离。
            add(f"inside:{owner}:{ident}", "facility:"+owner, "stop:"+ident,
                [center, nodes["stop:"+ident]], mode="ACCESS", reverse=True, length=0.0, stationObject=owner)

    lines = {line.id: line for line in document.transit_lines}
    networks = {segment.id: segment for segment in document.networks}
    path_cache = {}
    for route in document.routes:
        line = lines.get(route.line_id)
        if line is None:
            continue
        index_by_node = None
        if route.legs is not None:
            pairs = [(leg.from_stop_index, leg.to_stop_index, leg.path_segment_ids) for leg in route.legs]
        else:
            closed = route.is_closed
            if cs1:
                definition = type_def(line.kind)
                index_by_node = track_path_index(view, definition.line_network, path_cache) if definition else {}
                if not closed:
                    source_nodes = [stops[str(s)].network_node_id for s in route.stop_ids if str(s) in stops]
                    closed = len(source_nodes) == len(route.stop_ids) and has_stop_line_closure(view, source_nodes, line.kind)
            pairs = [(i, i+1, []) for i in range(len(route.stop_ids)-1)]
            if closed and len(route.stop_ids) > 1 and route.stop_ids[-1] != route.stop_ids[0]:
                pairs.append((len(route.stop_ids)-1, 0, []))
        for index, (a, b, path) in enumerate(pairs):
            if not (0 <= a < len(route.stop_ids) and 0 <= b < len(route.stop_ids)):
                continue
            start, end = "stop:"+str(route.stop_ids[a]), "stop:"+str(route.stop_ids[b])
            if start not in nodes or end not in nodes:
                continue
            points = []
            for sid in path:
                segment = networks.get(sid)
                if segment is None:
                    points = []
                    break
                part = [[p.x, p.y, p.z] for p in segment.geometry.points]
                if not part or (game != "cs2" and points and dist(points[-1], part[0]) > 1):
                    points = []
                    break
                points.extend(part)
            if index_by_node:
                first = stops[str(route.stop_ids[a])]
                last = stops[str(route.stop_ids[b])]
                paths = {tuple(c[2]) for c in index_by_node.get(first.network_node_id, ()) if c[1] == last.network_node_id}
                if not paths:
                    paths = {tuple(reversed(c[2])) for c in index_by_node.get(last.network_node_id, ()) if c[1] == first.network_node_id}
                if len(paths) == 1:
                    chain = next(iter(paths))
                    if all(sid in networks for sid in chain):
                        points = [[p.x, p.y, p.z] for p in track_chain_points(view, chain, first.position)]
            schematic = not points or not all(isfinite(v) for p in points for v in p)
            points = [nodes[start], nodes[end]] if schematic else _trim_ride(points, nodes[start], nodes[end])
            add(f"ride:{route.id}:{index}", start, end, points, mode="RIDE", name=line.name,
                lineId=str(line.id), routeId=str(route.id), fromStopIndex=a,
                toStopIndex=0 if b == len(route.stop_ids)-1 and route.stop_ids[b] == route.stop_ids[0] else b,
                fromStop=stops[str(route.stop_ids[a])].name.text,
                toStop=stops[str(route.stop_ids[b])].name.text,
                transitKind=str(line.kind), schematic=schematic,
                color=("#%02x%02x%02x" % tuple(line.user_color[:3])) if line.user_color else "#7c3aed")
    return result
