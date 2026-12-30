"""Compile display geometry from the full road graph, before any export clipping."""
from collections import defaultdict

from shapely.geometry import LineString, shape

from .preview_geojson import METERS_PER_DEGREE, _line_geometry
from .road_hierarchy import RoadLevel

ARTERIAL = {RoadLevel.HIGHWAY, RoadLevel.MAIN}
LOCAL = {RoadLevel.BRANCH, RoadLevel.SPECIAL}
STREETS = ARTERIAL | LOCAL


def overview_roads(roads):
    """Connect arterial components with short local links, then prune dangling trees."""
    parents = {}

    def root(node):
        parents.setdefault(node, node)
        while node != parents[node]:
            parents[node] = parents[parents[node]]
            node = parents[node]
        return node

    def join(road):
        a, b = root(road.start_node_id), root(road.end_node_id)
        if a == b:
            return False
        parents[b] = a
        return True

    keep = set()
    for road in roads:
        if road.level in ARTERIAL:
            keep.add(road.id)
            join(road)
    if not keep:
        # A small settlement may have only local streets.
        return {r.id for r in roads if r.level in LOCAL}
    terminals = set(parents)
    links = defaultdict(set)
    for road in sorted((r for r in roads if r.level in LOCAL), key=lambda r: (r.length, r.id)):
        if join(road):
            a, b = road.start_node_id, road.end_node_id
            keep.add(road.id)
            links[a].add((road.id, b))
            links[b].add((road.id, a))
    pending = list(links)
    while pending:
        a = pending.pop()
        if a not in terminals and len(links[a]) == 1:
            road_id, b = links[a].pop()
            keep.remove(road_id)
            links[b].remove((road_id, a))
            pending.append(b)
    return keep


def _lines(geometry):
    coords = geometry["coordinates"]
    kind = geometry["type"]
    if kind == "MultiPolygon":
        return [ring for polygon in coords for ring in polygon]
    return [coords] if kind == "LineString" else coords


def _shared_paths(features, tolerance):
    """Simplify in a canonical direction between fixed joins, including casing ends."""
    adjacent = defaultdict(set)
    fixed = set()
    for feature in features:
        for line in _lines(feature["geometry"]):
            points = list(map(tuple, line))
            fixed.update((points[0], points[-1]))
            for a, b in zip(points, points[1:]):
                adjacent[a].add(b)
                adjacent[b].add(a)
    fixed.update(p for p, neighbours in adjacent.items() if len(neighbours) != 2)

    def reduce_line(line):
        points = list(map(tuple, line))
        start = 0
        result = [points[0]]
        for end, point in enumerate(points[1:], 1):
            if point not in fixed:
                continue
            if end == start + 1:
                result.append(point)
            else:
                direction = 1 if points[start] <= point else -1
                span = LineString(points[start:end + 1][::direction])
                result.extend(list(span.simplify(tolerance).coords)[::direction][1:])
            start = end
        return result

    for feature in features:
        geometry = feature["geometry"]
        kind = geometry["type"]
        coords = geometry["coordinates"]
        if kind == "MultiPolygon":
            simple = [[reduce_line(ring) for ring in polygon] for polygon in coords]
        elif kind == "LineString":
            simple = reduce_line(coords)
        else:
            simple = [reduce_line(line) for line in coords]
        candidate = {"type": kind, "coordinates": simple}
        if sum(map(len, _lines(candidate))) >= sum(map(len, _lines(geometry))):
            continue
        if "Polygon" in kind:
            rings = _lines(candidate)
            if any(len(ring) < 4 for ring in rings) or not shape(candidate).is_valid:
                continue
        feature["lod"]["middle"] = candidate


def compile_roads(scene, order, features):
    overview = overview_roads(scene.roads)
    seen = set()
    for feature in features:
        p = feature["properties"]
        feature["lod"] = lod = {}
        if p["geometryRole"] == "road-boundary":
            continue
        road = scene.roads_by_id[p["roadId"]]
        index = p.get("fragmentIndex", 0)
        key = (road.id, index)
        if key in seen or road.level not in STREETS:
            continue
        seen.add(key)
        # The same painted fragment may own several colours but only one axis.
        if p["geometryRole"] == "road-surface":
            pieces = order.pieces[road.id]
            axis = _line_geometry(pieces[index].points if len(pieces) > 1 else road.points)
        else:
            axis = feature["geometry"]
        line = LineString(axis["coordinates"])
        lod["district"] = {"type": "LineString", "coordinates":
                           list(line.simplify(4 / METERS_PER_DEGREE).coords)}
        if road.id in overview or any(i in overview for i in p.get("roadIds", ())):
            lod["overview"] = {"type": "LineString", "coordinates":
                               list(line.simplify(11 / METERS_PER_DEGREE).coords)}
    _shared_paths(features, 3.4 / METERS_PER_DEGREE)
