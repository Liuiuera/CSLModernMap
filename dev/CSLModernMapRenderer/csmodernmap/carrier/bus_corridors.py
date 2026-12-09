"""公交有向站间轨迹、共享走廊与并排线带。几何坐标为游戏 (X, Z, 高程)。"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import groupby, pairwise
import math

import numpy as np
import shapely as sh
from shapely.geometry import LineString
from shapely.ops import substring

from ..cmm import GeomKind, StopKey
from ..path_model import bounded_offset
from ..services.transit.geometry import GeometryResult, WorldPoint
from .bus_ordering import order_corridors, port_angle
from .rail_graph import RailGraph, Unresolved, trace_of, xyz


@dataclass(frozen=True)
class BusTraversal:
    corridor_id: int
    forward: bool
    slot_index: int  # 相对走廊的规范方向，返程也占同一物理槽位。
    slot_count: int


@dataclass
class BusLeg:
    start_index: int
    end_index: int
    refs: tuple
    reason: str = ""
    path: list[BusTraversal] = field(default_factory=list)


@dataclass
class BusRoute:
    line_id: int
    route_id: int
    stop_ids: tuple
    legs: list[BusLeg]

    def consecutive(self, first, second):
        return (first.end_index == second.start_index or
                (second is self.legs[0] and first is self.legs[-1]
                 and self.stop_ids[first.end_index] == self.stop_ids[second.start_index]))


@dataclass
class BusCorridor:
    start: str
    end: str
    road_id: int | None
    axis: tuple
    order: tuple


def _polar(origin, angle, radius):
    return origin[0] + math.cos(angle) * radius, origin[1] + math.sin(angle) * radius


def _lane_shapes(edges, gap):
    """在节点边界留出端口，转向连接的交叉与排序器的圆周顺序一致。"""
    curves = [LineString(edge.axis) for edge in edges]
    incident = defaultdict(list)
    for i, edge in enumerate(edges):
        incident[edge.start].append(i)
        incident[edge.end].append(i)
    ports, radii = {}, {}
    for node, neighbors in incident.items():
        ordered = sorted((port_angle(edges[i], node) % math.tau, i) for i in neighbors)
        # 从最大角间隙展开圆周，给切向重合的相邻走廊各自留出角度。
        gaps = [(ordered[(i + 1) % len(ordered)][0] - a) % math.tau
                for i, (a, _) in enumerate(ordered)]
        cut = 1 + gaps.index(max(gaps))
        ordered = ordered[cut:] + [(a + math.tau, i) for a, i in ordered[:cut]]
        middle = sum(a for a, _ in ordered) / len(ordered)
        angles = [.88 * a + .12 * (middle + (k - (len(ordered) - 1) / 2) * math.tau / len(ordered))
                  for k, (a, _) in enumerate(ordered)]
        radius = min(.28 * min(curves[i].length for i in neighbors),
                     gap * (1.4 + .55 * max(len(edges[i].order) for i in neighbors)))
        radii[node] = radius
        straight = (len(neighbors) == 2 and set(edges[neighbors[0]].order) == set(edges[neighbors[1]].order)
                    and math.cos(angles[0] - angles[1]) < -.65)
        if straight:
            direction = math.atan2(math.sin(angles[0]) - math.sin(angles[1]),
                                   math.cos(angles[0]) - math.cos(angles[1]))
        for k, (_, i) in enumerate(ordered):
            edge = edges[i]
            origin = edge.axis[0 if edge.start == node else -1]
            count = len(edge.order)
            offsets = [j - (count - 1) / 2 for j in range(count)]
            if straight or len(neighbors) == 1:
                angle = direction + k * math.pi if straight else angles[k]
                center = _polar(origin, angle, radius if straight else 0)
                row = [_polar(center, angle + math.pi / 2, j * gap) for j in offsets]
            else:
                near = min((angles[k] - angles[k - 1]) % math.tau,
                           (angles[(k + 1) % len(angles)] - angles[k]) % math.tau)
                step = min(.88 * near / max(1, count - 1), gap / radius)
                row = [_polar(origin, angles[k] + j * step, radius) for j in offsets]
            ports[node, i] = row if edge.start == node else row[::-1]

    lanes = {}
    for i, (edge, curve) in enumerate(zip(edges, curves)):
        inset = gap * .6
        spine = substring(curve, min(curve.length * .4, radii[edge.start] + inset),
                          curve.length - min(curve.length * .4, radii[edge.end] + inset))
        for slot in range(len(edge.order)):
            width = (slot - (len(edge.order) - 1) / 2) * gap
            lanes[i, slot] = [ports[edge.start, i][slot], *bounded_offset(list(spine.coords), width),
                              ports[edge.end, i][slot]]
    return lanes


@dataclass
class BusLayout:
    corridors: list[BusCorridor]
    routes: list[BusRoute]
    before: tuple
    after: tuple
    missing_junctions: tuple = ()

    def recovery_report(self):
        return {
            "missingJunctions": list(self.missing_junctions),
            "originalLines": sorted({route.line_id for route in self.routes
                                     if any(leg.reason or not leg.path for leg in route.legs)}),
        }

    def line_paths(self, gap=None):
        """以米为单位沿规范方向偏移。只在原路线的连续通过处连接槽位。"""
        if not self.corridors:
            return {}
        if gap is None:
            bounds = np.array([point for edge in self.corridors for point in edge.axis])
            gap = max(6.0, min(18.0, float(np.ptp(bounds, axis=0).max()) / 680))

        lanes = _lane_shapes(self.corridors, gap)
        parts = defaultdict(list)
        for route in self.routes:
            previous = previous_node = None
            path = None
            first_path = None
            first_node = None
            for leg in route.legs:
                if not leg.path or (previous and not route.consecutive(previous, leg)):
                    path = previous_node = None
                for hop in leg.path:
                    edge = self.corridors[hop.corridor_id]
                    key = (hop.corridor_id, hop.slot_index)
                    start, end = (edge.start, edge.end) if hop.forward else (edge.end, edge.start)
                    points = lanes[key] if hop.forward else lanes[key][::-1]
                    if path is None or start != previous_node:
                        path = []
                        parts[route.line_id].append(path)
                        if leg is route.legs[0] and first_path is None:
                            first_path, first_node = path, start
                    path.extend(points[1:] if path and path[-1] == points[0] else points)
                    previous_node = end
                previous = leg
            if (path and first_path and previous_node == first_node
                    and route.consecutive(route.legs[-1], route.legs[0])
                    and path[-1] != first_path[0]):
                path.append(first_path[0])
        return dict(parts)

    def line_geometries(self, gap=None):
        """平面显示几何，与渲染器现有裁剪、多部件和标注接口共用。"""
        geometries = {}
        # An incomplete override would erase original geometry still available to
        # the normal renderer. Both preview and PNG keep that complete line.
        original_lines = set(self.recovery_report()["originalLines"])
        for line, paths in self.line_paths(gap).items():
            if line in original_lines:
                continue
            parts = tuple(tuple(WorldPoint(x, 0., z) for x, z in path) for path in paths)
            geometries[line] = GeometryResult(GeomKind.PATH_CHAIN, points=parts[0], parts=parts)
        return geometries


def _read_routes(document, model, native):
    directed = defaultdict(set)
    if not native:
        for record in document.networks:
            if record.is_stop_line and record.transit_for == "BUS":
                directed[record.start_id, record.end_id].add(tuple(record.path_segment_ids))
    routes = []
    for line in model.lines:
        if line.kind != "BUS":
            continue
        for route in sorted(document.routes_of_line(line.id), key=lambda r: r.id):
            ids = tuple(route.stop_ids)
            if route.legs is not None:
                legs = [BusLeg(leg.from_stop_index, leg.to_stop_index, tuple(leg.path_segment_ids))
                        for leg in route.legs]
            else:
                nodes = [document.stop(i).network_node_id for i in ids]
                pairs = list(pairwise(range(len(ids))))
                if len(ids) > 1 and ids[-1] != ids[0] and (
                        route.is_closed or (nodes[-1], nodes[0]) in directed):
                    pairs.append((len(ids) - 1, 0))
                legs = []
                for a, b in pairs:
                    records = directed.get((nodes[a], nodes[b]), ())
                    if len(records) == 1:
                        legs.append(BusLeg(a, b, next(iter(records))))
                    else:
                        reason = "conflicting_directed_paths" if records else "no_directed_record"
                        legs.append(BusLeg(a, b, (), reason))
            routes.append(BusRoute(line.id, route.id, ids, legs))
    return routes


def _road_parts(document, routes, nodes):
    refs = {ref for route in routes for leg in route.legs for ref in leg.refs}
    graph = RailGraph(document, "ROAD", edge_ids=refs)
    walks = []
    offsets = defaultdict(set)
    for route in routes:
        for leg in route.legs:
            if leg.reason:
                continue
            try:
                ids = [key for key, _ in groupby(leg.refs)]
                if any(key not in graph.edges for key in ids):
                    raise Unresolved("missing_or_nonroad_reference")
                a, b = (xyz(document.stop(route.stop_ids[i]).position)
                        for i in (leg.start_index, leg.end_index))
                walk = graph.walk(ids, a, b)
                for (first, _, hi), (second, lo, _) in pairwise(walk):
                    if math.dist(graph.edges[first].interpolate(hi).coords[0],
                                 graph.edges[second].interpolate(lo).coords[0]) > 2:
                        raise Unresolved("geometry_gap_on_road_chain")
            except Unresolved as error:
                leg.reason = error.reason
                continue
            walks.append((route.line_id, leg, walk))
            for edge, lo, hi in walk:
                offsets[edge].update((lo, hi))

    cuts = {}
    for edge, distances in offsets.items():
        curve = graph.edges[edge]
        start, end = graph.ends[edge]
        chain = [(0., f"n{start}")]
        for at in sorted(distances):
            if chain[-1][0] + .05 < at < curve.length - .05:
                chain.append((at, f"r{edge}@{at:.5f}"))
        chain.append((curve.length, f"n{end}"))
        for at, node in chain:
            nodes[node] = curve.interpolate(at).coords[0]
        cuts[edge] = chain

    for line, leg, walk in walks:
        for edge, lo, hi in walk:
            chain = cuts[edge]
            a, b = (min(range(len(chain)), key=lambda i: abs(chain[i][0] - at)) for at in (lo, hi))
            section = chain[a:b + 1] if a <= b else chain[b:a + 1][::-1]
            for (start, u), (end, v) in pairwise(section):
                yield line, leg, u, v, substring(graph.edges[edge], start, end), edge


def _compatible(a, b):
    if max(a.length, b.length) > 1.35 * min(a.length, b.length) + 6:
        return False
    if sh.hausdorff_distance(a, b, densify=.25) > 40:
        return False
    for source, target in ((a, b), (b, a)):
        distances = np.linspace(0, source.length, 1 + math.ceil(source.length / 12))
        p = sh.line_interpolate_point(source, distances)
        q = sh.line_interpolate_point(target, sh.line_locate_point(target, p))
        if np.max(np.abs(sh.get_z(p) - sh.get_z(q))) > 6:
            return False
    return True


def _trace_cuts(trace, start, end, names, points, tree):
    # 按原轨迹的短区间投影，同一站台在一圈行程中可能被经过多次。
    coords = np.asarray(trace.coords)
    parts = sh.linestrings(np.stack((coords[:-1], coords[1:]), axis=1))
    distances = np.r_[0., np.cumsum(sh.length(parts))]
    segment, marker = tree.query(parts, predicate="dwithin", distance=23)
    offsets = sh.line_locate_point(parts[segment], points[marker])
    projected = sh.line_interpolate_point(parts[segment], offsets)
    candidates = defaultdict(list)
    for i, at, gap, height in zip(marker, distances[segment] + offsets,
                                  sh.distance(projected, points[marker]),
                                  abs(sh.get_z(projected) - sh.get_z(points[marker]))):
        if height <= 6 and 18 < at < trace.length - 18:
            candidates[names[i]].append((at, gap))
    hits = []
    for name, records in candidates.items():
        visits = []
        for at, gap in sorted(records):
            if not visits or at - visits[-1][-1][0] > 35:
                visits.append([])
            visits[-1].append((at, gap))
        for visit in visits:
            at, gap = min(visit, key=lambda item: item[1])
            if (name == start and at < 50) or (name == end and trace.length - at < 50):
                continue
            hits.append((name.startswith("j"), gap, name, at))
    chosen = []
    for _, _, name, at in sorted(hits):
        if all(abs(at - old) > 22 for old, _ in chosen):
            chosen.append((at, name))
    return [(0., start), *sorted(chosen), (trace.length, end)]


def _native_parts(document, model, routes, nodes, missing_junctions):
    stations = {key: station for station in model.stations for key in station.member_stop_keys}
    stop_nodes = {}
    for ident in sorted({i for route in routes for i in route.stop_ids}):
        stop = document.stop(ident)
        position = xyz(stop.position)
        station = stations.get(str(StopKey(ident, stop.kind, "cs2-stop")))
        if station is not None and math.dist(xyz(station.position), position) <= 21:
            node, position = str(station.id), xyz(station.position)
        else:
            node = f"p{ident}"
        nodes[node] = position
        stop_nodes[ident] = node
    if not stop_nodes:
        return
    degree = Counter(n for edge in document.networks if edge.kind == "ROAD"
                     for n in (edge.start_id, edge.end_id))
    for ident, count in degree.items():
        if count >= 3:
            node = document.node(ident)
            if node is None:
                missing_junctions.append(ident)
                continue
            nodes[f"j{ident}"] = xyz(node.pos)
    names = list(nodes)
    points = sh.points(list(nodes.values()))
    tree = sh.STRtree(points)
    for route in routes:
        for index, leg in enumerate(route.legs):
            if leg.reason:
                continue
            try:
                trace = trace_of(document, leg.refs, "BUS")
            except Unresolved as error:
                leg.reason = error.reason
                continue
            ends = [stop_nodes[route.stop_ids[i]] for i in (leg.start_index, leg.end_index)]
            cuts = _trace_cuts(trace, *ends, names, points, tree)
            for (lo, u), (hi, v) in pairwise(cuts):
                if u == v:
                    mid = (lo + hi) / 2
                    loop = f"loop/{route.route_id}/{index}/{lo}"
                    nodes[loop] = trace.interpolate(mid).coords[0]
                    yield route.line_id, leg, u, loop, substring(trace, lo, mid), None
                    lo, u = mid, loop
                yield route.line_id, leg, u, v, substring(trace, lo, hi), None


def _joins(routes, edges, walks):
    joins = defaultdict(set)

    def join(line, incoming, outgoing):
        a, forward = incoming
        b, onward = outgoing
        node = edges[a].end if forward else edges[a].start
        if a != b and node == (edges[b].start if onward else edges[b].end):
            joins[node].add((line, min(a, b), max(a, b)))

    for route in routes:
        for i, leg in enumerate(route.legs):
            path = walks[id(leg)]
            for a, b in pairwise(path):
                join(route.line_id, a, b)
            following = route.legs[(i + 1) % len(route.legs)]
            onward = walks[id(following)]
            if path and onward and route.consecutive(leg, following):
                join(route.line_id, path[-1], onward[0])
    return joins


def build_bus_corridors(document, model):
    """只处理模型中已启用的公交。按源 route 和停靠下标保留所有有向区间。"""
    if not any(line.kind == "BUS" for line in model.lines):
        return BusLayout([], [], (0, 0), (0, 0))
    native = document.metadata.origin.game.casefold() == "cs2"
    routes = _read_routes(document, model, native)
    nodes = {}
    missing_junctions = []
    parts = (_native_parts(document, model, routes, nodes, missing_junctions)
             if native else _road_parts(document, routes, nodes))
    buckets = defaultdict(list)
    walks = defaultdict(list)
    edges, members, owners = [], [], []
    for line, leg, u, v, shape, road in parts:
        forward = (nodes[u][:2], u) < (nodes[v][:2], v)
        if not forward:
            u, v, shape = v, u, sh.reverse(shape)
        bucket = buckets[u, v, road]
        index = next((i for i in bucket if road is not None or
                      all(_compatible(shape, other) for other in members[i])), None)
        if index is None:
            index = len(edges)
            bucket.append(index)
            edges.append(BusCorridor(u, v, road, (), ()))
            members.append([])
            owners.append(set())
        if native or not members[index]:
            members[index].append(shape)
        owners[index].add(line)
        walks[id(leg)].append((index, forward))

    for edge, shapes, lines in zip(edges, members, owners):
        raw = sorted(shapes, key=lambda p: p.length)[len(shapes) // 2]
        coords = [p[:2] for p in raw.coords]
        for idx, node in ((0, edge.start), (-1, edge.end)):
            if math.dist(coords[idx], nodes[node][:2]) <= 40:
                coords[idx] = nodes[node][:2]
        simple = LineString(coords).simplify(12, preserve_topology=False)
        edge.axis = tuple(simple.coords if simple.length else sh.force_2d(raw).coords)
        edge.order = tuple(sorted(lines))
    before, after = order_corridors(edges, _joins(routes, edges, walks))
    for route in routes:
        for leg in route.legs:
            for index, forward in walks[id(leg)]:
                order = edges[index].order
                leg.path.append(BusTraversal(index, forward, order.index(route.line_id), len(order)))
    return BusLayout(edges, routes, before, after, tuple(missing_junctions))


def bus_warning(report):
    """One nonfatal summary shared by preview and completed PNG exports."""
    from ..i18n import tr
    nodes = len(report.get("missingJunctions", ()))
    lines = len(report.get("originalLines", ()))
    if nodes or lines:
        return tr("gui.transit.bus_corridor_recovery", nodes=nodes, lines=lines)
    return None
