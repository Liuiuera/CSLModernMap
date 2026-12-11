"""从实体轨道和原始站序产生 PNG 与 RMP 共用的八方向布局。"""

from collections import Counter, defaultdict
from itertools import pairwise
import math

from shapely import STRtree
from shapely.geometry import LineString, Point
from shapely.ops import substring

from ..schematic_types import SchematicResult, orient_world, edge_key
from .rail_graph import read_services, split_corridors, xyz
from ._geometry import grid, station_slots, place_corridors, simplify_corridors, encode, schematic
from ._bends import BendLayout, PROFILES


def _platform_positions(nodes, stations, sites, coords, positions):
    occupied = set(positions.values())
    platforms = defaultdict(list)
    for n in nodes:
        for s in sites[n]:
            platforms[s].append(n)
    primary = {}
    for sid, ns in platforms.items():
        solo = [n for n in ns if sites[n] == {sid}]
        if solo:
            primary[min(solo, key=lambda n: (math.dist(coords[n], stations[sid]["xyz"][:2]), n))] = sid
    snapped = {}
    origin = {sid: coords[n] for n, sid in primary.items()}
    for n in nodes:
        if n in primary:
            snapped[n] = positions[primary[n]]
            continue
        target = coords[n]
        if len(sites[n]) == 1:
            (sid,) = sites[n]
            if sid in origin:
                target = [p + a - b for p, a, b in zip(coords[n], positions[sid], origin[sid])]
        x, y = grid(target)
        pos = (x, y)
        radius = 0
        while pos in occupied:
            radius += 1
            pos = min(
                (
                    (x + i, y + j)
                    for i in range(-radius, radius + 1)
                    for j in range(-radius, radius + 1)
                    if max(abs(i), abs(j)) == radius
                ),
                key=lambda p: (p in occupied, math.dist(p, target), p),
            )
        occupied.add(pos)
        snapped[n] = pos
    return platforms, snapped


def _lay_tracks(document, graphs, legs, stations, spacing, bend_mode, pinned, check):
    corridors, coords = [], {}
    sites = defaultdict(set)
    for kind, graph in graphs.items():
        check()
        coords.update(
            split_corridors(
                document, graph, kind, [leg for leg in legs if leg["kind"] == kind], corridors, sites
            )
        )
    nodes = sorted({n for c in corridors for n in (c["u"], c["v"])})
    extent = [s["xyz"][:2] for s in stations.values()] + list(coords.values())
    span = max((max(axis) - min(axis) for axis in zip(*extent)), default=0)
    gap = max(1, round(max(12, span / 115) * spacing / 281))
    positions = station_slots(stations, gap, pinned)
    platforms, snapped = _platform_positions(nodes, stations, sites, coords, positions)
    vertices = {n: dict(oct=snapped[n], stations=sorted(sites[n])) for n in nodes}
    for sid, station in stations.items():
        station.update(oct=positions[sid], platforms=platforms[sid])
    if corridors:
        place_corridors(corridors, snapped, positions, sites, gap, check)
        scene = dict(corridors=corridors, vertices=vertices, stations=stations, legs=legs, pinned=set(pinned))
        simplified = simplify_corridors(scene, check)
        for c, path in zip(corridors, simplified):
            c["oct"] = path
        paths = [LineString(path) for path in simplified]
        error = [LineString(c["geo"]).hausdorff_distance(path) for c, path in zip(corridors, paths)]
        left, right = STRtree(paths).query(paths, predicate="intersects")
        allowed = {(int(i), int(j)) for i, j in zip(left, right) if i < j}
        for profile in PROFILES:
            BendLayout(scene, snapped, error, profile, allowed, check).run()
            if profile == bend_mode:
                break
    return corridors, vertices


def _add_unlocated_legs(legs, stations, graphs, corridors):
    """保留源轨迹；仅有站序的旧图可以生成标明来源的站间草图。"""
    station_ids = list(stations)
    markers = [Point(stations[s]["xyz"]) for s in station_ids]
    index = STRtree(markers)
    existing = {}
    for leg in legs:
        if "walk" in leg:
            continue
        a, b = leg["stationIds"]
        trace = leg.get("trace")
        if trace is not None:
            display = "trace"
        elif leg["reason"] == "manual_loop_closure" or (
                leg["reason"] == "missing_path_segment_ids" and not graphs[leg["kind"]].edges):
            display = "stop_sequence"
            trace = LineString((stations[a]["xyz"], stations[b]["xyz"]))
        else:
            leg["display"] = "endpoints"
            continue
        leg["display"] = display
        if not trace.length:
            continue
        # 无实体轨网的旧文档可复用完全重合的示意线。经过站点不改变源停靠序列。
        visits = [(0, a), (trace.length, b)]
        if not graphs[leg["kind"]].edges:
            for i in index.query(trace, predicate="intersects"):
                other = station_ids[i]
                if other in (a, b) or leg["kind"] not in stations[other]["kinds"]:
                    continue
                offset = trace.project(markers[i])
                if 0 < offset < trace.length and abs(trace.interpolate(offset).z - markers[i].z) < 0.02:
                    visits.append((offset, other))
        for (lo, start), (hi, end) in pairwise(sorted(visits)):
            if hi <= lo:
                continue
            part = substring(trace, lo, hi)
            coords = tuple(part.simplify(0, preserve_topology=False).coords)
            ports = ("station/" + start, "station/" + end)
            forward = (ports, coords) <= (ports[::-1], coords[::-1])
            key = (
                leg["kind"],
                display,
                ports if forward else ports[::-1],
                coords if forward else coords[::-1],
            )
            idx = existing.get(key)
            if idx is None:
                start_xy, end_xy = tuple(stations[start]["oct"]), tuple(stations[end]["oct"])
                points = schematic(part, start_xy, end_xy)
                idx = len(corridors)
                existing[key] = idx
                u, v = key[2]
                corridors.append(
                    dict(u=u, v=v, oct=points if forward else points[::-1], lines=[], display=display)
                )
            if leg["line"] not in corridors[idx]["lines"]:
                corridors[idx]["lines"].append(leg["line"])
            leg["hops"].append((idx, forward))


def _apply_shared_edits(legs, corridors, shared_segments):
    for a, b, owners in shared_segments:
        group = [leg for leg in legs if leg["line"] in owners and set(leg["stationIds"]) == {a, b}]
        reference = next((leg for leg in group if leg["hops"]), None)
        if reference is None:
            continue
        forward = reference["hops"]
        backward = [(idx, not sense) for idx, sense in reversed(forward)]
        for leg in group:
            leg["hops"] = forward if leg["stationIds"] == reference["stationIds"] else backward
    if shared_segments:
        owners = defaultdict(set)
        for leg in legs:
            for idx, _ in leg["hops"]:
                owners[idx].add(leg["line"])
        for idx, corridor in enumerate(corridors):
            corridor["lines"] = sorted(owners[idx])


def _route_geometry(layout, legs, paths, lines):
    by_route = defaultdict(list)
    for leg in legs:
        by_route[leg["line"], leg["route"]].append(leg)
    by_line = defaultdict(list)
    for (lid, _), ordered in by_route.items():
        parts = by_line[lid]
        path, indices, anchors = [], [], []
        previous = None
        for leg in ordered:
            section = []
            for idx, forward in leg["hops"]:
                points = paths[idx] if forward else paths[idx][::-1]
                section.extend(points[1:] if section else points)
            a, b = leg["visits"]
            if path and (not section or previous != a or path[-1] != section[0]):
                parts.append((path, indices, anchors))
                path, indices, anchors = [], [], []
            if section:
                if not path:
                    indices.append(0)
                    anchors.append(leg["stationIds"][0])
                path.extend(section[1:] if path else section)
                indices.append(len(path) - 1)
                anchors.append(leg["stationIds"][1])
            previous = b
        if path:
            parts.append((path, indices, anchors))
    for line in lines:
        parts = by_line[line.id]
        if parts:
            key = id(line)
            layout.routes[key], layout.station_indices[key], _ = parts[0]
            layout.route_parts[key] = [path for path, _, _ in parts[1:]]
            layout.part_station_indices[key] = [indices for _, indices, _ in parts[1:]]
            layout.part_station_ids[key] = [anchors for _, _, anchors in parts]


def build_rail_layout(
    document,
    model,
    lines,
    *,
    canvas,
    rotation=0,
    spacing=281,
    bend_mode="standard",
    show_unused_tracks=False,
    edits=None,
    check=lambda: None,
):
    """返回同一组站位和走廊的 SchematicResult 与原生 RMP 控制点。"""
    if bend_mode not in PROFILES:
        raise ValueError(f"Unknown rail bend mode: {bend_mode!r}")
    if not spacing > 0 or not math.isfinite(spacing):
        raise ValueError("Rail diagram spacing must be positive and finite")
    graphs, chains, legs = read_services(document, model, lines, check, edits.line_loops if edits else {})
    stations = {
        s.id: dict(
            xyz=xyz(s.position), kinds={key.rsplit(":", 1)[-1].upper() for key in s.member_stop_keys}
        )
        for s in model.stations
    }
    # 四种支持的世界坐标变换均为自身的逆变换。
    pinned = {sid: orient_world(x * spacing, y * spacing, rotation)
              for sid, (x, y) in edits.station_cells.items()} if edits else {}
    corridors, vertices = _lay_tracks(document, graphs, legs, stations, spacing, bend_mode, pinned, check)
    _add_unlocated_legs(legs, stations, graphs, corridors)
    _apply_shared_edits(legs, corridors, edits.shared_segments if edits else ())

    def cell(point):
        x, y = orient_world(*point, rotation)
        return x / spacing, y / spacing

    node_grid = {sid: cell(station["oct"]) for sid, station in stations.items()}
    paths = {
        i: [cell(p) for p in corridor["oct"]]
        for i, corridor in enumerate(corridors)
        if corridor["lines"] or show_unused_tracks
    }
    points = list(node_grid.values()) + [p for path in paths.values() for p in path]
    layout = SchematicResult(
        node_grid=node_grid,
        spacing_m=spacing,
        rotation=rotation,
        source_chains={lid: [chain for _, chain in routes] for lid, routes in chains.items()},
    )
    if points:
        xs, ys = zip(*points)
        w, h = canvas
        scale = min(0.88 * w / max(1 / spacing, max(xs) - min(xs)), 0.88 * h / max(1 / spacing, max(ys) - min(ys)))
        layout.transform = (
            scale,
            (w - (min(xs) + max(xs)) * scale) / 2,
            (h - (min(ys) + max(ys)) * scale) / 2,
        )
        layout.spacing_px = scale
    layout.positions = {s: layout.to_px(*point) for s, point in node_grid.items()}
    layout.stop_positions = {
        key: layout.positions[s.id] for s in model.stations for key in s.member_stop_keys
    }
    layout.placement_metrics = dict(
        algorithm="carrier",
        bend_mode=bend_mode,
        leg_counts=dict(Counter(l["status"] for l in legs)),
        unresolved_legs=[
            {k: leg[k] for k in ("line", "route", "leg", "stationIds", "reason", "display")}
            for leg in legs
            if "reason" in leg
        ],
    )
    unresolved = layout.placement_metrics["unresolved_legs"]
    layout.needs_visual_adjustment = bool(unresolved)
    if legs and len(unresolved) == len(legs) and all(row["display"] == "stop_sequence" for row in unresolved):
        layout.fallback_strategy = "stop_sequence"
    named = {"station/" + sid: "stn_cmm_" + sid for sid in stations}
    for node, v in vertices.items():
        if len(v["stations"]) == 1:
            (sid,) = v["stations"]
            if tuple(v["oct"]) == tuple(stations[sid]["oct"]):
                named[node] = "stn_cmm_" + sid
    rows = []
    raw_keys = {line.id: id(line) for line in lines}
    layout.carrier_paths = []
    for i, path in paths.items():
        corridor = corridors[i]
        owners = sorted(corridor["lines"])
        layout.carrier_paths.append((path, owners, corridor.get("display", "track")))
        if not owners:
            continue
        for a, b in pairwise(path):
            layout.edge_lines[edge_key(a, b)] = [raw_keys[lid] for lid in owners]
        controls, turns = encode(tuple(map(tuple, corridor["oct"])))
        u, v = corridor["u"], corridor["v"]
        rows.append(
            dict(
                id=i,
                start=named.get(u, "misc_node_cmm_junction_" + u),
                end=named.get(v, "misc_node_cmm_junction_" + v),
                points=[layout.to_px(*cell(p)) for p in controls],
                turns=turns,
                line_ids=owners,
            )
        )
    _route_geometry(layout, legs, paths, lines)
    return layout, rows
