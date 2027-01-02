"""统一地理导出使用的世界范围和栅格尺寸。"""
from __future__ import annotations

import math

DEFAULT_WORLD = (-8640.0, -8640.0, 8640.0, 8640.0)
OUTPUT_ROTATIONS = (0, 90, 180, 270)


def output_rotation(value):
    try:
        rotation = int(value.strip().rstrip("°") if isinstance(value, str) else value or 0) % 360
    except (TypeError, ValueError) as exc:
        raise ValueError("rotation must be 0/90/180/270") from exc
    if rotation not in OUTPUT_ROTATIONS:
        raise ValueError("rotation must be 0/90/180/270")
    return rotation


def ordered_bounds(bounds):
    try:
        values = tuple(float(v) for v in bounds)
    except (TypeError, ValueError) as exc:
        raise ValueError("Selection must contain four numbers") from exc
    if len(values) != 4 or not all(math.isfinite(v) for v in values):
        raise ValueError("Selection must contain four finite coordinates")
    a, b, c, d = values
    return min(a, c), min(b, d), max(a, c), max(b, d)


def normalize_bounds(bounds, world=None):
    ordered = ordered_bounds(getattr(bounds, "bounds", bounds))
    return clip_bounds(ordered, normalize_bounds(world) if world is not None else None)


def clip_bounds(bounds, world):
    """将已排序的选区限在地图内。"""
    x0, z0, x1, z1 = bounds
    if world is not None:
        wx0, wz0, wx1, wz1 = world
        x0, z0, x1, z1 = max(x0, wx0), max(z0, wz0), min(x1, wx1), min(z1, wz1)
    if x1 - x0 <= 1e-6 or z1 - z0 <= 1e-6:
        raise ValueError("Selection has no area inside this map")
    return x0, z0, x1, z1


def oriented_spans(bounds, rotation):
    """已规范化的世界选区按画布方向取跨度。零度时宽沿 Z 轴，高沿 X 轴。"""
    x0, z0, x1, z1 = bounds
    dx, dz = x1 - x0, z1 - z0
    return (dx, dz) if rotation in (90, 270) else (dz, dx)


def output_spans(bounds, rotation=0):
    return oriented_spans(normalize_bounds(bounds or DEFAULT_WORLD), output_rotation(rotation))


def dimensions_from_spans(spans, long_edge):
    width, height = spans
    edge = int(long_edge)
    if edge < 1:
        raise ValueError("Output long edge must be positive")
    scale = edge / max(width, height)
    return max(1, round(width*scale)), max(1, round(height*scale))


def canvas_scale(width, height, spans):
    """按取整后的画布计算每米像素数和相对 4096 全图的倍率。"""
    scale = min(width / spans[0], height / spans[1])
    return scale, scale / (4096.0 / 17280.0)


def output_dimensions(bounds, long_edge, rotation=0):
    return dimensions_from_spans(output_spans(bounds, rotation), long_edge)


def size_pair(size):
    if isinstance(size, (tuple, list)):
        width, height = (int(v) for v in size)
    else:
        width = height = int(size)
    if min(width, height) < 1:
        raise ValueError("Output dimensions must be positive")
    return width, height


def document_bounds(document):
    from .map_extent import (_tile_bounds, _tile_info, cs2_export_bounds, document_game,
                             hundred_tiles_bounds, map_grid_unavailable)
    cs2 = document_game(document) == "cs2"
    if map_grid_unavailable(document) and not cs2:
        return _object_bounds(document)
    tiles = hundred_tiles_bounds(document)
    terrain = getattr(document, "terrain", None)
    if terrain is not None and terrain.rows > 0 and terrain.cols > 0 and terrain.cell > 0:
        x, z = float(terrain.origin.x), float(terrain.origin.z)
        bounds = (x, z, x + terrain.cols * terrain.cell, z + terrain.rows * terrain.cell)
        if cs2:
            exact = cs2_export_bounds(document, "terrain_bounds_xz")
            if exact is not None:
                try:
                    return clip_bounds(bounds, exact)
                except ValueError:
                    pass
        return normalize_bounds(bounds, tiles) if tiles is not None else bounds
    if cs2:
        city = cs2_export_bounds(document, "playable_bounds_xz")
        if city is not None:
            return city
        if map_grid_unavailable(document):
            return _object_bounds(document)
    return _tile_bounds(_tile_info(document)) or DEFAULT_WORLD


def _object_bounds(document):
    """Fit available city objects when the exporter cannot identify the tile grid."""
    def points():
        for node in getattr(document, "nodes", ()):
            yield node.pos
        for network in getattr(document, "networks", ()):
            yield from network.geometry.points
        for building in getattr(document, "buildings", ()):
            yield from building.footprint.points
        for stop in getattr(document, "stops", ()):
            yield stop.position

    x0 = z0 = math.inf
    x1 = z1 = -math.inf
    for point in points():
        if math.isfinite(point.x) and math.isfinite(point.z):
            x0, z0 = min(x0, point.x), min(z0, point.z)
            x1, z1 = max(x1, point.x), max(z1, point.z)
    if x0 == math.inf:
        return DEFAULT_WORLD
    padding = max(10.0, (x1 - x0) * .02, (z1 - z0) * .02)
    return x0-padding, z0-padding, x1+padding, z1+padding
