"""从导出的有向轨道 Path 推导物理站链。"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
import math

from ...line_topology import normalize_station_sequence
from ...services.station import group_stations
from ...services.station.grouping import station_merge_policy
from .geometry import WorldPoint, track_chain_points, track_path_index
from .native import line_stop_ids
from .loop import has_stop_line_closure

RAIL_TYPES = {"METRO", "TRAIN", "MONORAIL"}


@dataclass(frozen=True)
class PhysicalLeg:
    start_node: int
    end_node: int
    points: tuple[WorldPoint, ...]
    segment_ids: tuple[int, ...]
    stations: tuple[str, ...]
    fractions: tuple[float, ...]
    route_id: int | None = None
    from_stop_index: int | None = None
    to_stop_index: int | None = None


def _projections(point, points, radius):
    """轨道多次经过同一位置时保留独立访问。"""
    hits = []
    offset = 0.0
    for a, b in zip(points, points[1:]):
        dx, dz = b.x-a.x, b.z-a.z
        length = math.hypot(dx, dz)
        if length == 0:
            continue
        fraction = max(0.0, min(1.0, ((point.x-a.x)*dx+(point.z-a.z)*dz)/(length*length)))
        distance = math.hypot(point.x-a.x-fraction*dx, point.z-a.z-fraction*dz)
        height = a.y+fraction*(b.y-a.y)
        if distance <= radius and abs(point.y-height) <= 12:
            hits.append((offset+fraction*length, distance))
        offset += length
    # 相邻轨道段可能重复投影同一站。
    visits = []
    for distance, error in sorted(hits):
        if visits and distance-visits[-1][0] <= radius*2:
            if error < visits[-1][1]:
                visits[-1] = (distance, error)
        else:
            visits.append((distance, error))
    return offset, visits


def physical_legs(mapdata, transport, station_of, stops, cache):
    cs2 = mapdata.metadata.origin.game.casefold() == "cs2"
    nodes = line_stop_ids(mapdata, transport.id) if not cs2 else ()
    keyword = transport.kind.casefold()+" line"
    index = track_path_index(mapdata, keyword, cache) if not cs2 and transport.kind in RAIL_TYPES else {}
    pairs = list(zip(nodes, nodes[1:]))
    if (not cs2 and len(nodes) > 1 and nodes[0] != nodes[-1]
            and (any(c[1] == nodes[0] for c in index.get(nodes[-1], ()))
                 or has_stop_line_closure(mapdata, nodes, transport.kind))):
        pairs.append((nodes[-1], nodes[0]))
    key_of = {stop.key.node_id: stop.stop_key for stop in stops
              if stop.stop_key in station_of}
    members = ([(stop.stop_key, stop.position) for stop in stops if stop.stop_key in station_of]
               if cs2 else
               [(key, mapdata.node(node).pos) for node, key in key_of.items() if mapdata.node(node) is not None])
    native = []
    if cs2:
        for route in sorted(mapdata.routes_of_line(transport.id), key=lambda item: item.id):
            if route.legs is None:
                pairs = list(zip(range(len(route.stop_ids) - 1), range(1, len(route.stop_ids))))
                if (route.is_closed and len(route.stop_ids) > 1
                        and route.stop_ids[-1] != route.stop_ids[0]):
                    pairs.append((len(route.stop_ids) - 1, 0))
                native.extend((route, start, end, None) for start, end in pairs)
            for leg in route.legs or ():
                if not (0 <= leg.from_stop_index < len(route.stop_ids)
                        and 0 <= leg.to_stop_index < len(route.stop_ids)):
                    continue  # 文档验证器报告损坏的外部引用，不能据此访问站序。
                native.append((route, leg.from_stop_index, leg.to_stop_index, leg))
        pairs = [(route.stop_ids[start], route.stop_ids[end]) for route, start, end, _leg in native]
    legs, issues = [], []
    for pair_index, (start, end) in enumerate(pairs):
        if start not in key_of or end not in key_of:
            continue
        a, b = station_of[key_of[start]], station_of[key_of[end]]
        candidates = {tuple(c[2]) for c in index.get(start, ()) if c[1] == end}
        if not candidates:
            candidates = {tuple(reversed(c[2])) for c in index.get(end, ()) if c[1] == start}
        points, segments = (), ()
        if cs2:
            route, from_index, to_index, leg = native[pair_index]
            if leg is not None:
                segments = tuple(leg.path_segment_ids)
                leaves = [mapdata.network(ident) for ident in segments]
                points = tuple(WorldPoint(p.x, p.y, p.z)
                               for leaf in leaves if leaf is not None for p in leaf.geometry.points)
        elif len(candidates) == 1:
            segments = next(iter(candidates))
            if all(mapdata.network(sid) is not None for sid in segments):
                points = track_chain_points(mapdata, segments, mapdata.node(start).pos)
        elif len(candidates) > 1:
            issues.append(f"Line {transport.id}, leg {start}->{end}: ambiguous exported track paths")
        visits = []
        length = sum(math.hypot(v.x-u.x, v.z-u.z) for u, v in zip(points, points[1:]))
        if length:
            for key, position in members:
                station = station_of[key]
                if station in (a, b):
                    continue
                _, projections = _projections(position, points, 20)
                visits.extend((distance, station) for distance, _error in projections
                              if 20 < distance < length-20)
        elif not cs2 and transport.kind in RAIL_TYPES:
            issues.append(f"Line {transport.id}, leg {start}->{end}: no verified exported track geometry")
        ordered = [(0.0, a), *sorted(set(visits)), (length, b)]
        station_ids, fractions = [], []
        for distance, station in ordered:
            if not station_ids or station_ids[-1] != station:
                station_ids.append(station)
                fractions.append(distance/length if length else (1.0 if station == b else 0.0))
        legs.append(PhysicalLeg(start, end, points, segments, tuple(station_ids), tuple(fractions),
                               route.id if cs2 else None,
                               from_index if cs2 else None,
                               to_index if cs2 else None))
    return tuple(legs), issues


def _sequence(mapdata, legs, transport, station_of, stops):
    if legs:
        return [station for leg in legs for station in leg.stations]
    keys = {stop.key.node_id: stop.stop_key for stop in stops}
    return [station_of[keys[i]] for i in line_stop_ids(mapdata, transport.id) if i in keys]


def _platform_pairs(mapdata, transport, legs, sequence, stations, params, stops=()):
    if transport.kind not in RAIL_TYPES or not params.merge_enabled:
        return ()
    topology = normalize_station_sequence(sequence)
    core = list(topology.sequence)
    if len(core) > 1 and core[0] == core[-1]:
        core.pop()
    # 真正的单向环线没有重复折返站。
    visits = line_stop_ids(mapdata, transport.id)
    paired_terminal = (len(visits) > 1 and sequence
        and visits[0] != visits[-1]
        and sequence[0] == sequence[-1])
    if topology.kind not in {"branch", "cycle"} or (len(set(core)) == len(core) and not paired_terminal):
        return ()
    by_id = {station.id: station for station in stations}
    served_nodes = set(visits)
    positions = {}
    stop_positions = {stop.key.node_id: stop.position for stop in stops}
    if not any(stop.key.namespace for stop in stops):
        stop_positions = {node: mapdata.node(node).pos for node in served_nodes if mapdata.node(node) is not None}
    for station in stations:
        members = [stop_positions[node] for node in station.member_stop_ids
                   if node in served_nodes and node in stop_positions]
        if members:
            positions[station.id] = WorldPoint(*(sum(getattr(p, axis) for p in members)/len(members)
                                                 for axis in ("x", "y", "z")))
    directions = {}
    for leg in legs:
        if len(leg.points) < 2 or not leg.stations:
            continue
        a = leg.points[0]
        b = next((point for point in leg.points[1:]
                  if math.hypot(point.x-a.x, point.z-a.z) >= 50), leg.points[-1])
        length = math.hypot(b.x-a.x, b.z-a.z)
        if length:
            directions.setdefault(leg.stations[0], []).append(((b.x-a.x)/length, (b.z-a.z)/length))
    unique = sorted(set(core))
    adjacent = set(topology.edges)
    candidates = {station: [] for station in unique}
    blocked = set(params.blocked_pairs)
    for i, a in enumerate(unique):
        left = by_id[a]
        for b in unique[i+1:]:
            right = by_id[b]
            if (a, b) in adjacent or not directions.get(a) or not directions.get(b):
                continue
            lp, rp = positions[a], positions[b]
            if math.hypot(lp.x-rp.x, lp.z-rp.z) > 250:
                continue
            if abs(lp.y-rp.y) > 12:
                continue
            terrain = mapdata.terrain
            water = terrain.water_depth.values
            if water is not None:
                states = []
                for i in range(9):
                    fraction = i/8
                    x = int((lp.x+fraction*(rp.x-lp.x)-terrain.origin.x)/terrain.cell)
                    z = int((lp.z+fraction*(rp.z-lp.z)-terrain.origin.z)/terrain.cell)
                    if 0 <= z < water.shape[0] and 0 <= x < water.shape[1]:
                        states.append(bool(water[z, x] > .2))
                if len(set(states)) > 1:
                    continue
            if any(tuple(sorted((ka, kb))) in blocked for ka in left.member_stop_keys for kb in right.member_stop_keys):
                continue
            if not station_merge_policy(params, transport.kind)[0]:
                continue
            if not all(u[0]*v[0]+u[1]*v[1] < -.7 for u in directions[a] for v in directions[b]):
                continue
            candidates[a].append(b)
            candidates[b].append(a)
    pairs = [(a, values[0]) for a, values in candidates.items() if len(values) == 1
             and a < values[0] and candidates[values[0]] == [a]]
    if not pairs:
        return ()
    representative = {b: a for a, b in pairs}
    quotient = normalize_station_sequence(representative.get(station, station) for station in sequence)
    if quotient.kind != "path":
        return ()
    return tuple(tuple(sorted((*by_id[a].member_stop_keys, *by_id[b].member_stop_keys))) for a, b in pairs)


def build_physical_topologies(mapdata, source_lines, stops, stations, group_of, params, cache):
    native = mapdata.metadata.origin.game.casefold() == "cs2"
    lines = sorted(((line.id, line) for line in source_lines), key=lambda pair: pair[0])
    by_line = defaultdict(list)
    for stop in stops:
        for line_id in stop.serving_line_ids:
            by_line[line_id].append(stop)
    station_of = {key: station.id for station in stations for key in station.member_stop_keys}
    legs_by_line, issues, merges = {}, [], []
    for ident, transport in lines:
        legs, leg_issues = physical_legs(mapdata, transport, station_of, by_line[ident], cache)
        legs_by_line[ident] = legs
        issues.extend(leg_issues)
        sequence = _sequence(mapdata, legs, transport, station_of, by_line[ident])
        # 多路线没有单一车辆轨迹，不把相邻路线接起来推测站台配对。
        if not native or len({leg.route_id for leg in legs}) <= 1:
            merges.extend(_platform_pairs(mapdata, transport, legs, sequence, stations, params, by_line[ident]))
    if merges:
        effective = replace(params, forced_merges=tuple(dict.fromkeys((*params.forced_merges, *merges))))
        stations = group_stations(stops, group_of, effective)
        station_of = {key: station.id for station in stations for key in station.member_stop_keys}
        for ident, transport in lines:
            legs_by_line[ident], _ = physical_legs(mapdata, transport, station_of, by_line[ident], cache)
    topologies = {ident: normalize_station_sequence(_sequence(mapdata, legs_by_line[ident], transport, station_of, by_line[ident]),
                     **({"connections": [(a, b) for leg in legs_by_line[ident]
                                          for a, b in zip(leg.stations, leg.stations[1:])]} if native else {}))
                  for ident, transport in lines}
    issues.extend(f"Line {ident}: physical branch retained ({len(topology.chains)} chains)"
                  for ident, topology in topologies.items() if topology.kind == "branch")
    return stations, topologies, legs_by_line, tuple(issues)
