"""功能区图层：渲染游戏"公园区/产业区"（DistrictPark）的边界与分类色块。

对应游戏的"公园区/产业区"工具（森林、城市公园、动物园、游乐场、自然保护区、
校园、产业区、机场、大学等）。与"区划"图层（行政区）相互独立：本图层只画
功能区，区划图层只画行政区，两者可分别勾选、互不叠加。

数据来源：一代 Mod v6.5+ 导出的 <ParkGrid>，或二代 .cmm 直接导出的
SubArea 边界。前者经掩膜平滑，后者按游戏提供的精确多边形直接绘制。

算法（对齐 district_layer 平滑思路）：
1. 把各功能区的采样格点栅格化到统一掩膜（每格画 cell 大小方块，值=序号+1）
2. 逐功能区 GaussianBlur + contourpy 提取 50% 等值线（外环 + 孔洞环）
3. 像素坐标 Chaikin 平滑 + aggdraw 抗锯齿填充/描边
"""
from __future__ import annotations

import aggdraw

from ..style import hex_to_rgb
from ..zone_geometry import functional_zone_geometries
from .base import Layer, RenderContext
from .district_layer import draw_districts

# 功能区基础填充色。各主题可通过 zone.fill 覆盖。
DEFAULT_FILL = "#C8C8C8"


class ZoneLayer(Layer):
    """功能区渲染器（公园区/产业区边界 + 基础填充）。

    show_ids: 可选白名单（功能区 id 集合）。None=显示全部；
    传入集合时只渲染集合内的功能区（GUI"区划显示"单独开关用）。
    """

    name = "zone"

    def __init__(self, show_ids=None):
        super().__init__()
        self.show_ids = show_ids

    def render(self, ctx: RenderContext, document) -> None:
        """绘制功能区范围并保留源区域的边界语义。"""
        cfg = ctx.style.get("zone", {})
        if not cfg or not cfg.get("enabled", True):
            return
        parks = document.park_zones
        if self.show_ids is not None:
            parks = [p for p in parks if p.id in self.show_ids]
        if not parks:
            return

        border_w = float(cfg.get("border_width", 1)) * (ctx.zoom / ctx.final_zoom)
        pen = aggdraw.Pen(hex_to_rgb(cfg.get("border", "#B08A5C")), border_w) if border_w > 0 else None
        fill_alpha = int(cfg.get("fill_alpha", 100))
        fill = cfg.get("fill", DEFAULT_FILL)
        brush = aggdraw.Brush(hex_to_rgb(fill), opacity=fill_alpha) if fill_alpha > 0 else None
        agg = aggdraw.Draw(ctx.image)
        for _park, polygons, _source_ids in functional_zone_geometries(parks):
            for rings in polygons:
                path = aggdraw.Path()
                for ring_index, ring in enumerate(rings):
                    pixels = [ctx.transform(x, z) for x, z in ring]
                    # 非零环绕规则要求孔洞方向与外边界相反。
                    signed = sum(a[0]*b[1] - b[0]*a[1] for a, b in zip(pixels, pixels[1:]))
                    if (signed > 0) != (ring_index == 0):
                        pixels.reverse()
                    path.moveto(*pixels[0])
                    for point in pixels[1:]:
                        path.lineto(*point)
                    path.close()
                agg.path(path, pen, brush)

        grid_parks = [park for park in parks if park.grid_points or park.grid_outline]
        draw_districts(agg, ctx, document, grid_parks, document.park_cell, cfg, [fill], fill_alpha, pen)
        agg.flush()
