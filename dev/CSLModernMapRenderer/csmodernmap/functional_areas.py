from collections import Counter, defaultdict

import numpy as np
from shapely import Polygon, STRtree, points
from PIL import Image, ImageDraw, ImageFilter

from .building_categories import building_categories
from .built_area import _dilate_binary, _mask_polygons
from .spatial import building_bbox
from .map_extent import grid_window, layer_grid_bounds, layer_grid_cell
from .natural_landscape import is_natural_landscape

CELL = 10
# 方窗半径（格）与最低覆盖密度（0–255）。标准档保持 50 米方窗。
AREA_COVERAGE = {"low": (1, 100), "standard": (2, 48), "high": (4, 32)}


def functional_areas(session, coverage):
    """按邻域内各类建筑覆盖密度划分片区。所有类别共用一张互斥的归属图。"""
    radius, min_density = AREA_COVERAGE[coverage]
    document = session.document
    categories = building_categories(document)
    hidden = session.facility_container_ids()
    game = document.metadata.origin.game.lower()
    groups = defaultdict(list)
    for b in document.buildings:
        category = categories[b.id]
        if b.id in hidden or is_natural_landscape(b, game) or len(b.footprint.points) < 3:
            continue
        if category in ("decoration", "unclassified") or b.icls == "Electricity Wind Turbine":
            continue
        groups[category].append(b)
    if not groups:
        return

    bounds = layer_grid_bounds(document)
    cell = layer_grid_cell(document, bounds, CELL)
    windows = {}
    for key in sorted(groups):
        west, south, east, north = zip(*(building_bbox(b) for b in groups[key]))
        pad = cell * (radius + 3)
        view = min(west) - pad, min(south) - pad, max(east) + pad, max(north) + pad
        window = grid_window(bounds, view, cell)
        if window:
            windows[key] = window
    if not windows:
        return
    left, bottom, right, top = zip(*windows.values())
    x0, z0 = min(left), min(bottom)
    best = np.zeros((max(top) - z0 + 1, max(right) - x0 + 1), dtype=np.uint8)
    owners = np.zeros_like(best)
    for label, (key, (x, z, east, north)) in enumerate(windows.items(), 1):
        mask = Image.new("L", (east - x + 1, north - z + 1))
        draw = ImageDraw.Draw(mask)
        ox, oz = bounds[0] / cell + x, bounds[1] / cell + z
        for b in groups[key]:
            draw.polygon([(p.x / cell - ox, p.z / cell - oz) for p in b.footprint.points], fill=255)
        density = np.asarray(mask.filter(ImageFilter.BoxBlur(radius)))
        window = np.s_[z - z0:north - z0 + 1, x - x0:east - x0 + 1]
        np.copyto(owners[window], label, where=density > best[window])
        np.maximum(best[window], density, out=best[window])

    # 方形扩张只作用于整体边界。共用格边的中点，避免逐类别平滑导致交叠。
    owners[~_dilate_binary(best >= min_density, 1)] = 0
    for label, (key, (x, z, east, north)) in enumerate(windows.items(), 1):
        window = np.s_[z - z0:north - z0 + 1, x - x0:east - x0 + 1]
        buildings = groups[key]
        boxes = np.asarray([building_bbox(b) for b in buildings])
        index = STRtree(points((boxes[:, :2] + boxes[:, 2:]) / 2))
        field = owners[window] == label
        for rings in _mask_polygons(field, cell, bounds[0] + x * cell, bounds[1] + z * cell):
            polygon = Polygon(rings[0], rings[1:])
            if polygon.area < 1600:
                continue
            members = index.query(polygon, predicate="covers")
            if not len(members):
                continue
            if len(members) == 1 and buildings[members[0]].footprint.area < 900:
                continue
            # 片内最常见的原生条目决定图标，不混合相邻地块的颜色。
            counts = Counter(buildings[i].category_id for i in members)
            representative = min((buildings[i] for i in members), key=lambda b: (-counts[b.category_id], b.id))
            polygon = polygon.simplify(0)
            rings = [np.asarray(r.coords) for r in (polygon.exterior, *polygon.interiors)]
            yield key, rings, representative
