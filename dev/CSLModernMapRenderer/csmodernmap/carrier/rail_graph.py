"""Read transit services onto a typed physical rail graph, in game metres (X, Z, height)."""

from collections import defaultdict
from itertools import groupby, pairwise
import math

import numpy as np
import shapely as sh
from shapely.geometry import LineString, Point
from shapely.ops import substring
from ..cmm.transit_domain import StopKey


KINDS = {"METRO": "METRO", "TRAIN": "RAIL", "TRAM": "TRAM", "MONORAIL": "MONORAIL"}
STEP, XY, HEIGHT, ALIGN = 6.0, 16.0, 6.0, 0.80


def xyz(p):
    return (p.x, p.z, p.y)


class Unresolved(ValueError):
    def __init__(self, reason, **details):
        self.reason = reason
        self.details = details
        super().__init__(reason)


def samples(curves, offsets):
    return sh.get_coordinates(sh.line_interpolate_point(curves, offsets), include_z=True)


def tangent(curves, offsets):
    vec = (
        samples(curves, np.minimum(sh.length(curves), offsets + 3))
        - samples(curves, np.maximum(0, offsets - 3))
    )[:, :2]
    return vec / np.maximum(np.linalg.norm(vec, axis=1)[:, None], 1e-9)


class RailGraph:
    def __init__(self, document, kind, *, edge_ids=None):
        self.edges = {}
        self.ends = {}
        self.incident = defaultdict(set)
        self.mode = {}
        records = document.networks if edge_ids is None else (document.network(i) for i in sorted(edge_ids))
        for edge in records:
            if edge is None or edge.kind != kind:
                continue
            u, v = edge.start_id, edge.end_id
            geom = edge.geometry.points
            if len(geom) < 2 or document.node(u) is None or document.node(v) is None:
                continue
            coords = [xyz(p) for p in geom]
            # Both orientations occur in imported data. Orient once in the declared node order.
            a, b = xyz(document.node(u).pos), xyz(document.node(v).pos)
            if math.dist(coords[0], b) + math.dist(coords[-1], a) < math.dist(coords[0], a) + math.dist(
                coords[-1], b
            ):
                coords.reverse()
            curve = LineString(coords)
            if curve.length == 0:
                continue
            self.edges[edge.id] = curve
            self.ends[edge.id] = (u, v)
            self.incident[u].add(edge.id)
            self.incident[v].add(edge.id)
            self.mode[edge.id] = str(edge.mode)
        self.ids = list(self.edges)
        self.curves = np.array(list(self.edges.values()), dtype=object)
        self.tree = sh.STRtree(self.curves)

    def joint(self, a, b):
        shared = set(self.ends[a]).intersection(self.ends[b])
        if len(shared) != 1:
            raise Unresolved("non_unique_joint" if shared else "disconnected", edges=[a, b])
        return shared.pop()

    def walk(self, ids, start, end):
        """Clip terminal edges at the platform/trace. Interior orientation comes from node IDs."""
        if not ids:
            raise Unresolved("empty_path")
        joints = [self.joint(a, b) for a, b in pairwise(ids)]
        result = []
        for i, edge in enumerate(ids):
            u, v = self.ends[edge]
            if u == v:
                raise Unresolved("self_loop_orientation", edge=edge)
            curve = self.edges[edge]
            lo = curve.project(Point(start)) if i == 0 else (0 if joints[i - 1] == u else curve.length)
            hi = (
                curve.project(Point(end))
                if i + 1 == len(ids)
                else (0 if joints[i] == u else curve.length)
            )
            if abs(lo - hi) > 1e-5:
                result.append((edge, lo, hi))
        if not result:
            raise Unresolved("no_traversed_length")
        return result

    def match(self, document, trace, stops, kind):
        offsets = np.linspace(0, trace.length, 1 + math.ceil(trace.length / STEP))
        locations = samples(trace, offsets)
        points = sh.points(locations[:, :2])
        samples_ix, edge_ix = self.tree.query(points, predicate="dwithin", distance=XY)
        if not len(edge_ix):
            raise Unresolved("no_nearby_rail")
        curves = self.curves[edge_ix]
        along = sh.line_locate_point(curves, points[samples_ix])
        feet = samples(curves, along)
        xy = np.linalg.norm(feet[:, :2] - locations[samples_ix, :2], axis=1)
        dz = feet[:, 2] - locations[samples_ix, 2]
        vectors = tangent(curves, along)
        align = np.abs(np.sum(vectors * tangent(trace, offsets)[samples_ix], axis=1))
        scores = xy + 1.6 * abs(dz) + 20 * (1 - align)
        order = np.lexsort((edge_ix, scores, samples_ix))
        groups = np.split(order, np.searchsorted(samples_ix[order], np.arange(1, len(offsets))))
        valid = (abs(dz) <= HEIGHT) & (align >= ALIGN)
        strict = [group[valid[group]] for group in groups]
        winners = [int(group[0]) if len(group) else -1 for group in strict]

        def edge(candidate):
            return self.ids[edge_ix[candidate]]

        for k, group in enumerate(strict):
            if len(group):
                best = group[0]
                for other in group[1:]:
                    if scores[other] - scores[best] > 0.5:
                        break
                    ends = set(self.ends[edge(best)])
                    rivals = set(self.ends[edge(other)])
                    if not ends & rivals or ends == rivals:
                        raise Unresolved("ambiguous_parallel", at_m=float(offsets[k]))
                continue
            candidates = groups[k]
            if k in (0, len(offsets) - 1):
                stop = stops[0 if k == 0 else 1]
                adjacent = strict[1 if k == 0 else -2]
                if (
                    kind == "TRAIN"
                    and "Outside Connection" in (stop.source_raw or "")
                    and len(candidates) == len(adjacent) == 1
                ):
                    j = candidates[0]
                    rail = edge(j)
                    length = self.edges[rail].length
                    node = self.ends[rail][int(along[j] > length / 2)]
                    endpoint = xyz(document.node(node).pos)
                    # CS2 城外站标可恰在唯一尽端轨顶上方 8 米；只豁免这个端点。
                    if (
                        edge(adjacent[0]) == rail
                        and len(self.incident[node]) == 1
                        and min(along[j], length - along[j]) <= 0.02
                        and align[j] >= ALIGN
                        and xy[j] <= 0.02
                        and abs(dz[j] + 8) <= 0.02
                        and math.dist(xyz(stop.position), locations[k]) <= 0.02
                        and math.dist(endpoint[:2], locations[k, :2]) <= 0.02
                        and abs(endpoint[2] - locations[k, 2] - dz[j]) <= 0.02
                    ):
                        winners[k] = j
            else:
                # 只有两个严格样点夹住同一接点时才重估转弯切向，不能跨过第三条分支。
                lo = next((i for i in range(k - 1, max(-1, k - 3), -1) if len(strict[i])), None)
                hi = next((i for i in range(k + 1, min(len(strict), k + 3)) if len(strict[i])), None)
                if lo is not None and hi is not None and hi - lo <= 3:
                    a, b = edge(strict[lo][0]), edge(strict[hi][0])
                    common = set(self.ends[a]) & set(self.ends[b])
                    local = candidates[abs(dz[candidates]) <= HEIGHT]
                    if (
                        a != b
                        and len(common) == 1
                        and len(local) == 2
                        and {edge(j) for j in local} == {a, b}
                    ):
                        (node,) = common
                        if math.dist(xyz(document.node(node).pos)[:2], locations[k, :2]) <= XY:
                            wider = trace_tangent(trace, offsets[k], 12)
                            cosines = abs(vectors[local] @ wider)
                            aligned = local[cosines >= ALIGN]
                            if len(aligned):
                                winners[k] = min(
                                    aligned,
                                    key=lambda j: (
                                        xy[j] + 1.6 * abs(dz[j]) + 20 * (1 - abs(vectors[j] @ wider))
                                    ),
                                )
                            elif wider @ joint_direction(self, a, b, node) >= ALIGN:
                                winners[k] = min(local, key=lambda j: xy[j] + 1.6 * abs(dz[j]))
            if winners[k] < 0:
                raise Unresolved("off_carrier", at_m=float(offsets[k]))
        return clipped_walk(self, trace, offsets, [edge(j) for j in winners], along[winners])


def trace_tangent(trace, offset, radius):
    a, b = [
        trace.interpolate(d).coords[0]
        for d in (max(0, offset - radius), min(trace.length, offset + radius))
    ]
    delta = np.subtract(b[:2], a[:2])
    return delta / max(np.linalg.norm(delta), 1e-9)


def clipped_walk(graph, trace, ds, ids, positions):
    bounds = []
    for edge, group in groupby(enumerate(ids), key=lambda item: item[1]):
        indices = [k for k, _ in group]
        distances = positions[indices]
        retreat = (
            np.maximum.accumulate(distances) - distances
            if distances[-1] >= distances[0]
            else distances - np.minimum.accumulate(distances)
        )
        if max(retreat) > STEP:
            raise Unresolved("reversal_inside_edge", edge=edge)
        bounds.append((edge, indices[0], indices[-1]))
    rails = [bounds[0][0]]
    for (a, _, last), (b, first, _) in pairwise(bounds):
        if not set(graph.ends[a]).intersection(graph.ends[b]):
            piece = substring(trace, ds[last], ds[first])
            options = {
                e
                for u in graph.ends[a]
                for v in graph.ends[b]
                for e in graph.incident[u] & graph.incident[v]
                if graph.edges[e].length <= piece.length
                and graph.edges[e].hausdorff_distance(piece) <= XY
                and abs(
                    graph.edges[e].interpolate(0.5, normalized=True).z
                    - piece.interpolate(0.5, normalized=True).z
                )
                <= HEIGHT
            }
            if len(options) != 1:
                raise Unresolved("gap_in_track_walk", edges=[a, b], options=sorted(options))
            (bridge,) = options
            rails.append(bridge)
        rails.append(b)
    walk = graph.walk(rails, trace.coords[0], trace.coords[-1])
    dist = trace.hausdorff_distance(sh.union_all([substring(graph.edges[e], a, b) for e, a, b in walk]))
    if dist > XY:
        raise Unresolved("walk_deviation", hausdorffM=round(dist, 3))
    return walk


def joint_direction(graph, before, after, node):
    points = []
    for edge in (before, after):
        curve = graph.edges[edge]
        d = min(12, curve.length)
        p = curve.interpolate(d if graph.ends[edge][0] == node else curve.length - d)
        points.append(np.array(p.coords[0][:2]))
    direction = points[1] - points[0]
    return direction / max(np.linalg.norm(direction), 1e-9)


def trace_of(document, refs, kind):
    coords = []
    for ident in refs:
        leaf = document.network(ident)
        if leaf is None or not leaf.is_stop_line or leaf.transit_for != kind:
            raise Unresolved("unexpected_trace_ref", ref=ident)
        part = [xyz(p) for p in leaf.geometry.points]
        if len(part) < 2:
            raise Unresolved("missing_trace_geometry", ref=ident)
        if coords and math.dist(coords[-1], part[0]) > 1:
            raise Unresolved(
                "gap_in_source_trace", ref=ident, gapM=round(math.dist(coords[-1], part[0]), 2)
            )
        coords.extend(part[1:] if coords and coords[-1] == part[0] else part)
    if len(coords) < 2 or not (trace := LineString(coords)).length:
        raise Unresolved("empty_path")
    return trace


def read_services(document, model, lines, check, line_loops):
    native = document.metadata.origin.game.casefold() == "cs2"
    kinds = {line.type.upper() for line in lines}
    graphs = {kind: RailGraph(document, typ) for kind, typ in KINDS.items() if kind in kinds}
    directed = defaultdict(list)
    if not native:
        for record in document.networks:
            if record.is_stop_line:
                directed[str(record.transit_for), record.start_id, record.end_id].append(record)
    station_of = {key: station.id for station in model.stations for key in station.member_stop_keys}
    chains = defaultdict(list)
    legs = []
    for line in lines:
        kind = line.type.upper()
        graph = graphs[kind]
        for route in document.routes_of_line(line.id):
            stops = [document.stop(i) for i in route.stop_ids]
            chain = [
                station_of[str(StopKey(s.id, s.kind, "cs2-stop")) if native else s.stop_key]
                for s in stops
            ]
            if not chain:
                continue
            chains[line.id].append((route.id, chain))
            if route.legs is not None:
                pairs = [(leg.from_stop_index, leg.to_stop_index) for leg in route.legs]
            else:
                pairs = list(pairwise(range(len(stops))))
                if (
                    len(stops) > 1
                    and stops[-1].id != stops[0].id
                    and (
                        route.is_closed
                        or directed.get((kind, stops[-1].network_node_id, stops[0].network_node_id))
                    )
                ):
                    pairs.append((len(stops) - 1, 0))
            topology = model.physical_topologies.get(line.id)
            loop = line_loops.get(line.id) if topology and topology.simple_sequence is not None else None
            last = len(chain) - 1
            indexed = list(enumerate(pairs))
            manual_close = None
            if loop is True and last >= 2 and chain[-1] != chain[0]:
                if (last, 0) not in pairs:
                    manual_close = len(pairs)
                    indexed.append((manual_close, (last, 0)))
                chain.append(chain[0])
            elif loop is False and last > 0:
                indexed = [(i, pair) for i, pair in indexed if pair != (last, 0)]
                if chain[-1] == chain[0]:
                    chain.pop()
                    indexed = [(i, pair) for i, pair in indexed if last not in pair]
            for index, (a, b) in indexed:
                check()
                row = dict(
                    line=line.id,
                    kind=kind,
                    route=route.id,
                    leg=index,
                    visits=(a, b),
                    stationIds=(chain[a], chain[b]),
                )
                legs.append(row)
                try:
                    if index == manual_close:
                        raise Unresolved("manual_loop_closure")
                    if route.legs is not None:
                        refs = route.legs[index].path_segment_ids
                    else:
                        records = directed.get(
                            (kind, stops[a].network_node_id, stops[b].network_node_id), ()
                        )
                        paths = {tuple(n.path_segment_ids) for n in records}
                        if len(paths) > 1:
                            raise Unresolved("conflicting_stop_lines")
                        refs = next(iter(paths), ())
                    if not refs:
                        raise Unresolved("missing_path_segment_ids")
                    if all(edge in graph.edges for edge in refs):
                        ids = [edge for edge, _ in groupby(refs)]
                        row["walk"] = graph.walk(ids, xyz(stops[a].position), xyz(stops[b].position))
                        row["status"] = "direct"
                    elif native:
                        trace = trace_of(document, refs, kind)
                        row["trace"] = trace
                        row["walk"] = graph.match(document, trace, (stops[a], stops[b]), kind)
                        row["status"] = "matched"
                        del row["trace"]
                    else:
                        raise Unresolved("invalid_physical_reference")
                except Unresolved as exc:
                    row.update(status="unresolved", reason=exc.reason, details=exc.details)
    return graphs, chains, legs


def split_corridors(doc, graph, kind, legs, corridors, sites):
    endpoints = defaultdict(lambda: defaultdict(set))
    for l in legs:
        if walk := l.get("walk"):
            for (edge, offset), sid in zip(
                ((walk[0][0], walk[0][1]), (walk[-1][0], walk[-1][2])), l["stationIds"]
            ):
                endpoints[edge][round(offset, 5)].add(sid)
    incident = defaultdict(list)
    coords = {}
    cuts = {}
    parts = {}
    for edge, g in graph.edges.items():
        u, v = graph.ends[edge]
        length = round(g.length, 5)
        marks = sorted({0.0, length, *endpoints[edge]})
        cuts[edge] = marks
        vertices = []
        for d in marks:
            if d in (0, length):
                n = u if d == 0 else v
                key = f"{kind}/n{n}"
                coords[key] = xyz(doc.node(n).pos)[:2]
            else:
                key = f"{kind}/e{edge}@{d}"
                coords[key] = g.interpolate(d).coords[0][:2]
            vertices.append(key)
            sites[key].update(endpoints[edge].get(d, ()))
        for i, (a, b) in enumerate(pairwise(vertices)):
            part = edge, i
            parts[part] = a, b
            incident[a].append(part)
            incident[b].append(part)
    boundaries = {
        n
        for n, adj in incident.items()
        if sites[n] or len(adj) != 2 or len({graph.mode[e] for e, i in adj}) != 1
    }
    # A U-turn at an ordinary degree-two node is a traversal boundary as well.
    for l in legs:
        for (e, a, b), (f, c, d) in pairwise(l.get("walk", [])):
            if e == f:
                boundaries.add(f"{kind}/n{graph.ends[e][int(b > a)]}")
    lookup = {}

    def follow(start, part):
        seq, line = [], []
        node = start
        while part not in lookup:
            e, i = part
            u, v = parts[part]
            forward = node == u
            node = v if forward else u
            lo, hi = cuts[e][i : i + 2]
            length = graph.edges[e].length
            hi = length if i + 2 == len(cuts[e]) else hi
            seg = substring(graph.edges[e], lo, hi)
            pts = [p[:2] for p in seg.coords]
            if not forward:
                pts.reverse()
            line.extend(pts[1:] if line and line[-1] == pts[0] else pts)
            seq.append([e, round(lo if forward else hi, 5), round(hi if forward else lo, 5)])
            lookup[part] = (len(corridors), forward)
            if node in boundaries:
                break
            remaining = [p for p in incident[node] if p not in lookup]
            if not remaining:
                break
            (part,) = remaining
        c = dict(kind=kind, mode=graph.mode[seq[0][0]], u=start, v=node, spans=seq, geo=line, lines=[])
        corridors.append(c)

    for n in sorted(boundaries):
        for part in sorted(incident[n]):
            if part not in lookup:
                follow(n, part)
    for part, (u, _) in parts.items():
        if part not in lookup:
            follow(u, part)
    for l in legs:
        hops = []
        for e, a, b in l.get("walk", []):
            marks = cuts[e]
            i, j = marks.index(round(a, 5)), marks.index(round(b, 5))
            for h in range(i, j) if i < j else reversed(range(j, i)):
                idx, sense = lookup[e, h]
                hops.append((idx, sense == (i < j)))
        # Verify complete corridor traversal, including direction and repeated visits.
        l["hops"] = []
        i = 0
        while i < len(hops):
            idx, sense = hops[i]
            c = corridors[idx]
            count = len(c["spans"])
            if hops[i : i + count] != [(idx, sense)] * count:
                raise ValueError(f"Incomplete corridor traversal in route {l['route']} leg {l['leg']}")
            l["hops"].append([idx, sense])
            if l["line"] not in c["lines"]:
                c["lines"].append(l["line"])
            i += count
    return coords
