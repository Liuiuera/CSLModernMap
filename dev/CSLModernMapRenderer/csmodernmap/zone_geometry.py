"""区划网格轮廓与设施边界并集。"""
from __future__ import annotations

from collections import defaultdict
from math import ceil

import contourpy
import numpy as np
from PIL import Image, ImageFilter

from .path_model import chaikin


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
        if item.grid_outline:
            outline = item.grid_outline
            if item.grid_cell != cell:
                raise ValueError("District outlines use inconsistent grid sizes")
            dx = round((outline.origin[0]-x)/cell)
            dz = round((outline.origin[1]-z)/cell)
            for top, bottom, xs in outline.bands:
                lo, hi = max(top+dz, row0), min(bottom+dz, row1+1)
                if lo >= hi:
                    continue
                for left, right in zip(xs[::2], xs[1::2]):
                    start, end = max(left+dx, col0), min(right+dx, col1+1)
                    if start < end:
                        mask[lo-row0:hi-row0, start-col0:end-col0] = index + 1
            continue
        if not item.grid_points:
            continue
        points = np.asarray(item.grid_points_xz, dtype=np.float64)
        cols = np.rint((points[:, 0] - x) / cell - 0.5).astype(int)
        rows = np.rint((points[:, 1] - z) / cell - 0.5).astype(int)
        visible = (cols >= col0) & (cols <= col1) & (rows >= row0) & (rows <= row1)
        mask[rows[visible] - row0, cols[visible] - col0] = index + 1
    return mask, x + col0 * cell, z + row0 * cell


def grid_rings(arr, val: int, cell: float, ox: float, oz: float, upscale: int, smooth_blur: float, *, grouped=False):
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
    step = cell / upscale
    for ln, offs in zip(lines, pointss):
        polygon = []
        offs = np.asarray(offs)
        for i in range(len(offs) - 1):
            ring = ln[offs[i]:offs[i + 1]]
            if len(ring) >= 3:
                polygon.append((ox, oz) + (ring + 0.5) * step)
        if polygon:
            if grouped:
                rings.append(polygon)
            else:
                rings.extend(polygon)
    return rings


def smooth_grid_rings(mask, value, cell, cfg, transform, *, default_blur=1.0, grouped=False):
    array, ox, oz = mask
    blur = float(cfg.get("smooth_blur", default_blur) or 0.0)
    upscale = max(1, int(cfg.get("contour_upscale", 2) or 1))
    iterations = int(cfg.get("smooth_iters", 3) or 0)

    def smooth(ring):
        # PNG 先换算为像素，预览在世界坐标中平滑，保留各自的浮点运算顺序。
        if transform is not None:
            ring = [transform(float(x), float(z)) for x, z in ring]
        return chaikin(ring, iterations)

    for part in grid_rings(array, value, cell, ox, oz, upscale, blur, grouped=grouped):
        yield [smooth(ring) for ring in part] if grouped else smooth(part)


def _round_corners(ring, cfg):
    """Quadratic fillets in grid units. Neighbouring corners never share a tangent."""
    corners = np.asarray(ring, dtype=np.float64)
    iterations = int(cfg.get("smooth_iters", 3) or 0)
    blur = float(cfg.get("smooth_blur", 1.) or 0.)
    if iterations <= 0 or blur <= 0:
        return corners
    # Confine each bend to its own half-cell. Keep long straight reaches straight.
    radius = min(.49, blur * .45)
    a = radius * np.sign(np.roll(corners, 1, axis=0) - corners)
    b = radius * np.sign(np.roll(corners, -1, axis=0) - corners)
    t = np.linspace(0., 1., 1 + 2**min(iterations, 5))[None, :, None]
    curve = corners[:, None, :] + a[:, None, :]*(1.-t)**2 + b[:, None, :]*t**2
    return curve.reshape(-1, 2)


def _vector_polygons(outline, cell, cfg, transform):
    """Integer rings may have disconnected exteriors and islands inside holes."""
    from shapely import Polygon, STRtree

    rings = [_round_corners(ring, cfg)*cell + outline.origin for ring in outline.rings]
    if len(rings) == 1:
        groups = [[0]]
    else:
        shapes = [Polygon(r) for r in rings]
        areas = [poly.area for poly in shapes]
        tree = STRtree(shapes)
        outers = {}
        groups = []
        for i in sorted(range(len(shapes)), key=areas.__getitem__, reverse=True):
            containers = tree.query(shapes[i], predicate="covered_by")
            parent = min((j for j in containers if areas[j] > areas[i]),
                         key=areas.__getitem__, default=None)
            if parent in outers:
                outers[parent].append(i)
            else:
                outers[i] = [i]
                groups.append(outers[i])
    for indices in groups:
        yield [[transform(float(x), float(z)) for x, z in rings[i]]
               if transform else rings[i].tolist() for i in indices]


def district_contours(items, cell, cfg, bounds, view, transform=None):
    """Yield each district's list of polygons, one exterior followed by its holes."""
    mask = None
    vector = cfg.get("vector_smoothing", False)
    if any(item.grid_points or (item.grid_outline and not vector) for item in items):
        if cell <= 0:
            # 旧文件格心可能取整。用总跨度还原间距，避免把 19.2 算成 19。
            xs = [p.x for item in items for p in item.grid_points]
            xs = np.unique(np.round(xs, 1))
            if len(xs) > 1:
                cell = float((xs[-1] - xs[0]) / (len(xs) - 1))
        if cell > 0:
            mask = district_grid_mask(items, cell, bounds, view)
    for index, item in enumerate(items):
        if item.grid_outline and vector:
            polygons = _vector_polygons(item.grid_outline, item.grid_cell, cfg, transform)
        elif item.grid_points or item.grid_outline:
            polygons = (smooth_grid_rings(mask, index + 1, cell, cfg, transform, grouped=True)
                        if mask is not None else ())
        else:
            ring = [transform(p.x, p.z) if transform else (p.x, p.z) for p in item.boundary.points]
            polygons = ((ring,),)
        yield item, polygons


def functional_zone_geometries(zones):
    """返回代表区域、含孔洞的多边形及全部源标识；仅处理边界区域，保留分离区域和孔洞。"""
    from .services.poi.facility import _point_in_ring

    groups = defaultdict(list)
    for zone in zones:
        if zone.grid_points or not zone.boundary:
            continue
        key = ("owner", zone.owner_building_id) if zone.owner_building_id else ("zone", zone.id)
        groups[key].append(zone)
    if not groups:
        return
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPainterPath
    for _key, members in sorted(groups.items()):
        members.sort(key=lambda item: int(item.id))
        path = QPainterPath()
        for zone in members:
            points = zone.boundary.points
            if len(points) < 3:
                continue
            part = QPainterPath()
            part.setFillRule(Qt.FillRule.WindingFill)
            part.moveTo(points[0].x, points[0].z)
            for point in points[1:]:
                part.lineTo(point.x, point.z)
            part.closeSubpath()
            path = path.united(part)
        rings = [[(point.x(), point.y()) for point in polygon]
                 for polygon in path.toSubpathPolygons() if len(polygon) >= 4]
        def area(ring):
            return abs(sum(a[0]*b[1] - b[0]*a[1]
                           for a, b in zip(ring, ring[1:])))
        rings.sort(key=area, reverse=True)
        depths, polygons, outer_indices = [], [], {}
        for index, ring in enumerate(rings):
            candidates = [i for i in range(index)
                          if _point_in_ring(*ring[0], rings[i])]
            parent = max(candidates) if candidates else None
            depth = depths[parent] + 1 if parent is not None else 0
            depths.append(depth)
            if depth % 2 == 0:
                outer_indices[index] = len(polygons)
                polygons.append([ring])
            else:
                polygons[outer_indices[parent]].append(ring)
        if polygons:
            yield members[0], polygons, [int(item.id) for item in members]
