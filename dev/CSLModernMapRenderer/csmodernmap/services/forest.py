"""在固定世界格网上提取林区，供预览和图片输出共同采样。"""
from math import ceil

import numpy as np
from PIL import Image, ImageFilter

from ..cmm.surface_model import SurfaceField, WorldTransform
from ..export_region import document_bounds
from ..map_extent import layer_grid_bounds, layer_grid_cell
from .surface_compiler import _signed_distance

CELL = 8
EDGE = 4
DEFAULT_COVERAGE = "standard"
THRESHOLDS = {
    "minimal": (42, 20), "low": (34, 16), "standard": (26, 12),
    "high": (19, 8), "maximal": (13, 5),
}


def coverage(config):
    if not isinstance(config, dict):
        raise ValueError("forest: expected an object")
    value = config.get("coverage", DEFAULT_COVERAGE)
    if not isinstance(value, str) or value not in THRESHOLDS:
        raise ValueError(f"Invalid forest.coverage: {value!r}")
    return value


def forest_grid(document):
    bounds = layer_grid_bounds(document)
    x, z, x1, z1 = bounds
    cell = layer_grid_cell(document, bounds, CELL)
    return WorldTransform(x, z, cell, ceil((z1-z)/cell), ceil((x1-x)/cell))


def _broad_support(grid):
    """64 米窗口每 32 米取一次，至少四个占用格，短轴标准差至少一个格。"""
    rows, cols = np.nonzero(grid)
    keep = np.zeros(len(rows), dtype=bool)
    stride = grid.shape[1] // 8 + 2
    for dy, dx in ((0, 0), (4, 0), (0, 4), (4, 4)):
        ids = ((rows+dy)//8)*stride + (cols+dx)//8
        u, v = (cols+dx) % 8, (rows+dy) % 8
        count = np.bincount(ids)
        denom = np.maximum(count, 1)

        def mean(values):
            return np.bincount(ids, values)/denom

        a, b = mean(u), mean(v)
        xx, yy, xy = mean(u*u)-a*a, mean(v*v)-b*b, mean(u*v)-a*b
        minor = (xx+yy-np.hypot(xx-yy, 2*xy))*.5
        keep |= ((count >= 4) & (minor >= 1))[ids]
    supported = np.zeros_like(grid)
    supported[rows[keep], cols[keep]] = 255
    return supported


def _blur(grid, meters):
    return np.asarray(Image.fromarray(grid).filter(ImageFilter.GaussianBlur(meters/CELL)))


def _compile(document, level):
    world = forest_grid(document)
    x, z, x1, z1 = world.bounds
    a, b, c, d = document_bounds(document)
    trees = document.trees
    mask = trees.independent_tree_mask((max(x, a), max(z, b), min(x1, c), min(z1, d)))
    cell = world.cell_meters
    rows = np.floor((trees.z[mask].astype('f8')-z)/cell).astype(np.intp)
    cols = np.floor((trees.x[mask].astype('f8')-x)/cell).astype(np.intp)
    occupied = np.zeros((world.rows, world.cols), dtype=np.uint8)
    occupied[rows, cols] = 255
    grid = np.pad(_broad_support(occupied), 16)
    broad, near = THRESHOLDS[level]
    dense = (_blur(grid, 24) >= broad) & (_blur(grid, 8) >= near)
    inside = (_blur(dense.astype('u1')*255, 16) >= 128)[16:-16, 16:-16]
    signed = np.rint(_signed_distance(inside, cell, 64)).astype('i2')
    signed = _blur((signed+128).astype('u1'), 8).astype('i2') - 128
    return SurfaceField(signed, "forest_signed_distance", "linear", "meters"), world


def forest_surface(session, level):
    session.service_cache.keep_only("forest", level)
    return session.service_cache.get_or_compute("forest", level, lambda: _compile(session.document, level))
