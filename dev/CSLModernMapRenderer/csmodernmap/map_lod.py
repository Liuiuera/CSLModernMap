"""Compile display geometry from the full road graph, before any export clipping."""
from collections import defaultdict

from shapely.geometry import LineString

from .preview_geojson import METERS_PER_DEGREE, _line_geometry, _road_style_key
from .road_hierarchy import ROAD_LEVEL_RANK, RoadLevel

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


def compile_road_axes(scene, features):
    """Use whole source roads at each browsing scale and reuse their inspection IDs."""
    keep = overview_roads(scene.roads)
    feature_ids = {}
    for feature in features:
        props = feature["properties"]
        if props["geometryRole"] == "road-boundary":
            continue
        for road_id in props.get("roadIds", (props["roadId"],)):
            feature_ids.setdefault(road_id, props["featureId"])

    tiers = {"overview": [], "district": [], "middle": []}
    for road in scene.roads:
        feature_id = feature_ids.get(road.id)
        if road.id not in keep and feature_id is None:
            continue
        axis = _line_geometry(road.points)
        if axis is None:
            continue
        line = LineString(axis["coordinates"])
        props = {
            "featureId": feature_id or f"road-overview:{road.id}",
            "roadId": road.id, "level": road.level.value, "mode": road.mode,
            "geometryRole": "road-axis", "styleKey": _road_style_key(road),
            "sortKey": ROAD_LEVEL_RANK[road.level],
        }
        enabled_tiers = {
            "overview": road.id in keep,
            "district": feature_id is not None and road.level in STREETS,
            "middle": feature_id is not None,
        }
        for tier, tolerance in (("overview", 11), ("district", 4), ("middle", 1.5)):
            if not enabled_tiers[tier]:
                continue
            geometry = {"type": "LineString",
                        "coordinates": list(line.simplify(tolerance / METERS_PER_DEGREE).coords)}
            tiers[tier].append({
                "type": "Feature", "geometry": geometry,
                "properties": dict(props, physicalWidth=float(road.width)) if tier == "middle" else props,
            })
    return tiers
