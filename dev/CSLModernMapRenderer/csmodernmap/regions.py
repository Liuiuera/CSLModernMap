"""按场景特征加权选取随机特写区域。"""
from __future__ import annotations

import math
import random

import numpy as np

from .data import MapData
from .layers.district_layer import visible_administrative_districts

SCENE_FEATURES = (
    "overall", "terrain", "water", "roads", "railway",
    "transports", "buildings", "zones", "poi",
)


def _world_bounds(mapdata: MapData):
    """地图世界范围 (x0, z0, x1, z1)：terrain 网格优先，兜底实体包围盒外扩。

    完整存档覆盖 -8640~8640；裁剪小存档按自身地形网格范围，保证特写窗口
    始终落在有效数据内。
    """
    expanded = getattr(mapdata, "expanded_city_bounds", None)
    if expanded is not None:
        return expanded
    t = mapdata.terrain
    if t.width > 0 and t.height > 0 and t.cell > 0:
        return (t.origin_x, t.origin_z,
                t.origin_x + t.width * t.cell, t.origin_z + t.height * t.cell)
    x0, z0, x1, z1 = mapdata.bounds_2d()
    pad = 100.0
    return (x0 - pad, z0 - pad, x1 + pad, z1 + pad)


def _block_reduce(arr, origin_x: float, origin_z: float, cell: float,
                  x0: float, z0: float, x1: float, z1: float, grid: int,
                  func) -> np.ndarray:
    """把世界范围映射到 grid×grid，每格对 arr 块执行 func（mean/std 等）。"""
    rows, cols = arr.shape
    out = np.zeros((grid, grid), dtype=float)
    if rows == 0 or cols == 0 or cell <= 0:
        return out
    for gz in range(grid):
        za = int(np.floor((z0 + (z1 - z0) * gz / grid - origin_z) / cell))
        zb = int(np.ceil((z0 + (z1 - z0) * (gz + 1) / grid - origin_z) / cell))
        za = max(0, min(rows, za))
        zb = max(0, min(rows, zb))
        if zb <= za:
            continue
        for gx in range(grid):
            xa = int(np.floor((x0 + (x1 - x0) * gx / grid - origin_x) / cell))
            xb = int(np.ceil((x0 + (x1 - x0) * (gx + 1) / grid - origin_x) / cell))
            xa = max(0, min(cols, xa))
            xb = max(0, min(cols, xb))
            if xb <= xa:
                continue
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


def _seg_len_grid(mapdata: MapData, grid: int, x0: float, z0: float,
                  x1: float, z1: float, pred) -> np.ndarray:
    """线段折线长度网格：类型满足 pred 的段按中点归格、长度累加。"""
    acc = np.zeros((grid, grid), dtype=float)
    span_x, span_z = x1 - x0, z1 - z0
    if span_x <= 0 or span_z <= 0:
        return acc
    for seg in mapdata.segments:
        st = (mapdata.segment_types.get(seg.name)
              or mapdata.segment_types.get(seg.icls))
        if st is None or not pred(st):
            continue
        pts = seg.points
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


def _feature_grid(mapdata: MapData, scene: str, grid: int,
                  x0: float, z0: float, x1: float, z1: float) -> np.ndarray:
    """场景键 → 特征网格（值越大越可能被特写）。"""
    t = mapdata.terrain
    if scene == "water":
        if t.watermap is not None and t.watermap.size:
            return _block_reduce(t.watermap, t.origin_x, t.origin_z, t.cell,
                                 x0, z0, x1, z1, grid, lambda a: (a > 0.2).mean())
        return np.zeros((grid, grid))
    if scene == "terrain":
        if t.heightmap is not None and t.heightmap.size:
            return _block_reduce(t.heightmap, t.origin_x, t.origin_z, t.cell,
                                 x0, z0, x1, z1, grid, np.std)
        return np.zeros((grid, grid))
    if scene == "roads":
        return _seg_len_grid(mapdata, grid, x0, z0, x1, z1,
                             lambda st: bool(st.road or st.highway))
    if scene == "railway":
        return _seg_len_grid(mapdata, grid, x0, z0, x1, z1,
                             lambda st: bool(st.is_rail))
    if scene == "transports":
        xs, zs = [], []
        for tr in mapdata.transports:
            for stop in tr.stops:
                no = mapdata.node(stop.node_id)
                if no is not None:
                    xs.append(no.pos.x)
                    zs.append(no.pos.z)
        return _point_grid(xs, zs, grid, x0, z0, x1, z1)
    if scene == "buildings":
        xs, zs = [], []
        for b in mapdata.buildings:
            pts = b.points
            if not pts:
                continue
            n = len(pts)
            xs.append(sum(p.x for p in pts) / n)
            zs.append(sum(p.z for p in pts) / n)
        return _point_grid(xs, zs, grid, x0, z0, x1, z1)
    if scene == "zones":
        xs, zs = [], []
        for d in visible_administrative_districts(mapdata):
            for gx_, gz_ in d.grid_points:
                xs.append(gx_)
                zs.append(gz_)
        for pk in mapdata.parks:
            for gx_, gz_ in pk.grid_points:
                xs.append(gx_)
                zs.append(gz_)
        return _point_grid(xs, zs, grid, x0, z0, x1, z1)
    if scene == "poi":
        xs, zs = [], []
        for po in mapdata.procedural_objects:
            xs.append(po.pos.x)
            zs.append(po.pos.z)
        for tr in mapdata.transports:
            if tr.type == "Bus":
                for stop in tr.stops:
                    no = mapdata.node(stop.node_id)
                    if no is not None:
                        xs.append(no.pos.x)
                        zs.append(no.pos.z)
        return _point_grid(xs, zs, grid, x0, z0, x1, z1)
    # overall：建筑为主、道路/轨道为辅的混合场（各特征归一后加权）
    b = _feature_grid(mapdata, "buildings", grid, x0, z0, x1, z1)
    out = b.astype(float)
    for scene_key, weight in (("roads", 0.6), ("railway", 0.4)):
        f = _feature_grid(mapdata, scene_key, grid, x0, z0, x1, z1)
        if f.max() > 0:
            out += weight * f / f.max()
    return out


def closeup_region(
    mapdata: MapData,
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
    feat = _feature_grid(mapdata, scene, grid, x0, z0, x1, z1)
    if feat.sum() <= 0:
        if require_features:
            return None
        gy = gx = grid // 2
    else:
        cand = np.argwhere(feat > 0)
        weights = feat[cand[:, 0], cand[:, 1]].astype(float)
        pick = _weighted_index(weights, rng)
        gy, gx = int(cand[pick, 0]), int(cand[pick, 1])
    cell_w = w / grid
    cx = x0 + (gx + rng.uniform(0.25, 0.75)) * cell_w
    cz = z0 + (gy + rng.uniform(0.25, 0.75)) * cell_w
    return _closeup_window((cx, cz), (x0, z0, x1, z1), rng,
                           span_frac=span_frac, span_range=span_range)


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
