"""建筑图层：按功能区渲染建筑，带描边。

对应 SPEC F005（建筑渲染）。

核心规则（反编译 BuildingBuilder / BuildingGrouping 确认）：
1. 按建筑 footprint 的完整多边形闭合绘制
2. 按 service 归一化为 7 类：Residential/Commercial/Industrial/Office/
   PublicTransport/Beautification(Monument)/Public
3. 子建筑组（主建筑及其子建筑）合并绘制，边框加粗 ×2
4. 使用 aggdraw（AGG 矢量渲染）→ 抗锯齿，边缘清晰
5. POI 建筑着色（buildings.color_mode=poi）：POI 及同街区关联建筑
   使用映射图标实际主色的淡化版本；无法解析时使用 buildings.default
"""
from __future__ import annotations

from ..style import hex_to_rgb
from ..theme_contract import building_inner_lighten

import aggdraw

from ..spatial import building_bbox, intersects
from .base import Layer, RenderContext
from ..services.poi.classifier import classify_building_poi
from ..building_categories import building_categories, category_palette, inherit_outer_poi_colors
from ..poi_color import (
    get_poi_color_resolver, mix_color, poi_contrast, poi_tint_base,
)

# 渲染类别 → YAML 颜色 key（对应 bright.cmvstyle 的 Building 色板）
CATEGORIES = [
    "residential",
    "commercial",
    "industrial",
    "office",
    "publictransport",
    "beautification",
    "public",
]

def _service_category(service: str) -> str:
    """服务类别 → 渲染类别（对应 BuildingRenderingManager.InternalServiceCategoryName）。"""
    if service == "Residential":
        return "residential"
    if service == "Commercial":
        return "commercial"
    if service in ("Industrial", "PlayerIndustry"):
        return "industrial"
    if service == "Office":
        return "office"
    if service == "PublicTransport":
        return "publictransport"
    if service in ("Beautification", "Monument"):
        return "beautification"
    return "public"


def _resolved_service(b) -> str:
    """建筑服务名（与兼容视图同口径：源值优先，回退角色小写）。"""
    return b.service or str(getattr(b.role, "value", b.role)).lower()


def _resolved_icls(b) -> str:
    """建筑 item class（与兼容视图同口径：icls 优先，回退源值）。"""
    return b.icls or b.source_raw


class BuildingLayer(Layer):
    """建筑渲染器。

    transit_colored=True（公共交通图）：把公共交通建筑（PublicTransport*
    服务，地铁站/火车站/码头等站房）从普通建筑中抽离出来，填充淡线路色 +
    边框压深线路色；其余建筑照常。
    """

    name = "building"

    def __init__(self, transit_colored: bool = False, *, fill_only: bool = False,
                 landscape_only: bool = False):
        self.transit_colored = transit_colored
        self.fill_only = fill_only
        self.landscape_only = landscape_only

    def prepare(self, session, job) -> None:
        from ..natural_landscape import is_natural_landscape

        game = session.document.metadata.origin.game.lower()
        self._landscape_ids = {b.id for b in session.document.buildings if is_natural_landscape(b, game)}
        if session._prepare_detail_policy.building_min_area is not None:
            self._container_ids = session.facility_container_ids()
            # 全城目录已处理父子链、断链和环。瓦片仅截取当前可见的结构成员。
            self._composites = session.facility_catalog().composites
            self._interiors = session.building_interiors()

    def render(self, ctx: RenderContext, document) -> None:
        """按样式和 POI 语义绘制建筑占地。"""
        min_area = ctx.detail_policy.building_min_area
        if min_area is None or not document.buildings:
            return
        # 瓦片裁剪：只保留与当前渲染区域（含外扩）相交的建筑。
        wx0, wz0, wx1, wz1 = (ctx.world_x0, ctx.world_z0,
                              ctx.world_x1, ctx.world_z1)
        buildings = [b for b in document.buildings
                     if b.id not in self._container_ids
                     and (b.id in self._landscape_ids if self.landscape_only else b.id not in self._landscape_ids)
                     and intersects(building_bbox(b), wx0, wz0, wx1, wz1)]
        if growth := ctx.shared.get("city_growth"):
            index, stage = growth
            buildings = [b for b in buildings if index.buildings.get(b.id, 100) <= stage]
        if not buildings:
            return
        self.ctx = ctx
        # 放大倍数（相对 4096 全图基准），建筑描边随特写等比加粗
        self.render_scale = ctx.zoom
        # 抽象分级按最终输出尺寸（抗锯齿下采样后）
        self._lvl = ctx.detail_policy.abstract_level
        cfg = ctx.style.get("buildings", {})
        self.border_px = float(cfg['border_width']) * ctx.zoom / ctx.final_zoom
        self.border_color = hex_to_rgb(cfg.get("border", "#D7DAE1"))
        self.default_color = hex_to_rgb(cfg.get("default", "#D8D2C6"))
        self._inner_lighten = building_inner_lighten(cfg)
        self._category_colors = {}
        if cfg.get('color_mode') == 'category':
            categories = ctx.shared.get('building_categories')
            if categories is None:
                categories = building_categories(document)
                ctx.shared['building_categories'] = categories
            self._categories = categories
            self._category_colors = {key: hex_to_rgb(color) for key, color in category_palette(cfg).items()}
        # 建筑着色直接使用映射图标的颜色，不受图标可见性影响。
        self._poi_mix = 1 - poi_contrast(cfg)
        self._poi_base = hex_to_rgb(poi_tint_base(ctx.style.data))
        self._poi_building_colors = {}
        if str(cfg.get("color_mode", "poi")).casefold() != "uniform":
            # 先确定完整外框的颜色，避免切片时借色构件落在相邻瓦片。
            if "building_poi_colors" not in ctx.shared:
                resolver = get_poi_color_resolver(ctx)
                game = document.metadata.origin.game.lower()
                colors = {b.id: resolved[1] for b in document.buildings
                          if b.id not in self._container_ids and (resolved := resolver.building_color(b, game))}
                inherit_outer_poi_colors(self._interiors, colors)
                ctx.shared["building_poi_colors"] = colors
            self._poi_building_colors = ctx.shared["building_poi_colors"]
        # 公共交通图：公共交通建筑 → 线路色映射（按渲染上下文缓存）。
        self.line_colors = {}
        if self.transit_colored:
            from .. import transit
            cache_key = "transit_building_colors"
            cached = ctx.shared.get(cache_key)
            if cached is None:
                cached = transit.building_line_colors(document)
                ctx.shared[cache_key] = cached
            self.line_colors = cached
        self._agg = aggdraw.Draw(ctx.image)

        # 普通建筑按类别收集，子建筑组立即绘制
        normals = {cat: [] for cat in CATEGORIES}
        priority_floor = ctx.detail_policy.important_building_priority
        for group in self._group_buildings(buildings):
            main = group[0]
            if min_area > 0 and main.footprint.area < min_area:
                if priority_floor is None:
                    continue
                priority, _ = classify_building_poi(
                    _resolved_icls(main), _resolved_service(main), main.sub_service)
                if priority < priority_floor:
                    continue
            if len(group) > 1 or main.id in self._interiors:
                self._draw_group(group)
            else:
                normals[_service_category(_resolved_service(main))].append(main)

        # 普通建筑逐类绘制（公共交通建筑 transit_colored 时按线路色）
        for cat in CATEGORIES:
            bw_n = self._border_width(multi=False)
            for b in normals[cat]:
                if self.transit_colored and b.id in self.line_colors:
                    self._draw_building_line(b, self.line_colors[b.id], bw_n)
                else:
                    self._draw_building(b, self._poi_fill(b.id), bw_n)

        self._agg.flush()

    # ---- POI 淡色足迹 ----

    def _poi_fill(self, ident):
        """优先返回指定类别色，否则返回 POI 图标的柔和化颜色。"""
        if self._category_colors:
            override = self._category_colors.get(self._categories[ident])
            if override is not None:
                return override
        rgb = self._poi_building_colors.get(ident)
        return mix_color(rgb, self._poi_mix, self._poi_base) if rgb is not None else self.default_color

    # ---- 分组 ----

    def _group_buildings(self, buildings):
        by_id = {b.id: b for b in buildings}
        used = set()
        for ident in sorted(by_id):
            group = self._composites.get(ident)
            if group is None or group.id in used:
                continue
            used.add(group.id)
            members = [by_id[key] for key in group.member_building_ids if key in by_id]
            main = next((b for b in members if b.id in group.root_building_ids), members[0])
            yield [main, *(b for b in members if b is not main)]
        for building in buildings:
            if building.id not in self._composites:
                yield [building]

    # ---- 绘制 ----

    def _poly_pts(self, b):
        pts = [self.ctx.transform(p.x, p.z) for p in b.footprint.points]
        return pts if len(pts) >= 3 else None

    def _border_width(self, multi: bool) -> float:
        """描边宽度（像素，aggdraw 支持亚像素线宽）。"""
        if self.fill_only:
            return 0.0
        bw = self.border_px * (2 if multi else 1)
        return bw if bw > 0 else 0.0

    def _draw_building(self, b, fill, border_w: float) -> None:
        pts = self._poly_pts(b)
        if pts is None:
            return
        coords = tuple(v for xy in pts for v in xy)
        pen = aggdraw.Pen(self.border_color, border_w) if border_w > 0 else None
        brush = aggdraw.Brush(fill) if fill else None
        self._agg.polygon(coords, pen, brush)

    def _draw_building_line(self, b, line_rgb, border_w: float) -> None:
        """公共交通建筑按线路色绘制：填充淡线路色 + 边框压深线路色。"""
        pts = self._poly_pts(b)
        if pts is None:
            return
        coords = tuple(v for xy in pts for v in xy)
        fill = tuple(int(c * 0.85 + 255 * 0.15) for c in line_rgb)
        pen_c = tuple(int(c * 0.72) for c in line_rgb)
        pen = aggdraw.Pen(pen_c, border_w) if border_w > 0 else None
        brush = aggdraw.Brush(fill) if fill else None
        self._agg.polygon(coords, pen, brush)

    def _draw_group(self, group: list) -> None:
        """同组先填色再统一描边，避免后画的大轮廓抹去内部边线。"""
        main = group[0]
        ordered = [(self._interiors.get(b.id, (b.id, 0)), b) for b in group]
        ordered.sort(key=lambda entry: entry[0][1])
        line_fill = None
        if self.transit_colored and main.id in self.line_colors:
            line_fill = tuple(int(c * 0.85 + 255 * 0.15) for c in self.line_colors[main.id])
            pen_c = tuple(int(c * 0.72) for c in self.line_colors[main.id])
        else:
            pen_c = self.border_color
        bw = self._border_width(multi=True)
        fills = {}
        outlines = []
        for (outer, depth), b in ordered:
            pts = self._poly_pts(b)
            if pts is None:
                continue
            coords = tuple(v for xy in pts for v in xy)
            if (outer, depth) not in fills:
                fill = line_fill or self._poi_fill(outer)
                if depth:
                    fill = mix_color(fill, 1 - (1 - self._inner_lighten) ** depth)
                fills[outer, depth] = aggdraw.Brush(fill)
            self._agg.polygon(coords, None, fills[outer, depth])
            outlines.append(coords)
        if bw > 0:
            pen = aggdraw.Pen(pen_c, bw)
            for coords in outlines:
                self._agg.polygon(coords, pen, None)
