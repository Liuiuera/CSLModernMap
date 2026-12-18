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

import aggdraw

from ..spatial import building_bbox, intersects
from .base import Layer, RenderContext
from ..services.poi.classifier import classify_building_poi
from ..building_categories import building_categories, category_palette
from ..poi_color import (
    get_poi_color_resolver, mix_white, poi_tint_mix_white,
)
from ..cmm import SemanticLevel
from ..services.poi.facility import (
    FacilityGroupCatalog,
    build_facility_groups,
    facility_container_building_ids,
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

# 缺省颜色（与 bright.cmvstyle 一致）
DEFAULT_COLORS = {
    "residential": "#EBEDF2",
    "commercial": "#E9EBF0",
    "industrial": "#E6E8EE",
    "office": "#EDEFF4",
    "publictransport": "#E8EAF0",
    "beautification": "#D2EBC8",
    "public": "#EEEBEE",
}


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

    def __init__(self, transit_colored: bool = False, *, fill_only: bool = False):
        self.transit_colored = transit_colored
        self.fill_only = fill_only

    def prepare(self, session, job) -> None:
        if session._prepare_detail_policy.building_min_area is not None:
            self._container_ids = session.service_cache.get_or_compute(
                "facility_container_ids", {}, lambda: facility_container_building_ids(session.document))

    def render(self, ctx: RenderContext, document) -> None:
        """按样式和 POI 语义绘制建筑占地。"""
        min_area = ctx.detail_policy.building_min_area
        if min_area is None or not document.buildings:
            return
        # 瓦片裁剪：只保留与当前渲染区域（含外扩）相交的建筑。
        wx0, wz0, wx1, wz1 = (ctx.world_x0, ctx.world_z0,
                              ctx.world_x1, ctx.world_z1)
        buildings = [b for b in document.buildings
                     if b.id not in self._container_ids and intersects(building_bbox(b), wx0, wz0, wx1, wz1)]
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
        default_color = hex_to_rgb(cfg.get("default", "#D8D2C6"))
        self.colors = {cat: default_color for cat in CATEGORIES}
        self._category_colors = {}
        if cfg.get('color_mode') == 'category':
            categories = ctx.shared.get('building_categories')
            if categories is None:
                categories = building_categories(document)
                ctx.shared['building_categories'] = categories
            palette = category_palette(cfg)
            self._category_colors = {
                b.id: hex_to_rgb(palette[categories[b.id]]) for b in buildings
                if categories[b.id] in palette
            }
        # 建筑着色直接使用映射图标的颜色，不受图标可见性影响。
        self._poi_tint_enabled = str(cfg.get("color_mode", "poi")).casefold() != "uniform"
        self._poi_mix_white = poi_tint_mix_white(cfg)
        self._poi_building_colors = {}
        if self._poi_tint_enabled:
            resolver = get_poi_color_resolver(ctx)
            game = document.metadata.origin.game.lower()
            for building in buildings:
                resolved = resolver.building_color(building, game)
                if resolved is not None:
                    self._poi_building_colors[building.id] = resolved[1]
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

        # 1. 子建筑分组（对应 BuildingGrouping.GroupBySubBuilding）。
        # 语义目录属于整个渲染上下文，分块不能把被裁剪的子对象误认成独立 POI。
        facility_catalog = ctx.shared.get("facility_group_catalog")
        if facility_catalog is None:
            facility_catalog = (ctx.session.facility_catalog() if ctx.session is not None
                                else build_facility_groups(document))
            ctx.shared["facility_group_catalog"] = facility_catalog
        groups = self._group_buildings(buildings, facility_catalog)

        # 2. 普通建筑按类别收集，子建筑组立即绘制
        normals = {cat: [] for cat in CATEGORIES}
        priority_floor = ctx.detail_policy.important_building_priority
        for group in groups:
            main = group[0]
            if min_area > 0 and self._footprint_area(main) < min_area:
                if priority_floor is None:
                    continue
                priority, _ = classify_building_poi(
                    _resolved_icls(main), _resolved_service(main), main.sub_service)
                if priority < priority_floor:
                    continue
            if len(group) > 1:
                self._draw_group(group)
            else:
                normals[_service_category(_resolved_service(main))].append(main)

        # 3. 普通建筑逐类绘制（公共交通建筑 transit_colored 时按线路色）
        for cat in CATEGORIES:
            fill = self.colors[cat]
            bw_n = self._border_width(multi=False)
            for b in normals[cat]:
                if self.transit_colored and b.id in self.line_colors:
                    self._draw_building_line(b, self.line_colors[b.id], bw_n)
                else:
                    tint = self._poi_fill(b)
                    self._draw_building(
                        b, tint if tint is not None else fill, bw_n)

        self._agg.flush()

    # ---- POI 淡色足迹 ----

    def _poi_fill(self, b):
        """优先返回指定类别色，否则返回 POI 图标的柔和化颜色。"""
        override = self._category_colors.get(b.id)
        if override is not None:
            return override
        rgb = self._poi_building_colors.get(b.id)
        return mix_white(rgb, self._poi_mix_white) if rgb is not None else None

    # ---- 分组 ----

    def _group_buildings(
        self, buildings: list,
        facility_catalog: FacilityGroupCatalog,
    ) -> list:
        """复用全图的结构分组，瓦片内只绘制可见成员，设施本身不合并。"""
        by_id = {b.id: b for b in buildings}
        groups = []
        used = set()
        for building in sorted(buildings, key=lambda item: item.id):
            if building.id in used:
                continue
            group = facility_catalog.group_for_building(building.id)
            if group is None or group.semantic_level is not SemanticLevel.COMPOSITE_BUILDING:
                continue
            members = [by_id[key] for key in group.member_building_ids if key in by_id and key not in used]
            if not members:
                continue
            main = next((item for item in members if item.id in group.root_building_ids), members[0])
            groups.append([main] + [item for item in members if item is not main])
            used.update(item.id for item in members)
        groups.extend([item] for item in buildings if item.id not in used)
        return groups

    # ---- 绘制 ----

    def _footprint_area(self, b) -> float:
        """建筑占地面积（世界单位²，完整轮廓的鞋带公式）。"""
        pts = b.footprint.points
        if len(pts) < 3:
            return 0.0
        s = 0.0
        for i in range(len(pts)):
            p1, p2 = pts[i], pts[(i + 1) % len(pts)]
            s += p1.x * p2.z - p2.x * p1.z
        return abs(s) / 2.0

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
        """子建筑组：合并绘制，边框加粗（对应 BuildingWithSubBuildingBorderPen ×2）。"""
        main = group[0]
        if self.transit_colored and main.id in self.line_colors:
            fill = tuple(int(c * 0.85 + 255 * 0.15)
                         for c in self.line_colors[main.id])
            pen_c = tuple(int(c * 0.72) for c in self.line_colors[main.id])
            bw = self._border_width(multi=True)
            pen = aggdraw.Pen(pen_c, bw) if bw > 0 else None
        else:
            tint = next((value for b in group
                         if (value := self._poi_fill(b)) is not None), None)
            fill = (tint if tint is not None
                    else self.colors[_service_category(_resolved_service(main))])
            bw = self._border_width(multi=True)
            pen = aggdraw.Pen(self.border_color, bw) if bw > 0 else None
        brush = aggdraw.Brush(fill) if fill else None
        for b in group:
            pts = self._poly_pts(b)
            if pts is None:
                continue
            self._agg.polygon(
                tuple(v for xy in pts for v in xy), pen, brush
            )
