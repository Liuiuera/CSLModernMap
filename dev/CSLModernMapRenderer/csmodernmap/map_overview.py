"""地图定位图和主题缩略图共用的小比例地图。"""
from collections import defaultdict
from types import SimpleNamespace

import contourpy
import numpy as np
from PIL import Image, ImageColor

from .export_region import dimensions_from_spans, oriented_spans
from .renderer import _build_transform
from .road_hierarchy import RoadLevel, classify_segment, road_level_rank, road_style_config
from .thumbnail_pdf import ThumbnailPage


def _sample(terrain, name, xs, zs):
    grid = getattr(terrain, name)
    if grid.values is None:
        return None
    rows, cols = grid.values.shape
    cell = grid.cell or terrain.cell
    col = np.clip(((xs - grid.origin.x) / cell).astype(int), 0, cols - 1)
    row = np.clip(((zs - grid.origin.z) / cell).astype(int), 0, rows - 1)
    return np.nan_to_num(grid.values[row, col])


def _terrain_image(elevations, ground, style, density):
    stops = sorted(style.get("terrain", {}).get("elevation_colors", ()), key=lambda stop: stop["threshold"])
    if stops:
        levels = [stop["threshold"] for stop in stops]
        colors = [ImageColor.getrgb(stop["color"])[:3] for stop in stops]
        pixels = np.stack([np.interp(elevations, levels, component) for component in zip(*colors)], axis=-1)
    else:
        pixels = np.broadcast_to(ImageColor.getrgb(ground)[:3], (*elevations.shape, 3))
    if min(elevations.shape) > 1:
        dx, dz = np.gradient(elevations, 1 / density)
        shade = np.clip(1 + (dx - dz) * .45, .78, 1.12)
        pixels = pixels * shade[..., None]
    return Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))


def _water_polygons(water):
    height, width = water.shape
    # 边缘扩一格，范围边界处的水面可覆盖到纸面边缘。
    contour = contourpy.contour_generator(x=np.arange(width + 2) - .5, y=np.arange(height + 2) - .5,
                                          z=np.pad(water, 1, mode="edge"), fill_type="OuterOffset")
    vertices, offsets = contour.filled(.5, 1.5)
    for polygon, rings in zip(vertices, offsets):
        yield [polygon[start:end] for start, end in zip(rings, rings[1:])]


def build_map_overview(document, bounds, style=None, size=512, *, rotation=0, visibility=None):
    """范围模式使用定位色。主题模式使用地图配色和基础图层开关。"""
    style = style or {}
    themed = visibility is not None
    visible = (visibility or {}).get
    width, height = dimensions_from_spans(oriented_spans(bounds, rotation), size)
    transform = _build_transform(width, height, bounds, rotation)
    ys, xs = np.ogrid[:height, :width]
    world_x, world_z = transform.inverse(xs + .5, ys + .5)
    ground = style.get("canvas", {}).get("background", "#e4ecd9")
    background = None
    elevations = _sample(document.terrain, "height", world_x, world_z) if visible("terrain", True) else None
    if elevations is not None:
        background = _terrain_image(elevations, ground, style, transform.scale)
    elif visible("satellite", False) and document._satellite_info is not None:
        from .satellite_image import render_satellite

        background = Image.new("RGB", (width, height), ground)
        render_satellite(SimpleNamespace(image=background, transform=transform, style=style), document)

    page = ThumbnailPage(width, height, background, color=ground)
    if visible("water", True):
        depth = _sample(document.terrain, "water_depth", world_x, world_z)
        if depth is not None and np.any(water := depth > .1):
            page.fill(_water_polygons(water), style.get("water", {}).get("color", "#92cddd"))

    def pixels(points, padding=0):
        screen = [transform(point.x, point.z) for point in points]
        xs, ys = zip(*screen)
        if (max(xs) < -padding or min(xs) > width + padding
                or max(ys) < -padding or min(ys) > height + padding):
            return ()
        return screen

    if visible("building", True):
        buildings = style.get("buildings", {}) if themed else {}
        footprints = ([ring] for building in document.buildings
                      if len(building.footprint.points) >= 3 and (ring := pixels(building.footprint.points)))
        page.fill(footprints, buildings.get("default", "#b5b7b1"),
                  border=buildings.get("border"), width=float(buildings.get("border_width", 0)) * .3)

    roads = style.get("roads", {})
    road_lines = defaultdict(list)
    rail_lines = defaultdict(list)
    for network in document.networks:
        points = network.geometry.points
        if len(points) < 2 or (network.mode == "TUNNEL" and not themed):
            continue
        stroke = max(1, round(network.width * transform.scale))
        if network.kind == "RAIL" and visible("railway", not themed):
            if line := pixels(points, stroke):
                rail_lines[stroke].append(line)
        if network.kind != "ROAD" or not visible("road", True):
            continue
        if themed:
            if not roads.get("opacity", 1):
                continue
            level = RoadLevel(network.level.value.lower()) if network.level else classify_segment(network, None)
            cfg = road_style_config(roads, level, network.mode.value.lower())
            stroke = max(.3, float(cfg.get("line_width", stroke / .3)) * .3)
            casing = float(cfg.get("border_width", 0)) * .3
            key = road_level_rank(level), cfg.get("fill", "#ffffff"), cfg.get("border", "#c3c8d2"), stroke, casing
        else:
            key = 0, "#ffffff", "#ffffff", stroke, 0
        if line := pixels(points, stroke):
            road_lines[key].append(line)

    for (_, color, border, stroke, casing), lines in sorted(road_lines.items()):
        if casing > 0:
            page.stroke(lines, border, stroke + casing)
        page.stroke(lines, color, stroke)
    for stroke, lines in rail_lines.items():
        page.stroke(lines, "#a0a29e", stroke)
    return page.encode()
