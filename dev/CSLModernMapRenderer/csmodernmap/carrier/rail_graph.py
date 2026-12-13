"""公交线路的道路边图和原生轨迹读取。"""

from itertools import pairwise
import math

from shapely.geometry import LineString, Point


def xyz(p):
    return (p.x, p.z, p.y)


class Unresolved(ValueError):
    def __init__(self, reason, **details):
        self.reason = reason
        self.details = details
        super().__init__(reason)


class RoadGraph:
    def __init__(self, document, edge_ids):
        self.edges = {}
        self.ends = {}
        for ident in sorted(edge_ids):
            edge = document.network(ident)
            if edge is None or edge.kind != "ROAD":
                continue
            u, v = edge.start_id, edge.end_id
            geom = edge.geometry.points
            start, end = document.node(u), document.node(v)
            if len(geom) < 2 or start is None or end is None:
                continue
            coords = [xyz(p) for p in geom]
            # Both orientations occur in imported data. Orient once in the declared node order.
            a, b = xyz(start.pos), xyz(end.pos)
            if math.dist(coords[0], b) + math.dist(coords[-1], a) < math.dist(coords[0], a) + math.dist(
                coords[-1], b
            ):
                coords.reverse()
            curve = LineString(coords)
            if curve.length == 0:
                continue
            self.edges[edge.id] = curve
            self.ends[edge.id] = (u, v)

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
