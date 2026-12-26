"""区划边界图层：由区划网格重建边界，绘制边界线 + 半透明填充。

对应 SPEC F006（区划渲染）。数据来源为 Mod v6.5+ 导出的 <DistrictGrid>
（每个区划的采样格点，世界坐标，见 parser._parse_district_grid）。
网格数据按采样点重建；只有导出边界时直接绘制游戏提供的多边形。
两者均无时跳过区域面（区划名称仍由 LabelLayer 负责标注）。

独立功能：默认关闭（与"用地类型"图层互不叠加），由界面显式启用。

算法（对齐 built_area 平滑思路）：
1. 把各区划的采样格点栅格化到统一掩膜（每格画 cell 大小方块，值=区划序号）
2. 逐区划 GaussianBlur + contourpy 提取 50% 等值线（外环 + 孔洞环）
3. 像素坐标 Chaikin 平滑 + aggdraw 抗锯齿填充/描边
"""
from __future__ import annotations

from array import array

import aggdraw

from ..map_extent import layer_grid_bounds
from ..style import hex_to_rgb
from ..zone_geometry import district_contours
from .base import Layer, RenderContext

# 区划填充默认调色板（每区划按序取色，循环使用）
DEFAULT_FILL_COLORS = [
    "#E8F0E0", "#F0E8E0", "#E0E8F0", "#F0E8F0",
    "#F0F0E0", "#E0F0F0", "#F0E0E0", "#E8E0F0",
]

def is_base_district(district, cell: float, world_size=17280.0) -> bool:
    """判定是否为游戏自带的全图基础区划（如"贝尔蒙特 高地"）。

    CS1 每个存档都有一块划分区划前覆盖整图的基础区划，它没有真实边界，
    渲染会把整图铺成一块底色遮罩（用户反馈的"整图被图层遮罩覆盖"）。
    游戏保留区划的稳定 id 为 0；玩家划出区划后，它会变成剩余区域，
    此时面积可能低于 90%，所以 id 判定必须优先。面积规则兼容旧导出格式。
    cell<=0 时无法判定返回 False（无网格数据存档本就不参与区划渲染）。
    """
    if int(getattr(district, "id", -1)) == 0:
        return True
    if cell <= 0 or not district.grid_points:
        return False
    n_world = round(world_size / cell) ** 2
    return len(district.grid_points) >= 0.9 * n_world


def visible_administrative_districts(source) -> list:
    """返回玩家创建的行政区，不包含游戏默认区。"""
    districts = getattr(source, "administrative_districts", None)
    if districts is None:
        districts = getattr(source, "districts", ()) or ()
    cell = float(getattr(source, "district_cell", 0.0) or 0.0)
    x0, _, x1, _ = layer_grid_bounds(source)
    return [district for district in districts
            if not is_base_district(district, cell, x1 - x0)]


def region_renderable(item):
    return bool(item.grid_outline or item.grid_points or (item.boundary and len(item.boundary.points) >= 3))


def renderable_administrative_districts(source, show_ids=None) -> list:
    """预览与正式输出共用区域筛选顺序，调色板按此顺序循环。"""
    return [district for district in visible_administrative_districts(source)
            if (show_ids is None or district.id in show_ids)
            and region_renderable(district)]


def draw_districts(agg, ctx, document, items, cell, cfg, colors, alpha, pen):
    if not items or (alpha <= 0 and pen is None):
        return
    view = (ctx.world_x0, ctx.world_z0, ctx.world_x1, ctx.world_z1)
    contours = district_contours(items, cell, cfg, layer_grid_bounds(document), view, ctx.transform)
    borders = []
    for index, (item, polygons) in enumerate(contours):
        for rings in polygons:
            if len(rings) > 1 and alpha > 0:
                # One compound fill. Winding is opposite for holes even after rotation.
                path = aggdraw.Path()
                for i, ring in enumerate(rings):
                    signed = sum(a[0]*b[1]-b[0]*a[1] for a, b in zip(ring, ring[1:]+ring[:1]))
                    if (signed > 0) != (i == 0):
                        ring = ring[::-1]
                    path.moveto(*ring[0])
                    for point in ring[1:]:
                        path.lineto(*point)
                    path.close()
                fill = hex_to_rgb(colors[index % len(colors)])
                agg.path(path, None, aggdraw.Brush(fill, opacity=alpha))
            for ring in rings:
                coords = array("d", (v for xy in ring for v in xy))
                if alpha > 0 and len(rings) == 1:
                    fill = hex_to_rgb(colors[index % len(colors)])
                    agg.polygon(coords, None, aggdraw.Brush(fill, opacity=alpha))
                if pen is not None:
                    if item.grid_outline and cfg.get("vector_smoothing"):
                        coords.extend(coords[:2])
                    if alpha > 0:
                        borders.append(coords)
                    else:
                        agg.line(coords, pen)
    # 所有填色完成后再描边，复用同一批像素坐标。
    for coords in borders:
        agg.line(coords, pen)


class DistrictLayer(Layer):
    """区划边界渲染器（边界线 + 半透明填充）。

    show_ids: 可选白名单（区划 id 集合）。None=显示全部；
    传入集合时只渲染集合内的区划（GUI"区划显示"单独开关用）。
    """

    name = "district"

    def __init__(self, show_ids=None):
        super().__init__()
        self.show_ids = show_ids

    def render(self, ctx: RenderContext, document) -> None:
        """绘制行政区填充与边界，并处理当前视图范围。"""
        cfg = ctx.style.get("district", {})
        if not cfg or not cfg.get("enabled", True):
            return
        districts = renderable_administrative_districts(document, self.show_ids)
        if not districts:
            return

        border_w = float(cfg.get("border_width", 1)) * (ctx.zoom / ctx.final_zoom)
        pen = aggdraw.Pen(hex_to_rgb(cfg.get("border", "#B0B0B0")), border_w) if border_w > 0 else None
        agg = aggdraw.Draw(ctx.image)
        draw_districts(agg, ctx, document, districts, document.district_cell, cfg,
                       cfg.get("fill_colors") or DEFAULT_FILL_COLORS, int(cfg.get("fill_alpha", 64)), pen)
        agg.flush()
