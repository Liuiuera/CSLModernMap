"""从原生道路身份编译米制导航数据。"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from copy import deepcopy
from math import dist, isfinite

from ...cmm import RoadLevel

SCHEMA_VERSION = 1
DURATION_MODEL = "car-speed-traffic-v2"
NON_HIGHWAY_LEVELS = {RoadLevel.MAIN.value, RoadLevel.BRANCH.value,
                     RoadLevel.SPECIAL.value, RoadLevel.BEAUTIFICATION.value}
KNOWN_ROAD_LEVELS = NON_HIGHWAY_LEVELS | {RoadLevel.HIGHWAY.value}
SOFT_PREFERENCE_CAPABILITIES = {"preferHighways": "roadLevels", "preferMainRoads": "roadLevels",
                                "avoidCongestion": "directionalTraffic"}
COST_MODEL = {"id": "car-balanced-v1", "referenceSpeedMps": 50 / 3.6,
              "nonHighwayLevels": sorted(NON_HIGHWAY_LEVELS),
              "congestionWeight": 4.0,
              "roadLevelFactors": {"HIGHWAY": 1.0, "MAIN": 1.05, "BRANCH": 1.15},
              "drivingPreferences": {"highwayFactor": .9, "mainRoadFactor": .88, "congestionWeight": 10.0}}


def _driving_coverage(edges):
    has_road_levels = False
    traffic = speed = legacy_speed = 0
    for edge in edges:
        if not edge["id"].startswith("road:") or edge["modeAccess"] != "allowed":
            continue
        has_road_levels |= edge.get("level") in KNOWN_ROAD_LEVELS
        traffic += edge.get("congestion") is not None
        speed += edge.get("speedLimitMps") is not None
        legacy_speed += edge.get("speedSource") == "cs1-prefab-legacy"
    levels = "available" if has_road_levels else "missing"
    return ({"roadLevels": levels, "avoidHighways": levels,
             "directionalTraffic": "available" if traffic else "missing",
             "speedModel": "available" if speed else "missing"},
            {"trafficDirections": traffic, "speedLimitDirections": speed, "legacySpeedDirections": legacy_speed})


def _positive_speed(value):
    return (float(value) if isinstance(value, (float, int)) and not isinstance(value, bool)
            and isfinite(value) and value > 0 else None)


def _driving_facts(document):
    from ...traffic import TrafficSnapshot

    traffic = document.traffic
    if isinstance(traffic, dict):
        traffic = TrafficSnapshot.from_dict(traffic)
    if traffic is None:
        return {}, {}
    congestion, legacy_limits = {}, {}
    for segment in traffic.segments:
        ref = str(segment.segment_id)
        for direction, value in segment.directional_congestion().items():
            congestion[ref, direction == "Backward"] = value
        if document.metadata.origin.game == "cs1" and traffic.schema_version in ("1.1", "1.2"):
            # 已知旧 CS1 契约保存预设的游戏单位，不含 TM:PE 覆盖限速。
            for lane in segment.lanes:
                speed = _positive_speed(lane.max_speed)
                if not lane.is_vehicle or speed is None:
                    continue
                for reverse, direction in ((False, "Forward"), (True, "Backward")):
                    if lane.direction in (direction, "Both"):
                        key = ref, reverse
                        legacy_limits[key] = max(legacy_limits.get(key, 0), speed * 50 / 3.6)
    return congestion, legacy_limits


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False).encode("utf-8")).hexdigest()[:24]


def compile_navigation(document) -> dict:
    congestion, legacy_limits = _driving_facts(document)
    nodes = {str(node.id): [node.pos.x, node.pos.y, node.pos.z]
             for node in document.nodes}
    duplicate_nodes = {str(key) for key, count in Counter(
        node.id for node in document.nodes).items() if count > 1}
    duplicate_segments = {key for key, count in Counter(
        road.id for road in document.networks).items() if count > 1}
    excluded = Counter()
    geometries, edges, walking_roads = {}, [], []
    parent = {}

    def component(node):
        parent.setdefault(node, node)
        root = node
        while parent[root] != root:
            root = parent[root]
        while parent[node] != node:
            previous = node
            node = parent[node]
            parent[previous] = root
        return root

    road_count = direction_known = access_known = 0
    for road in sorted(document.networks, key=lambda item: item.id):
        if str(road.kind) != "ROAD":
            continue
        road_count += 1
        start, end = str(road.start_id), str(road.end_id)
        if road.id in duplicate_segments or start in duplicate_nodes or end in duplicate_nodes:
            excluded["duplicate_identity"] += 1
            continue
        if start not in nodes or end not in nodes:
            excluded["missing_endpoint"] += 1
            continue
        points = []
        for point in road.geometry.points:
            xyz = [point.x, point.y, point.z]
            if not points or xyz != points[-1]:
                points.append(xyz)
        if len(points) < 2 or not all(isfinite(v) for p in points + [nodes[start], nodes[end]] for v in p):
            excluded["invalid_geometry"] += 1
            continue
        if dist(points[0], nodes[start]) > 1 or dist(points[-1], nodes[end]) > 1:
            excluded["endpoint_geometry_mismatch"] += 1
            continue
        length = sum(dist(a, b) for a, b in zip(points, points[1:]))
        if length <= 0:
            excluded["zero_length"] += 1
            continue
        if road.level != RoadLevel.HIGHWAY:
            walking_roads.append({"id": str(road.id), "fromNode": start, "toNode": end,
                                  "points": points, "name": road.display_name or road.game_name,
                                  "mode": str(road.mode)})
        access = road.car_access
        if not isinstance(access, dict) or not isinstance(access.get("source"), str) or not access["source"]:
            excluded["car_access_unknown"] += 1
            continue
        values = [access.get("forward"), access.get("backward")]
        if any(not isinstance(value, str) or value not in {"allowed", "forbidden", "unknown"} for value in values):
            excluded["invalid_car_access"] += 1
            continue
        direction_known += not any(value == "unknown" for value in values)
        access_known += not any(value == "unknown" for value in values)
        if "allowed" not in values:
            excluded["car_forbidden" if "unknown" not in values else "car_access_unknown"] += 1
            continue
        source_id = str(road.id)
        geometries[source_id] = points
        for reverse, value in enumerate(values):
            if value != "allowed":
                continue
            speed, speed_source = None, None
            if road.car_speed is not None:
                facts = road.car_speed
                if (isinstance(facts, dict) and facts.get("unit") == "m/s"
                        and isinstance(facts.get("source"), str) and facts["source"]):
                    speed = _positive_speed(facts.get("backward" if reverse else "forward"))
                    speed_source = facts["source"] if speed is not None else None
            elif (source_id, bool(reverse)) in legacy_limits:
                speed, speed_source = legacy_limits[source_id, bool(reverse)], "cs1-prefab-legacy"
            jam = congestion.get((source_id, bool(reverse)))
            # 缺限速时速度因子保持中性；不把归一化基准写成道路限速。
            factor = COST_MODEL["referenceSpeedMps"] / speed if speed is not None else 1.0
            factor *= (1 + COST_MODEL["congestionWeight"] * jam**2) if jam is not None else 1.0
            factor *= COST_MODEL["roadLevelFactors"].get(str(road.level), 1.0)
            edges.append({
                "id": f"road:{source_id}:{'b' if reverse else 'f'}",
                "sourceSegmentId": source_id,
                "fromNode": end if reverse else start,
                "toNode": start if reverse else end,
                "geometryRef": source_id, "reverse": bool(reverse), "lengthM": length,
                "modeAccess": "allowed", "directionEvidence": access["source"],
                "name": road.display_name or road.game_name,
                "mode": str(road.mode), "level": road.source_level or "",
                "widthM": float(road.width),
                "congestion": jam, "speedLimitMps": speed, "speedSource": speed_source,
                "recommendedCostPerMeter": factor,
            })
        parent[component(end)] = component(start)
    used = {node for edge in edges for node in (edge["fromNode"], edge["toNode"])}
    nodes = {node: nodes[node] for node in sorted(used)}
    components = {node: component(node) for node in nodes}
    cost_keys = {"congestion", "speedLimitMps", "speedSource", "recommendedCostPerMeter"}
    topology = [{key: value for key, value in edge.items() if key not in cost_keys | {"name"}}
                for edge in edges]
    from .transit import compile_transit
    transit = compile_transit(document, walking_roads)
    transit_topology = {**{k: v for k, v in transit.items() if k != "costModel"}, "edges": [{k: v for k, v in edge.items()
                        if k not in {"name", "fromStop", "toStop", "color"}} for edge in transit["edges"]]}
    graph_revision = _digest([nodes, geometries, topology, transit_topology])
    cost_revision = _digest([COST_MODEL, DURATION_MODEL, transit["costModel"],
        [{key: edge[key] for key in ("id", "level", *sorted(cost_keys))} for edge in edges]])
    snapshot_id = _digest([graph_revision, cost_revision, [edge["name"] for edge in edges],
                           transit, document.metadata.exported_at, document.metadata.origin.to_dict()])

    driving_capabilities, driving_diagnostics = _driving_coverage(edges)

    def coverage(count):
        return "missing" if count == 0 else "complete" if count == road_count else "partial"

    return {
        "routingSchemaVersion": SCHEMA_VERSION,
        "cityId": f"snapshot:{snapshot_id}", "cityIdentity": "snapshot-only",
        "snapshotId": snapshot_id, "graphRevision": graph_revision, "costRevision": cost_revision,
        "costModel": COST_MODEL, "durationModel": DURATION_MODEL,
        "capturedAt": document.metadata.exported_at,
        "coordinates": {"unit": "meter", "axes": "x,y,z;y-up", "projection": "csl-local-v1"},
        "nodes": nodes, "geometries": geometries, "edges": edges, "components": components,
        "transit": transit,
        "capabilities": {**driving_capabilities,
                         "directedRoads": coverage(direction_known), "carAccess": coverage(access_known),
                         "turnRules": "missing", "walkingGraph": "bidirectional-roads",
                         "transitOrder": "exported" if any(e["mode"] == "RIDE" for e in transit["edges"]) else "missing"},
        "diagnostics": {"roadCount": road_count, "nodeCount": len(nodes), "edgeCount": len(edges),
                        "weakComponents": len(set(components.values())), "excluded": dict(excluded),
                        **driving_diagnostics,
                        "ruleScope": "native-car-lanes;turns-and-third-party-overrides-unverified"},
    }


def clip_navigation(package: dict, bounds, *, selected_route=None) -> dict:
    """边界只终止道路，不为切点建立共享路口。"""
    from shapely.geometry import LineString, Point, box

    region = box(bounds[0], bounds[1], bounds[2], bounds[3])
    result = {**package, "nodes": {}, "geometries": {}, "edges": [], "components": {},
              "exportRegion": list(bounds), "rangeLimited": True}
    nodes = package["nodes"]
    geometries = package["geometries"]
    missing_edges = 0
    station_centers = {}
    for owner, obj in package.get("stationObjects", {}).items():
        center = nodes.get("facility:" + owner)
        if center is None:
            continue
        if region.covers(Point(center[0], center[2])):
            station_centers[owner] = center
        else:
            positions = [nodes["stop:" + s] for s in obj["platforms"] if "stop:" + s in nodes]
            inside = [p for p in positions if region.covers(Point(p[0], p[2]))]
            if inside:
                station_centers[owner] = [sum(p[i] for p in inside)/len(inside) for i in range(3)]
    parts_by_ref = {}
    edge_spans = {}
    for ref, xyz in geometries.items():
        spans = []
        traversed = 0.0
        for p, q in zip(xyz, xyz[1:]):
            length = dist(p, q)
            if p[0] == q[0] and p[2] == q[2]:
                clipped_points = [p[:], q[:]] if region.covers(Point(p[0], p[2])) else []
            else:
                line = LineString([(p[0], p[2]), (q[0], q[2])])
                clipped = line.intersection(region)
                clipped_points = []
                if clipped.geom_type == "LineString" and not clipped.is_empty:
                    for coordinate in clipped.coords:
                        t = line.project(Point(coordinate)) / line.length
                        clipped_points.append([p[k] + t*(q[k]-p[k]) for k in range(3)])
            if len(clipped_points) >= 2:
                a = traversed + dist(p, clipped_points[0])
                b = traversed + dist(p, clipped_points[-1])
                if spans and abs(spans[-1][1]-a) <= 1e-7:
                    spans[-1][2].extend(clipped_points[1:])
                    spans[-1] = (spans[-1][0], b, spans[-1][2])
                else:
                    spans.append((a, b, clipped_points))
            traversed += length
        parts_by_ref[ref] = spans
    for edge in package["edges"]:
        ref = edge["geometryRef"]
        original = geometries.get(ref)
        if (original is None or len(original) < 2
                or edge["fromNode"] not in nodes or edge["toNode"] not in nodes):
            missing_edges += 1
            continue
        if "stationObject" in edge:
            owner = edge["stationObject"]
            platform = original[-1]
            if owner not in station_centers or not region.covers(Point(platform[0], platform[2])):
                continue
            center = station_centers[owner]
            stop = edge["fromNode"] if edge["reverse"] else edge["toNode"]
            result["nodes"].update({"facility:"+owner: center, stop: platform})
            result["geometries"][ref] = [center, platform]
            result["edges"].append(edge)
            edge_spans.setdefault(edge["id"], []).append((edge["id"], 0, 1))
            continue
        total = sum(dist(p, q) for p, q in zip(original, original[1:]))
        for index, (a, b, points) in enumerate(parts_by_ref[ref]):
            whole = a <= 1e-7 and b >= total - 1e-7
            # 乘车区间的边界切点不能上下车。
            if not whole and edge["mode"] == "RIDE":
                continue
            part_ref = ref if whole else f"{ref}:clip:{index}"
            edge_id = edge["id"] if whole else f"{edge['id']}:clip:{index}"
            original_start = edge["toNode"] if edge["reverse"] else edge["fromNode"]
            original_end = edge["fromNode"] if edge["reverse"] else edge["toNode"]
            start = original_start if a <= 1e-7 else f"boundary:{part_ref}:start"
            end = original_end if b >= total - 1e-7 else f"boundary:{part_ref}:end"
            result["nodes"].update({start: points[0], end: points[-1]})
            result["geometries"][part_ref] = points
            result["edges"].append({**edge, "id": edge_id,
                "geometryRef": part_ref, "fromNode": end if edge["reverse"] else start,
                "toNode": start if edge["reverse"] else end,
                "lengthM": edge["lengthM"] if whole else sum(dist(p, q) for p, q in zip(points, points[1:]))})
            low, high = ((1-b/total, 1-a/total) if edge["reverse"] else (a/total, b/total)) if total else (0, 1)
            edge_spans.setdefault(edge["id"], []).append((edge_id, low, high))
    result["graphRevision"] = _digest([package["graphRevision"], bounds])
    driving_capabilities, driving_diagnostics = _driving_coverage(result["edges"])
    result["capabilities"] = {**package["capabilities"], **driving_capabilities}
    result["diagnostics"] = {**package["diagnostics"], **driving_diagnostics, "edgeCount": len(result["edges"]),
                              "nodeCount": len(result["nodes"]), "weakComponents": None}
    if "stationObjects" in package:
        result["stationObjects"] = {}
        for owner, obj in package["stationObjects"].items():
            members = [s for s in obj["platforms"] if f"inside:{owner}:{s}" in result["geometries"]]
            if members:
                result["stationObjects"][owner] = {**obj, "platforms": members}
    if "transit" in package:
        network = {**package, **package["transit"]}
        del network["transit"]
        transit_route = isinstance(selected_route, dict) and selected_route.get("costProfile") == "transit"
        clipped = clip_navigation(network, bounds, selected_route=selected_route if transit_route else None)
        result["transit"] = {key: clipped[key] for key in ("nodes", "geometries", "edges", "costModel", "stationObjects") if key in clipped}
        missing_edges += clipped["diagnostics"].get("missingClipEdges", 0)
        if transit_route:
            result["selectedRoute"] = clipped["selectedRoute"]
            selected_route = None
    if missing_edges:
        result["diagnostics"]["missingClipEdges"] = missing_edges
    if selected_route is not None:
        result["selectedRoute"] = _clip_selected_route(package, result, edge_spans, selected_route, bounds)
    return result


def _clip_selected_route(original, clipped, spans, route, bounds):
    if not isinstance(route, dict):
        return None
    geometry, traversals = route.get("geometry"), route.get("traversals")
    if not isinstance(geometry, list) or len(geometry) < 2 or not isinstance(traversals, list):
        return None

    def inside(point):
        return (isinstance(point, list) and len(point) == 3
                and all(type(value) in (int, float) for value in point)
                and bounds[0] <= point[0] <= bounds[2] and bounds[1] <= point[2] <= bounds[3])

    if not all(inside(point) for point in geometry):
        return None
    result = deepcopy(route)
    by_id = {edge["id"]: edge for edge in clipped["edges"]}
    parts = []
    for part in traversals:
        if not isinstance(part, dict) or not isinstance(part.get("edgeId"), str):
            return None
        start, end = part.get("fromFraction"), part.get("toFraction")
        if type(start) not in (int, float) or type(end) not in (int, float) or not 0 <= start < end <= 1:
            return None
        found = [(edge, a, b) for edge, a, b in spans.get(part["edgeId"], [])
                 if a < b and a-1e-9 <= start and end <= b+1e-9]
        if len(found) != 1:
            return None
        edge, a, b = found[0]
        parts.append({"edgeId": edge, "fromFraction": max(0, (start-a)/(b-a)),
                      "toFraction": min(1, (end-a)/(b-a))})
    result["traversals"] = parts
    result["edgeIds"] = [part["edgeId"] for part in parts]
    for key in ("origin", "destination"):
        endpoint = result.get(key)
        if not isinstance(endpoint, dict) or not inside(endpoint.get("position")):
            return None
        snap = endpoint.get("snap")
        if not isinstance(snap, dict) or not inside(snap.get("position")):
            return None
        ref, fraction = snap.get("geometryRef"), snap.get("fraction")
        if type(fraction) not in (int, float) or not 0 <= fraction <= 1:
            return None
        old_edge = next((edge for edge in original["edges"]
                         if edge["geometryRef"] == ref and edge["id"] in spans), None)
        if old_edge is None:
            return None
        old_fraction = 1-fraction if old_edge["reverse"] else fraction
        found = [(edge, a, b) for edge, a, b in spans.get(old_edge["id"], []) if a < b and a <= old_fraction <= b]
        if len(found) != 1:
            return None
        identity, a, b = found[0]
        edge, fraction = by_id[identity], (old_fraction-a)/(b-a)
        snap.update(geometryRef=edge["geometryRef"], fraction=1-fraction if edge["reverse"] else fraction)
        place = endpoint.get("place")
        if place and "geometry" in place:
            from shapely.geometry import box, mapping, shape
            region = box(-bounds[3]/111195, bounds[0]/111195, -bounds[1]/111195, bounds[2]/111195)
            place["geometry"] = mapping(shape(place["geometry"]).intersection(region))
    result["graphRevision"] = clipped["graphRevision"]
    for preference, capability in SOFT_PREFERENCE_CAPABILITIES.items():
        if clipped["capabilities"][capability] == "missing":
            result.pop(preference, None)
    if "candidateId" in result:
        from .transit import candidate_id
        result["candidateId"] = candidate_id(result["graphRevision"], parts)
    result["warningCodes"] = list(dict.fromkeys([*result.get("warningCodes", []), "RANGE_LIMITED"]))
    return result
