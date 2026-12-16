"""RMP 交通布局。站点位置和站序交给编辑器。"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Dict, Optional, Tuple

import numpy as np
import shapely as sh

from .cmm import MapDocument, TransitModel
from .services.transit.native import line_stop_ids
from .line_topology import normalize_station_sequence
from .schematic_types import SchematicLayoutError, SchematicResult, orient_world


def _station_order_ok(current, candidate, positions, world, neighbors):
    for other in neighbors.get(current, ()):
        if other not in positions:
            continue
        for axis in (0, 1):
            delta = world[current][axis]-world[other][axis]
            if abs(delta) > 50 and delta*(candidate[axis]-positions[other][axis]) < 0:
                return False
    return True


def _place_station_grid(world, neighbors, line_counts, pressure, spacing, manual):
    """站点布局受限于原候选区域，局部重分配不会扩张候选域。"""
    domains = {}
    for ident, (wx, wy) in world.items():
        x, y = wx / spacing, wy / spacing
        cells = [(gx, gy) for gx in range(math.floor(x - 2), math.ceil(x + 2) + 1)
                 for gy in range(math.floor(y - 2), math.ceil(y + 2) + 1)
                 if math.hypot(gx - x, gy - y) <= 2 + 1e-9]
        domains[ident] = sorted(cells, key=lambda cell: math.dist((x, y), cell))
    positions = dict(manual)
    if len(set(positions.values())) != len(positions):
        raise SchematicLayoutError("manual stations occupy the same grid cell")

    def place(ident, stack, budget):
        if budget[0] <= 0 or len(stack) >= 4:
            return False
        for cell in domains[ident]:
            if budget[0] <= 0:
                break
            budget[0] -= 1
            conflicts = {other for other, point in positions.items()
                         if point == cell or (other in neighbors.get(ident, ()) and
                             not _station_order_ok(ident, cell, {other: point}, world, neighbors))}
            if conflicts.intersection(manual) or conflicts.intersection(stack) or len(conflicts) > 2:
                continue
            saved = dict(positions)
            for other in conflicts:
                del positions[other]
            positions[ident] = cell
            if all(place(other, stack | {ident}, budget) for other in sorted(conflicts)):
                # 不要让邻近的未放置站点失去位置。
                future = [other for other in neighbors.get(ident, ()) if other not in positions]
                occupied = set(positions.values())
                if all(any(c not in occupied and _station_order_ok(other, c, positions, world, neighbors)
                           for c in domains[other]) for other in future):
                    return True
            positions.clear()
            positions.update(saved)
        return False

    order = sorted(world, key=lambda ident: (-line_counts.get(ident, 0), -pressure.get(ident, 0), ident))
    for ident in order:
        if ident not in manual and not place(ident, set(), [256]):
            raise SchematicLayoutError(f"station {ident}: no placement within two grid cells")
    for ident, cell in positions.items():
        if not _station_order_ok(ident, cell, positions, world, neighbors):
            raise SchematicLayoutError(f"station {ident}: manual/automatic station order conflict")
    return positions


def _density(world, line_counts, step):
    """两格范围内的邻站和换乘线路共同决定排站顺序及局部展开量。"""
    points = sh.points(list(world.values()))
    hits, _ = sh.STRtree(points).query(points, predicate="dwithin", distance=2 * step)
    nearby = np.bincount(hits) - 1  # 查询包含站点自身
    return {key: .7 * min(int(n) / 5, 1) + .3 * min(max(line_counts.get(key, 0) - 1, 0) / 3, 1)
            for key, n in zip(world, nearby)}


def _grid_attempts(world, line_counts, spacing, adaptive, threshold):
    """只在站位冲突时尝试不同网格，同一固定网格最多计算一次。"""
    step = spacing
    if spacing > 200:
        cells = {tuple(round(v / spacing) for v in pt) for pt in world.values()}
        if len(cells) <= .85 * len(world):
            step = max(spacing * .5, 200)
    dense = _density(world, line_counts, step) if adaptive else {}
    crowded = sum(v >= threshold for v in dense.values())
    if step == spacing and spacing > 200 and crowded >= .30 * len(world):
        step = max(spacing * .5, 200)
        dense = _density(world, line_counts, step)
    yield "requested", step, dense
    if any(dense.values()):
        yield "fixed", step, {}
    for factor in (.5, .25):
        finer = max(spacing * factor, 1.0)
        if finer < step:
            step = finer
            yield f"fine_{factor}", step, {}


def _adaptive_axis_map(samples, scale, offset, strength):
    """密集区分得更多空间，固定两端，站点和水域共用同一条单调轴。"""
    lo = min(coord for coord, _ in samples)
    hi = max(coord for coord, _ in samples)
    pressure = [0.0] * (hi - lo)
    for coord, density in samples:
        # 每个站点保留基础权重，影响范围仅限左右各四格。
        for cell in range(max(lo, coord - 4), min(hi, coord + 4)):
            distance = cell + .5 - coord
            pressure[cell - lo] += (.1 + density) * math.exp(-distance * distance / 3.2)

    weights = [1 + strength * min(value, 2.5) for value in pressure]
    start, end = lo * scale + offset, hi * scale + offset
    axis = {lo: start}
    total = sum(weights)
    accumulated = 0.0
    for i, weight in enumerate(weights, 1):
        accumulated += weight
        axis[lo + i] = start + (end - start) * accumulated / total
    axis[hi] = end
    return axis


def _topologies(model, loop_overrides):
    for line in model.lines:
        topology = model.physical_topologies.get(line.id)
        if topology is None:
            raise SchematicLayoutError(f"Transport {line.id}: missing physical topology")
        if not topology.chains:
            continue
        if line.id in loop_overrides and topology.simple_sequence is not None:
            chain = list(topology.simple_sequence)
            if loop_overrides[line.id]:
                if len(chain) >= 3 and chain[0] != chain[-1]:
                    chain.append(chain[0])
            elif len(chain) > 1 and chain[0] == chain[-1]:
                chain.pop()
            topology = normalize_station_sequence(chain)
        chains = sorted(topology.chains, key=lambda chain: (-len(chain), chain))
        yield line, topology, chains


def _station_data(stations, rotation):
    world, nodes = {}, set()
    for station in stations:
        pos = station.position
        if pos is None:
            continue
        key = station.id
        world[key] = orient_world(pos.x, pos.z, rotation)
        nodes.update(station.member_stop_ids)
    if not world:
        raise SchematicLayoutError("no station positions for schematic layout")
    if not all(math.isfinite(coord) for point in world.values() for coord in point):
        raise SchematicLayoutError("non-finite station coordinates")
    return world, nodes


def _fit(points, canvas, cap=None):
    xs, ys = zip(*points)
    width, height = canvas
    margin = min(canvas) * .08
    scale = min((width - 2 * margin) / max(max(xs) - min(xs), 1),
                (height - 2 * margin) / max(max(ys) - min(ys), 1))
    if cap is not None:
        scale = min(scale, cap)
    return scale, (width - (min(xs) + max(xs)) * scale) / 2, (height - (min(ys) + max(ys)) * scale) / 2


def _placement_metrics(result, world, manual):
    def summary(values):
        values.sort()

        def quantile(q):
            if not values:
                return 0.0
            index = (len(values)-1) * q
            low, high = math.floor(index), math.ceil(index)
            return values[low] + (values[high] - values[low]) * (index - low)
        return quantile(.5), quantile(.9), max(values, default=0)

    cells, pixels = [], []
    for key, cell in result.node_grid.items():
        if key in manual:
            continue
        ideal = tuple(coord / result.spacing_m for coord in world[key])
        cells.append(math.dist(cell, ideal))
        pixels.append(math.dist(result.to_px(*cell), result.to_px(*ideal)))
    median, p90, maximum = summary(cells)
    pm, p90px, pmax = summary(pixels)
    return {"median_cells": median, "p90_cells": p90, "max_cells": maximum,
            "axis_flips": 0, "manual_station_ids": sorted(manual), "spacing_m": result.spacing_m,
            "ideal_reference_pixels": {"median": pm, "p90": p90px, "max": pmax}}


def schematic_layout(
    mapdata: MapDocument,
    transit_model: TransitModel,
    canvas: Tuple[int, int] = (4096, 4096),
    rotation: int = 0,
    spacing: float = 400.0,
    adaptive_scale: bool = False,
    adaptive_strength: float = 0.40,
    adaptive_max_expand: float = 2.0,
    adaptive_dense_threshold: float = 0.45,
    station_grid_overrides: Optional[Dict[object, Tuple[int, int]]] = None,
    line_loop_overrides: Optional[Dict[int, bool]] = None,
    *,
    allow_geographic: bool = True,
    check=lambda: None,
) -> SchematicResult:
    """按物理站序为 RMP 布置站点；网格无解时可保留地理站位。"""
    check()
    lines = transit_model.lines
    if not lines:
        raise SchematicLayoutError("no transport lines for schematic layout")
    if not math.isfinite(spacing) or spacing <= 0:
        raise SchematicLayoutError("station spacing must be positive and finite")
    world, nodes = _station_data(transit_model.stations, rotation)
    entries = list(_topologies(transit_model, line_loop_overrides or {}))
    if not entries:
        raise SchematicLayoutError("no locatable stations in lines")
    active = {line.id for line, _, _ in entries}
    aliases = {other.id: group.primary.id
               for group in transit_model.groups for other in group.aliases
               if other.id in active and group.primary.id in active}
    result = SchematicResult(rotation=rotation, route_alias=aliases)
    neighbors = defaultdict(set)
    service = defaultdict(set)
    for line, topology, chains in entries:
        result.source_chains[line.id] = tuple(chains)
        for chain in chains:
            for key in chain:
                if key not in world:
                    raise SchematicLayoutError(f"Transport {line.id}: missing station {key}")
                service[key].add(aliases.get(line.id, line.id))
        for a, b in topology.edges:
            neighbors[a].add(b)
            neighbors[b].add(a)

    manual = station_grid_overrides or {}
    counts = {key: len(ids) for key, ids in service.items()}
    failures = []
    for mode, step, dense in _grid_attempts(world, counts, spacing, adaptive_scale, adaptive_dense_threshold):
        check()
        try:
            result.node_grid = _place_station_grid(world, neighbors, counts, dense, step, manual)
        except SchematicLayoutError as exc:
            failures.append(f"{mode}: {exc}")
            continue
        result.fallback_strategy = mode
        result.spacing_m = step
        result.transform = _fit(result.node_grid.values(), canvas, max(step * min(canvas) / 4096, 1))
        if dense and len(world) >= 2 and adaptive_strength > 0:
            scale, ox, oy = result.transform
            strength = min(adaptive_strength, 1) * (min(max(adaptive_max_expand, 1), 4) - 1)
            points = sorted(result.node_grid.items())
            result.adaptive_x = _adaptive_axis_map([(x, dense[k]) for k, (x, _) in points], scale, ox, strength)
            result.adaptive_y = _adaptive_axis_map([(y, dense[k]) for k, (_, y) in points], scale, oy, strength)
            result.adaptive_strength = adaptive_strength
        result.placement_metrics = _placement_metrics(result, world, manual)
        break
    else:
        if not allow_geographic:
            raise SchematicLayoutError("; ".join(failures))
        for line in lines:
            for ident in line_stop_ids(mapdata, line.id):
                if ident not in nodes:
                    raise SchematicLayoutError(f"Transport {line.id}: no position for stop {ident}")
        # 地理草稿不吸附，但站点与水域仍须使用相同的网格单位。
        result.fallback_strategy = "geographic"
        result.spacing_m = spacing
        result.node_grid = {key: (x / spacing, y / spacing) for key, (x, y) in world.items()}
        result.transform = _fit(result.node_grid.values(), canvas)

    result.layout_failures = tuple(failures)
    return result
