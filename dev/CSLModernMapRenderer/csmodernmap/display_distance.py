"""Display-only zoom thresholds for smooth HTML. Never trim the search or routing data."""
from collections import defaultdict
from heapq import heappop, heappush
import json

from .preview_geojson import METERS_PER_DEGREE


# At zoom 12 include larger footprints and towers even in the city overview.
_CUTS = [(0 if z == 12 else z, pixels * (360 / (512 * 2**z))**2, height)
         for z, pixels, height in ((12, 2, 60), (13, 6, 45), (14, 12, 30))]


def _building_zoom(feature, landmarks):
    p = feature["properties"]
    shape = feature["geometry"]
    category = p["categoryId"] or ""
    zoned = category.startswith("ZONEDBUILDING_TITLE[") or (
        category.startswith("Assets.NAME[") and p["role"] in {"RESIDENTIAL", "COMMERCIAL", "OFFICE"})
    if (shape["type"] != "Polygon" or not zoned or p.get("placeBuildingId") is not None
            or p["category"] in {"public", "publictransport", "industrial", "green"}
            or p["nameSource"] == "custom" or p["semanticLevel"] != "BUILDING"
            or p["parentPoiId"] or p.get("innerDepth") or p["buildingId"] in landmarks
            or p["role"] in {"TRANSIT_STATION", "AIRPORT"} or p["height_m"] is None):
        return 0
    # Use the outer ring as a conservative bound, also for clipped polygons.
    ring = shape["coordinates"][0]
    x, y = ring[0]
    area = abs(sum((a-x)*(d-y) - (b-y)*(c-x)
                   for (a, b), (c, d) in zip(ring, ring[1:]))) / 2
    return next((z for z, limit, height in _CUTS if area >= limit or p["height_m"] >= height), 15)


def tag_detail(sources, *, road_detail):
    def features(key):
        layer = sources.get(key + ".geojson")
        return layer["features"] if layer is not None else ()

    landmarks = {p["sourceId"] for f in features("pois") if (p := f["properties"])["sourceKind"] == "building"
                 and any(z <= 14 for z in p["visibleZooms"])}
    tagged = False
    for f in features("buildings"):
        if z := _building_zoom(f, landmarks):
            f["properties"]["minDisplayZoom"] = z
            tagged = True

    # Clipping or disabled navigation removes evidence of connections at the boundary.
    nav = sources.get("navigation.json")
    if not road_detail or not nav or not nav.get("transit") or not features("roads"):
        return tagged
    preview = sources.get("preview3d.json")
    if isinstance(preview, str):
        preview = json.loads(preview)
    bridges = {b["id"] for b in preview["bridges"]} if preview else set()
    levels = _road_levels(features("roads"), nav, features("transit"), bridges)
    for layer, key in (("roads", "roadId"), ("traffic", "segmentId")):
        for f in features(layer):
            p = f["properties"]
            if z := levels.get(p[key]):
                p["minDisplayZoom"] = z
                tagged = True
    return tagged


def _incidence(graph):
    links = defaultdict(set)
    for i, pairs in graph.items():
        for a, b in pairs:
            links[a].add(i)
            links[b].add(i)
    return links


def _road_levels(features, nav, transit, bridges):
    """Hide only whole isolated paths or low-speed chains with a short two-way alternative."""
    from shapely import STRtree
    from shapely.geometry import shape

    roads, surfaces = {}, []
    protected = set(bridges)
    for f in features:
        p = f["properties"]
        i = p["roadId"]
        roads[i] = p
        if p["geometryRole"] == "road-surface":
            surfaces.append((i, shape(f["geometry"])))
        if ":paint:" in f["id"]:
            protected.update((i, p["styleOwnerId"]))
        if (p["rank"] or p.get("fragmentIndex") or p["name"] or p["physicalWidth"] > 16
                or p["level"] not in {"branch", "beautification"}):
            protected.add(i)

    car, walk = defaultdict(set), defaultdict(set)
    length = {}
    for e in nav["edges"]:
        i = int(e["sourceSegmentId"])
        if i not in roads or e["modeAccess"] != "allowed":
            return {}
        car[i].add((e["fromNode"], e["toNode"]))
        length[i] = e["lengthM"]
        if e["speedLimitMps"] is None or e["speedLimitMps"] > 11.2:
            protected.add(i)
    for e in nav["transit"]["edges"]:
        if e["mode"] == "WALK":
            i = int(e["sourceSegmentId"].split(":")[1])
            walk[i].add((e["fromNode"], e["toNode"]))

    nodes, foot = _incidence(car), _incidence(walk)
    ends = {i: min(pairs) for i, pairs in car.items()}
    both = {i for i, (a, b) in ends.items() if a != b and car[i] == {(a, b), (b, a)}}
    protected.update(i for i in car if i not in both or walk.get(i) != car[i])
    raised = bridges | {i for i, p in roads.items() if p["mode"] != "ground"}
    important = raised | {i for i, p in roads.items() if p["level"] in {"main", "highway"}}
    protected.update(important)
    for links in nodes.values():
        if links & important:
            protected.update(links)

    tree = STRtree([g for _, g in surfaces])
    touch = defaultdict(set)
    for i, g in surfaces:
        if i in car and i not in raised:
            continue
        for idx in tree.query(g, predicate="dwithin", distance=.15 / METERS_PER_DEGREE):
            j = surfaces[idx][0]
            if i != j:
                touch[i].add(j)
                touch[j].add(i)
    for i in raised:
        protected.update(touch[i])
    for route in transit:
        if route["properties"]["kind"] == "bus":
            hits = tree.query(shape(route["geometry"]), predicate="dwithin", distance=1 / METERS_PER_DEGREE)
            protected.update(surfaces[k][0] for k in hits)

    levels = {}
    # Non-driving paths are eligible only when the entire connected group is isolated.
    todo = roads.keys() - car.keys()
    while todo:
        start = todo.pop()
        group, stack = {start}, [start]
        while stack:
            i = stack.pop()
            adjacent = touch[i].copy()
            for u, v in walk.get(i, ()):
                adjacent.update(foot[u], foot[v])
            more = adjacent & todo
            todo -= more
            group.update(more)
            stack.extend(more)
        if group & protected or any(touch[i] - group for i in group):
            continue
        if any(foot[u] - group or foot[v] - group for i in group for u, v in walk.get(i, ())):
            continue
        width = max(roads[i]["physicalWidth"] for i in group)
        if width <= 8:
            levels.update(dict.fromkeys(group, 13 if width > 6 else 14 if width > 3 else 15))

    # Follow degree-two nodes to the next junction. Never break a chain in the middle.
    paths, seen = [], set()
    for a, links in sorted(nodes.items()):
        if len(links) < 3:
            continue
        for i in sorted(links):
            chain, v = [], a
            while i not in seen:
                seen.add(i)
                chain.append(i)
                x, y = ends[i]
                v = y if v == x else x
                if len(nodes[v]) != 2 or foot[v] - nodes[v]:
                    break
                i, = nodes[v] - {i}
            if (v != a and len(nodes[v]) >= 3 and not protected.intersection(chain)
                    and all(roads[j]["level"] == "branch" for j in chain)):
                paths.append((sum(length[j] for j in chain), a, v, chain))

    def connected(a, b, limit):
        dist, queue = {a: 0}, [(0, a)]
        while queue:
            d, v = heappop(queue)
            if v == b:
                return True
            if d > dist[v]:
                continue
            for i in nodes[v]:
                if i in hidden or i not in both or not car[i] <= walk[i]:
                    continue
                x, y = ends[i]
                w = x if v == y else y
                nd = d + length[i]
                if nd <= limit and nd < dist.get(w, float("inf")):
                    dist[w] = nd
                    heappush(queue, (nd, w))
        return False

    paths.sort()
    hidden, selected = set(), []
    for maximum, limit, high, low in ((160, 400, 120, 85), (650, 900, 200, 100)):
        for metres, a, b, chain in paths:
            if metres > maximum:
                break
            if chain[0] in hidden:
                continue
            hidden.update(chain)
            if (min(len(nodes[a]-hidden), len(nodes[b]-hidden), len(foot[a]-hidden), len(foot[b]-hidden)) >= 2
                    and connected(a, b, limit)):
                selected.append((a, b, chain, limit, 13 if metres > high else 14 if metres > low else 15))
            else:
                hidden.difference_update(chain)
    # Later selections may have lengthened earlier alternatives.
    for a, b, chain, limit, z in selected:
        if connected(a, b, limit):
            levels.update(dict.fromkeys(chain, z))
        else:
            hidden.difference_update(chain)
    return levels
