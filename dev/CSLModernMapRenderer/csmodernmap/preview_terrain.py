"""预览地形的网格采样和离线着色图像。"""
import base64
from copy import copy, deepcopy
from dataclasses import replace
from math import floor, ceil

import numpy as np
from PIL import Image, ImageDraw

from .layers.base import RenderContext
from .layers.terrain_layer import TerrainLayer
from .terrain import resolve_terrain_config
from .style import Style
from .performance import perf_span


def encode_rg16(values):
    """将量化后的距离写入纹理的红、绿通道，分别保存高、低字节。"""
    packed = np.clip(values, 0, 65535).astype(np.uint16)
    image = np.zeros((*packed.shape, 3), dtype=np.uint8)
    image[..., 0], image[..., 1] = packed >> 8, packed & 255
    return Image.fromarray(image)


def _raster_window(terrain, bounds):
    """裁剪采样网格，保留一圈邻点供插值和水域轮廓使用。"""
    x0, z0, x1, z1 = bounds
    col0 = max(0, min(terrain.cols - 2, floor((x0 - terrain.origin.x) / terrain.cell - .5) - 1))
    row0 = max(0, min(terrain.rows - 2, floor((z0 - terrain.origin.z) / terrain.cell - .5) - 1))
    col1 = min(terrain.cols, max(col0 + 2, ceil((x1 - terrain.origin.x) / terrain.cell - .5) + 2))
    row1 = min(terrain.rows, max(row0 + 2, ceil((z1 - terrain.origin.z) / terrain.cell - .5) + 2))
    return col0, row0, col1, row1


def preview_3d_grid(terrain, bounds):
    col0, row0, col1, row1 = _raster_window(terrain, bounds)
    # 保留常规城市的原始采样，仅对旧版超大外围网格按整数步长抽样。
    cols, rows = col1 - col0, row1 - row0
    stride = min(ceil(max(rows, cols) / 1201), min(rows, cols) - 1)
    heights = np.ascontiguousarray(terrain.height.values[row0:row1:stride, col0:col1:stride], dtype="<f4")
    if not np.isfinite(heights).all():
        raise ValueError("Non-finite terrain height in 3D preview")
    # 格心须与原始网格对齐，抽样改变了格心到格边的距离。
    offset = (stride - 1) / 2
    return {
        "cols": heights.shape[1], "rows": heights.shape[0],
        "origin": [terrain.origin.x + (col0 - offset) * terrain.cell,
                   terrain.origin.z + (row0 - offset) * terrain.cell],
        "cell": terrain.cell * stride,
        "heights": base64.b64encode(heights).decode("ascii"),
    }


def raster_session_for_bounds(session, bounds):
    from .cmm.model import Vec2
    from .cmm.session import DocumentSession
    from .export_region import document_bounds
    from .map_extent import document_city_bounds

    terrain = session.document.terrain
    if bounds is None or terrain.cell <= 0 or min(terrain.rows, terrain.cols) < 2:
        return session
    full = tuple(bounds) == document_bounds(session.document)
    if full and tuple(bounds) == document_city_bounds(session.document):
        return session

    def crop():
        if full:
            # 外围全图的水域和地形缓存随范围一起替换，不挂在主文档上。
            return DocumentSession(session.document)
        col0, row0, col1, row1 = _raster_window(terrain, bounds)
        origin = Vec2(terrain.origin.x + col0 * terrain.cell,
                      terrain.origin.z + row0 * terrain.cell)

        def grid(value):
            return replace(value, rows=row1-row0, cols=col1-col0, origin=origin,
                           _values=None if value.values is None else value.values[row0:row1, col0:col1])
        document = copy(session.document)
        document.terrain = replace(terrain, rows=row1-row0, cols=col1-col0,
                                   origin=origin, height=grid(terrain.height),
                                   water_depth=grid(terrain.water_depth))
        return DocumentSession(document)

    session.service_cache.keep_only("preview.raster_session", tuple(bounds))
    return session.service_cache.get_or_compute("preview.raster_session", tuple(bounds), crop)


class PreviewTerrainCompiler:
    @staticmethod
    def compile(session, style, state, root, bounds=None):
        from .preview_geojson import image_corners

        document = session.document
        terrain = session.document.terrain
        if terrain.height.values is None:
            return None
        data = deepcopy(getattr(style, "data", style))
        cfg = data["terrain"] = resolve_terrain_config(data.get("terrain", {}), state)
        cfg["ground"] = {"enabled": False}
        # 严格沿用正式渲染的坐标变换和采样中心边界。
        x0 = float(terrain.origin.x) + terrain.cell * .5
        z0 = float(terrain.origin.z) + terrain.cell * .5
        x1 = x0 + terrain.cell * (terrain.cols - 1)
        z1 = z0 + terrain.cell * (terrain.rows - 1)
        if bounds is not None:
            x0, z0 = max(x0, bounds[0]), max(z0, bounds[1])
            x1, z1 = min(x1, bounds[2]), min(z1, bounds[3])
        if x1 <= x0 or z1 <= z0:
            raise ValueError("Invalid terrain extent")
        density = 2047 / max(x1 - x0, z1 - z0)
        width = max(2, round((z1-z0)*density) + 1)
        height = max(2, round((x1-x0)*density) + 1)
        image = Image.new("RGB", (width, height), data.get("canvas", {}).get("background", "#F6F7F9"))
        transform = lambda x, z: ((z1-z)/(z1-z0)*(width-1), (x1-x)/(x1-x0)*(height-1))
        ctx = RenderContext(image, ImageDraw.Draw(image), transform, Style(data),
                            world_x0=x0, world_z0=z0, world_x1=x1, world_z1=z1,
                            session=session)
        with perf_span(None, "preview.terrain.render"):
            TerrainLayer().render(ctx, session.document)
        with perf_span(None, "preview.terrain.png"):
            image.save(root / "terrain.png")
        return image_corners((x0, z0, x1, z1))
