"""按场景特征加权选取随机特写区域。"""
from __future__ import annotations

import math
import random

import numpy as np

from .cmm.model import MapDocument, NetworkKind, RoadLevel, TransitKind
from .layers.district_layer import visible_administrative_districts

SCENE_FEATURES = (
    "overall", "terrain", "forest", "water", "roads", "railway",
    "transports", "buildings", "zones", "poi",
)


def _world_bounds(mapdata: MapDocument):
    """地图世界范围 (x0, z0, x1, z1)：terrain 网格优先，兜底实体包围盒外扩。

    完整存档覆盖 -8640~8640；裁剪小存档按自身地形网格范围，保证特写窗口
    始终落在有效数据内。
    """
    from .export_region import document_bounds
    from .map_extent import hundred_tiles_bounds
    t = mapdata.terrain
    if hundred_tiles_bounds(mapdata) is not None or (t.cols > 0 and t.rows > 0 and t.cell > 0):
        return document_bounds(mapdata)
    from itertools import chain
    points = chain((n.pos for n in mapdata.nodes),
                   (p for s in mapdata.networks for p in s.geometry.points),
                   (p for b in mapdata.buildings for p in b.footprint.points),
                   (p for d in mapdata.administrative_districts
                    for p in (d.boundary.points if d.boundary and d.boundary.points else (d.label_point,))
                    if p is not None))
    xs, zs = [], []
    for point in points:
        xs.append(point.x)
        zs.append(point.z)
    return (min(xs, default=0.) - 100, min(zs, default=0.) - 100,
            max(xs, default=0.) + 100, max(zs, default=0.) + 100)


def _block_reduce(arr, origin_x: float, origin_z: float, cell: float,
                  x0: float, z0: float, x1: float, z1: float, grid: int,
                  func) -> np.ndarray:
    """把世界范围映射到 grid×grid，每格对 arr 块执行 func（mean/std 等）。"""
    rows, cols = arr.shape
    out = np.zeros((grid, grid), dtype=float)
    if rows == 0 or cols == 0 or cell <= 0:
        return out

    def spans(start, end, origin, limit):
        edges = [(start + (end - start) * i / grid - origin) / cell for i in range(grid + 1)]
        return [(i, max(0, math.floor(a)), min(limit, math.ceil(b)))
                for i, (a, b) in enumerate(zip(edges, edges[1:]))]

    columns = spans(x0, x1, origin_x, cols)
    for gz, za, zb in spans(z0, z1, origin_z, rows):
        if zb > za:
            for gx, xa, xb in columns:
                if xb > xa:
                    out[gz, gx] = func(arr[za:zb, xa:xb])
    return out


def _point_grid(xs, zs, grid: int, x0: float, z0: float,
                x1: float, z1: float) -> np.ndarray:
    """点集 → grid×grid 计数网格（行=z，列=x）。"""
    out = np.zeros((grid, grid), dtype=float)
    if not xs:
        return out
    gx = np.clip(((np.asarray(xs) - x0) / (x1 - x0) * grid).astype(int), 0, grid - 1)
    gz = np.clip(((np.asarray(zs) - z0) / (z1 - z0) * grid).astype(int), 0, grid - 1)
    np.add.at(out, (gz, gx), 1)
    return out


def _seg_len_grid(mapdata: MapDocument, grid: int, x0: float, z0: float,
                  x1: float, z1: float, pred) -> np.ndarray:
    """线段折线长度网格：类型满足 pred 的段按中点归格、长度累加。"""
    acc = np.zeros((grid, grid), dtype=float)
    span_x, span_z = x1 - x0, z1 - z0
    if span_x <= 0 or span_z <= 0:
        return acc
    for seg in mapdata.networks:
        if not pred(seg):
            continue
        pts = mapdata.network_points(seg)
        if len(pts) < 2:
            continue
        length = 0.0
        mx = mz = 0.0
        px, pz = pts[0].x, pts[0].z
        for p in pts[1:]:
            length += math.hypot(p.x - px, p.z - pz)
            px, pz = p.x, p.z
        for p in pts:
            mx += p.x
            mz += p.z
        n = len(pts)
        if length <= 0:
            continue
        gx = int((mx / n - x0) / span_x * grid)
        gz = int((mz / n - z0) / span_z * grid)
        if 0 <= gx < grid and 0 <= gz < grid:
            acc[gz, gx] += length
    return acc


def _feature_grid(mapdata: MapDocument, scene: str, grid: int,
                  x0: float, z0: float, x1: float, z1: float) -> np.ndarray:
    """场景键 → 特征网格（值越大越可能被特写）。"""
    t = mapdata.terrain
    if scene == "forest":
        trees = mapdata.trees
        if not trees or not trees.count:
            return np.zeros((grid, grid))
        valid = trees.independent_tree_mask((x0, z0, x1, z1))
        return np.histogram2d(trees.z[valid], trees.x[valid], bins=grid,
                              range=((z0, z1), (x0, x1)))[0]
    if scene == "water":
        if t.water_depth.values is not None and t.water_depth.values.size:
            return _block_reduce(t.water_depth.values, t.origin.x, t.origin.z, t.cell,
                                 x0, z0, x1, z1, grid, lambda a: (a > 0.2).mean())
        return np.zeros((grid, grid))
    if scene == "terrain":
        if t.height.values is not None and t.height.values.size:
            return _block_reduce(t.height.values, t.origin.x, t.origin.z, t.cell,
                                 x0, z0, x1, z1, grid, lambda a: np.std(a, dtype=float))
        return np.zeros((grid, grid))
    if scene == "roads":
        return _seg_len_grid(mapdata, grid, x0, z0, x1, z1,
                             lambda st: st.kind is NetworkKind.ROAD or st.level is RoadLevel.HIGHWAY)
    if scene == "railway":
        return _seg_len_grid(mapdata, grid, x0, z0, x1, z1,
                             lambda st: st.is_track or bool(st.track_kinds))
    if scene in ("transports", "poi"):
        xs, zs = [], []
        if scene == "poi":
            for po in mapdata.procedural_objects:
                xs.append(po.pos.x)
                zs.append(po.pos.z)
        native = mapdata.metadata.origin.game.casefold() == "cs2"
        for line in mapdata.transit_lines:
            if scene == "poi" and line.kind is not TransitKind.BUS:
                continue
            route = mapdata.primary_route(line.id)
            if route is None:
                continue
            for ident in route.stop_ids:
                stop = mapdata.stop(ident)
                if stop is None:
                    continue
                node = mapdata.node(stop.network_node_id) if not native and stop.network_node_id is not None else None
                pos = node.pos if node is not None else stop.position
                xs.append(pos.x)
                zs.append(pos.z)
        return _point_grid(xs, zs, grid, x0, z0, x1, z1)
    if scene == "buildings":
        xs, zs = [], []
        for b in mapdata.buildings:
            pts = b.footprint.points
            if not pts:
                continue
            n = len(pts)
            xs.append(sum(p.x for p in pts) / n)
            zs.append(sum(p.z for p in pts) / n)
        return _point_grid(xs, zs, grid, x0, z0, x1, z1)
    if scene == "zones":
        xs, zs = [], []
        counts = np.zeros((grid, grid), dtype=float)
        for district in visible_administrative_districts(mapdata) + mapdata.park_zones:
            if district.grid_outline:
                # Count each axis independently; never expand the Cartesian product.
                cell = district.grid_cell
                for west, south, east, north in district.grid_outline.rectangles(cell):
                    cols = west + (np.arange(round((east-west)/cell)) + .5)*cell
                    rows = south + (np.arange(round((north-south)/cell)) + .5)*cell
                    gx = np.clip(((cols-x0)/(x1-x0)*grid).astype(int), 0, grid-1)
                    gz = np.clip(((rows-z0)/(z1-z0)*grid).astype(int), 0, grid-1)
                    ix, nx = np.unique(gx, return_counts=True)
                    iz, nz = np.unique(gz, return_counts=True)
                    counts[np.ix_(iz, ix)] += nz[:, None]*nx
            for point in district.grid_points:
                xs.append(point.x)
                zs.append(point.z)
        return counts + _point_grid(xs, zs, grid, x0, z0, x1, z1)
    # overall：建筑为主、道路/轨道为辅的混合场（各特征归一后加权）
    b = _feature_grid(mapdata, "buildings", grid, x0, z0, x1, z1)
    out = b.astype(float)
    for scene_key, weight in (("roads", 0.6), ("railway", 0.4)):
        f = _feature_grid(mapdata, scene_key, grid, x0, z0, x1, z1)
        if f.max() > 0:
            out += weight * f / f.max()
    return out


def closeup_region(
    mapdata: MapDocument,
    scene: str = "overall",
    rng: random.Random | None = None,
    grid: int = 24,
    span_frac: tuple[float, float] = (0.15, 0.30),
    span_range: tuple[float, float] = (400.0, 2500.0),
    *,
    require_features: bool = False,
) -> tuple[float, float, float, float] | None:
    """按场景特征加权随机选取特写区域 (x0, z0, x1, z1)（游戏坐标）。

    scene 见 SCENE_FEATURES。特征为空时默认取中心区域，require_features 启用时返回 None。
    跨度按地图尺寸自适应（span_frac 比例），并钳制在 span_range 内。
    """
    rng = rng or random.Random()
    if scene not in SCENE_FEATURES:
        scene = "overall"
    x0, z0, x1, z1 = _world_bounds(mapdata)
    w, h = x1 - x0, z1 - z0
    if w <= 0 or h <= 0:
        return None if require_features else (x0, z0, x1, z1)
    cell = _feature_cell(mapdata, scene, grid, (x0, z0, x1, z1), rng)
    if cell is None:
        if require_features:
            return None
        gy = gx = grid // 2
    else:
        gy, gx = map(int, cell)
    cell_w = w / grid
    cx = x0 + (gx + rng.uniform(0.25, 0.75)) * cell_w
    cz = z0 + (gy + rng.uniform(0.25, 0.75)) * cell_w
    return _closeup_window((cx, cz), (x0, z0, x1, z1), rng,
                           span_frac=span_frac, span_range=span_range)


def _feature_cell(mapdata, scene, grid, bounds, rng):
    features = _feature_grid(mapdata, scene, grid, *bounds)
    cells = np.argwhere(features > 0)
    if not len(cells):
        return None
    weights = features[cells[:, 0], cells[:, 1]]
    return cells[_weighted_index(weights, rng)]


def _weighted_index(weights, rng):
    return rng.choices(range(len(weights)), weights=weights, k=1)[0]


def _closeup_window(center, bounds, rng, *, span_frac=(0.15, 0.30),
                    span_range=(400.0, 2500.0)):
    x0, z0, x1, z1 = bounds
    w, h = x1 - x0, z1 - z0
    cx, cz = center
    half = rng.uniform(span_frac[0], span_frac[1]) * min(w, h) / 2.0
    half = min(max(half, span_range[0] / 2.0), span_range[1] / 2.0)
    half = min(half, min(w, h) / 2.0 - 1.0)
    if half <= 0:
        half = min(w, h) / 4.0
    cx = min(max(cx, x0 + half), x1 - half)
    cz = min(max(cz, z0 + half), z1 - half)
    return (cx - half, cz - half, cx + half, cz + half)
