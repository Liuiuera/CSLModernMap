"""计算游戏地块范围及其与地形采样无关的尺寸。

CS1 的地块边长依据 Paradox 的 Maps & Themes 开发日志；CS2 的发布地图为 14336 米和 23 个地块。这些尺寸描述图像覆盖范围，不代表土地所有权或购买边界。"""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class TileGrid:
    game: str
    tile_m: float
    grid: int
    presets: tuple[int, ...]

    def limit(self, bounds) -> int:
        x0, z0, x1, z1 = bounds
        return max(0, min(self.grid, math.floor(
            min(x1 - x0, z1 - z0) / self.tile_m + 1e-8)))


TILE_GRIDS = {
    "cs1": TileGrid("cs1", 1920.0, 9, (1, 3, 5, 9)),
    "cs2": TileGrid("cs2", 14336.0 / 23.0, 23, (3, 9, 15, 21, 23)),
}
CS2_STANDARD_SPAN = 14336.0
MIN_OVERVIEW_ZOOM = 8


def overview_min_zoom(bounds):
    """在原版最大外围范围以上，每翻倍允许缩小一级。"""
    x, z, east, north = bounds
    ratio = max(east - x, north - z) / (4 * CS2_STANDARD_SPAN)
    return max(0, MIN_OVERVIEW_ZOOM - math.ceil(math.log2(max(1, ratio))))


def square_region(bounds, side, center=(.5, .5)):
    """在指定范围内保留固定尺寸的正方形，并按世界坐标 X/Z 比例定位中心。"""
    x0, z0, x1, z1 = bounds
    half = min(side, x1 - x0, z1 - z0) / 2
    cx = min(max(x0 + center[0] * (x1 - x0), x0 + half), x1 - half)
    cz = min(max(z0 + center[1] * (z1 - z0), z0 + half), z1 - half)
    return cx - half, cz - half, cx + half, cz + half


def document_game(document) -> str:
    origin = getattr(getattr(document, "metadata", None), "origin", None)
    return str(getattr(origin, "game", "")).strip().lower()


def _tile_info(document):
    raw = getattr(document, "extensions", {}).get("map_tile_grid")
    return raw if isinstance(raw, dict) else {}


def map_grid_unavailable(document):
    return _tile_info(document).get("source") == "unavailable"


def document_tile_grid(document) -> TileGrid | None:
    default = TILE_GRIDS.get(document_game(document))
    raw = _tile_info(document)
    if raw.get("source") == "unavailable":
        return None
    if not raw:
        return default
    try:
        cols, rows, size = raw["columns"], raw["rows"], float(raw["tile_size_m"])
        grid = min(cols, rows)
        if type(cols) is not int or type(rows) is not int or grid <= 0 or not (0 < size < math.inf):
            return default
    except (KeyError, TypeError, ValueError, OverflowError):
        return default
    presets = default.presets if default else ()
    return TileGrid(document_game(document), size, grid, tuple(sorted({n for n in presets if n < grid} | {grid})))


def _tile_bounds(raw):
    try:
        x, z = map(float, raw["origin"])
        size = float(raw["tile_size_m"])
        east, north = x + raw["columns"] * size, z + raw["rows"] * size
        if -math.inf < x < east < math.inf and -math.inf < z < north < math.inf:
            return x, z, east, north
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def hundred_tiles_bounds(document):
    """CS1 百格地图以地块边缘为界，忽略高度样点多出的半格。"""
    raw = _tile_info(document)
    if document_game(document) == "cs1" and raw.get("columns") == raw.get("rows") == 10:
        return _tile_bounds(raw)


def cs2_export_bounds(document, key):
    if document_game(document) != "cs2":
        return None
    meta = getattr(document, "extensions", {}).get("cs2")
    if not isinstance(meta, dict):
        return None
    raw = meta.get(key)
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        x, z, east, north = map(float, raw)
    except (ValueError, TypeError, OverflowError):
        return None
    if -math.inf < x < east < math.inf and -math.inf < z < north < math.inf:
        return x, z, east, north


def _expanded_cs2(bounds):
    return max(bounds[2] - bounds[0], bounds[3] - bounds[1]) > CS2_STANDARD_SPAN + .01


def layer_grid_bounds(document):
    """用于地表与区划掩膜的固定格线，局部视图仍对齐同一原点。"""
    from .export_region import DEFAULT_WORLD, document_bounds
    if document_game(document) == "cs2":
        city = document_city_bounds(document)
        return city if _expanded_cs2(city) else DEFAULT_WORLD
    if map_grid_unavailable(document):
        return document_bounds(document)
    return hundred_tiles_bounds(document) or DEFAULT_WORLD


def layer_grid_cell(document, bounds, cell):
    """扩展地图的全图栅格保持在约 2160×2160 格以内。"""
    if document_game(document) == "cs2" and _expanded_cs2(bounds):
        span = max(bounds[2] - bounds[0], bounds[3] - bounds[1])
        return cell * max(1, math.ceil(span / (2160 * cell)))
    return cell


def grid_window(bounds, view, cell, *, centers=False):
    """取可见范围的首末行列；区划的输入点位于格心。"""
    x, z, east, north = bounds
    x0, z0, x1, z1 = view
    x0, z0, x1, z1 = max(x0, x), max(z0, z), min(x1, east), min(z1, north)
    if x1 <= x0 or z1 <= z0:
        return None
    last_col = round((east - x) / cell) - 1
    last_row = round((north - z) / cell) - 1
    offset = 0.5 if centers else 0.0
    col0 = max(0, min(last_col, math.floor((x0 - x) / cell - offset)))
    row0 = max(0, min(last_row, math.floor((z0 - z) / cell - offset)))
    col1 = max(0, min(last_col, math.ceil((x1 - x) / cell - offset)))
    row1 = max(0, min(last_row, math.ceil((z1 - z) / cell - offset)))
    if col1 <= col0 or row1 <= row0:
        return None
    return col0, row0, col1, row1


def document_city_bounds(document):
    """城市地块范围不随 CS2 外围地形扩大。"""
    from .export_region import document_bounds
    bounds = document_bounds(document)
    if document_game(document) != "cs2":
        return bounds
    x0, z0, x1, z1 = bounds
    city = cs2_export_bounds(document, "playable_bounds_xz") or _tile_bounds(_tile_info(document))
    if city is None:
        grid = document_tile_grid(document)
        if grid is None:
            return bounds
        cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
        half = grid.grid * grid.tile_m / 2
        city = cx - half, cz - half, cx + half, cz + half
    a, b, c, d = city
    left, bottom, right, top = max(x0, a), max(z0, b), min(x1, c), min(z1, d)
    return (left, bottom, right, top) if left < right and bottom < top else bounds


def document_has_outside_terrain(document):
    from .export_region import document_bounds
    if document_game(document) != "cs2":
        return False
    terrain = document.terrain
    if min(terrain.rows, terrain.cols) <= 0:
        return False
    x, z, east, north = document_bounds(document)
    a, b, c, d = document_city_bounds(document)
    tolerance = terrain.cell if cs2_export_bounds(document, "terrain_bounds_xz") is None else .01
    return max(a - x, b - z, east - c, north - d) > tolerance
