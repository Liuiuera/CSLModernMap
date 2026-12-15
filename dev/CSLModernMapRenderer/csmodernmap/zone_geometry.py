"""计算设施导出分区多边形的精确并集。"""
from __future__ import annotations

from collections import defaultdict
from math import ceil

import shapely as sh

from .surface_geometry import polygon_rings, surface
import contourpy
import numpy as np
from PIL import Image, ImageFilter


def district_grid_mask(items, cell, bounds, view):
    from .map_extent import grid_window
    window = grid_window(bounds, view, cell, centers=True)
    if window is None:
        return None
    col0, row0, col1, row1 = window
    x, z = bounds[:2]
    mask = np.zeros((row1 - row0 + 1, col1 - col0 + 1), dtype=np.int32)
    # 按绝对格心索引定位，局部范围和坐标取整过的旧文件仍使用同一格线。
    for index, item in enumerate(items):
        if not item.grid_points:
            continue
        points = np.asarray(item.grid_points_xz, dtype=np.float64)
        cols = np.rint((points[:, 0] - x) / cell - 0.5).astype(int)
        rows = np.rint((points[:, 1] - z) / cell - 0.5).astype(int)
        visible = (cols >= col0) & (cols <= col1) & (rows >= row0) & (rows <= row1)
        mask[rows[visible] - row0, cols[visible] - col0] = index + 1
    return mask, x + col0 * cell, z + row0 * cell


def grid_rings(arr, val: int, cell: float, ox: float, oz: float, upscale: int, smooth_blur: float):
    """按掩膜值提取世界坐标轮廓，保留外环、孔洞和半格偏移。"""
    selected = arr == val
    rows = np.flatnonzero(selected.any(axis=1))
    if not rows.size:
        return []
    cols = np.flatnonzero(selected.any(axis=0))
    # 为 Pillow 的多轮盒式模糊和双线性插值留足邻格，触及地图边缘时保持原边界。
    pad = ceil(6 * max(smooth_blur or 0, 0)) + 4
    x0, y0 = max(0, int(cols[0])-pad), max(0, int(rows[0])-pad)
    m = selected[y0:rows[-1]+pad+1, x0:cols[-1]+pad+1].astype(np.uint8) * 255
    img = Image.fromarray(m, mode='L')
    if smooth_blur is not None and smooth_blur > 0.05:
        img = img.filter(ImageFilter.GaussianBlur(smooth_blur))
    if upscale > 1:
        img = img.resize((img.width * upscale, img.height * upscale), Image.BILINEAR)
    z = np.asarray(img, dtype=np.float32) / 255.0
    # 轮廓插值前恢复全图坐标，保持原浮点运算顺序。
    x = x0 * upscale + np.arange(img.width, dtype=float)
    y = y0 * upscale + np.arange(img.height, dtype=float)
    res = contourpy.contour_generator(x=x, y=y, z=z).filled(0.5, 1.5)
    lines = res[0] if isinstance(res[0], (list, tuple)) else (res[0],)
    pointss = res[1] if isinstance(res[1], (list, tuple)) else (res[1],)
    rings = []
    for ln, offs in zip(lines, pointss):
        offs = np.asarray(offs)
        for i in range(len(offs) - 1):
            ring = ln[offs[i]:offs[i + 1]]
            if len(ring) >= 3:
                rings.append(ring)
    step = cell / upscale
    return [(ox, oz) + (ring + 0.5) * step for ring in rings]


def functional_zone_geometries(zones):
    """返回代表区域、含孔洞的多边形及全部源标识；仅处理边界区域，保留分离区域和孔洞。"""

    groups = defaultdict(list)
    for zone in zones:
        if zone.grid_points or not zone.boundary:
            continue
        key = ("owner", zone.owner_building_id) if zone.owner_building_id else ("zone", zone.id)
        groups[key].append(zone)
    for _key, members in sorted(groups.items()):
        members.sort(key=lambda item: int(item.id))
        shapes = [surface([(p.x, p.z) for p in zone.boundary.points]) for zone in members]
        polygons = polygon_rings(sh.union_all(shapes))
        if polygons:
            yield members[0], polygons, [int(item.id) for item in members]
