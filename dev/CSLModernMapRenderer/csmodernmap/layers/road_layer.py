"""以与预览一致的边界和顺序绘制 PNG 道路。

每个等级先绘制外沿再绘制填充，后续等级覆盖其整体；栅格绘制继续使用 PNG 的样式宽度、细节规则和输出变换。"""
from __future__ import annotations

from ..style import hex_to_rgb

from collections import defaultdict
import math

import aggdraw
from PIL import Image

from ..road_geometry import RoadRecord, build_junction_mesh, junction_primary, road_sort_key
from ..road_hierarchy import RoadLevel, road_style_config, visible_at_abstract_level
from .base import Layer, RenderContext


class RoadLayer(Layer):
    name = "road"

    def prepare(self, session, job) -> None:
        style = session._prepare_style
        self.ctx = self.scene = self.order = None
        try:
            self.opacity = float(style.get("roads.opacity", 1.0))
        except (TypeError, ValueError) as exc:
            raise ValueError("roads.opacity must be a finite number in [0, 1]") from exc
        if not 0.0 <= self.opacity <= 1.0:
            raise ValueError("roads.opacity must be a finite number in [0, 1]")
        if self.opacity == 0.0:
            return
        self.scene = session.road_scene()
        if not self.scene.roads:
            return
        self.order = session.road_order(accurate=bool(style.get("roads.accurate_intersections", True)))
        roads = style.get("roads", {})
        variants = {(r.level, r.mode) for r in self.scene.roads}
        self._styles = {key: road_style_config(roads, *key) for key in variants}
        self._max_half_width = max((cfg["line_width"] + cfg["border_width"]) * .5
                                   for cfg in self._styles.values())
        self._factors = {(level.value, mode): cfg["footprint_scale"]
                         for (level, mode), cfg in self._styles.items()}
        self._lvl = session._prepare_detail_policy.abstract_level
        self._has_highways = self._lvl > 2 and any(level is RoadLevel.HIGHWAY for level, _ in variants)

    def render(self, ctx: RenderContext, document) -> None:
        """按局部高度等级绘制道路表面与边界。"""
        if self.order is None:
            return
        from ..preview_road_order import flat_piece_key, pixel_road_geometry
        scene, order, opacity = self.scene, self.order, self.opacity
        ctx.shared['road_order_report'] = order.diagnostics

        self.ctx = ctx
        self._aa_k = ctx.zoom / max(ctx.final_zoom, 1e-9)
        bbox = (ctx.world_x0, ctx.world_z0, ctx.world_x1, ctx.world_z1)
        if "pixel_road_geometry" not in ctx.shared:
            ctx.shared["pixel_road_geometry"] = pixel_road_geometry(scene, order, self._factors)
        regions, bounds = ctx.shared["pixel_road_geometry"]
        # 线宽与描边属于像素；扩张候选范围后仍由最终显示几何裁切。
        bleed = self._max_half_width * self._aa_k / ctx.transform.scale
        query = (bbox[0]-bleed, bbox[1]-bleed, bbox[2]+bleed, bbox[3]+bleed)
        candidates = [r for r in scene.roads if bounds[r.id][0] <= query[2]
                      and bounds[r.id][2] >= query[0] and bounds[r.id][1] <= query[3]
                      and bounds[r.id][3] >= query[1]]
        if growth := ctx.shared.get("city_growth"):
            index, stage = growth
            candidates = [r for r in candidates if index.segments.get(r.id, 100) <= stage]
        bbox = query
        records = sorted((r for r in candidates if self._visible(r)),
                         key=lambda r: road_sort_key(r, False))
        by_rank = defaultdict(list)
        for record in records:
            for piece in order.pieces[record.id]:
                by_rank[self._rank(piece)].append(piece)
        connectors = self._junctions(order, records, bbox)
        # 先完成不透明道路之间的遮挡，再统一混合整层，避免交叠处累积透明度。
        target = ctx.image if opacity == 1.0 else Image.new("RGBA", ctx.image.size)
        draw = aggdraw.Draw(target)
        for rank, pieces in sorted(by_rank.items()):
            pieces = ([piece for piece in pieces if piece.flat_group is None]
                      + sorted((piece for piece in pieces if piece.flat_group is not None), key=flat_piece_key))
            # 人为多边形切分不能生成道路外沿，未切分道路仍使用权威占地边界。
            for piece in pieces:
                if self._has_footprint(piece.road):
                    for region in regions[piece.road.id, piece.index]:
                        cfg = self._cfg_record(region.road)
                        color = hex_to_rgb(cfg.get("border", "#C3C8D2"))
                        border = self._border_width(cfg)
                        if border == 0:
                            continue
                        for line in region.boundaries:
                            points = [ctx.transform(x, z) for x, z in line]
                            closed = line[0] == line[-1]
                            self._stroke(draw, points, color, border, closed, False)
                else:
                    cfg = self._cfg_record(piece.road)
                    color = hex_to_rgb(cfg.get("border", "#C3C8D2"))
                    self._draw_piece_line(draw, piece, cfg, color, casing=True)
            for mesh, border, _ in connectors.get(rank, ()):
                self._draw_fast_polygons(draw, mesh.outer, border)
            for piece in pieces:
                if self._has_footprint(piece.road):
                    for region in regions[piece.road.id, piece.index]:
                        cfg = self._cfg_record(region.road)
                        color = hex_to_rgb(cfg.get("fill", "#FFFFFF"))
                        if region.polygons:
                            self._draw_surfaces(draw, region.polygons, color)
                        else:
                            self._draw_fast_polygons(draw, region.rings, color)
                else:
                    cfg = self._cfg_record(piece.road)
                    color = hex_to_rgb(cfg.get("fill", "#FFFFFF"))
                    self._draw_piece_line(draw, piece, cfg, color, casing=False)
            for mesh, _, fill in connectors.get(rank, ()):
                self._draw_fast_polygons(draw, mesh.inner, fill)
        draw.flush()
        if opacity < 1.0:
            # AGG 在透明底上写入预乘 RGB；Pillow 合成需要直通 RGB。
            target = Image.frombytes("RGBa", target.size, target.tobytes()).convert("RGBA")
            target.putalpha(target.getchannel("A").point(lambda value: round(value * opacity)))
            if ctx.image.mode == "RGB":
                ctx.image.paste(target, (0, 0), target)
            else:
                ctx.image.alpha_composite(target)

    def _rank(self, piece):
        if self.scene.height_reliable or piece.flat_group is not None:
            return piece.rank
        # 旧版零高度存档沿用语义回退；真实高度总按共享局部约束排序。
        return {"tunnel": 0, "ground": 1, "elevated": 2}.get(piece.road.mode, 1)

    @staticmethod
    def _has_footprint(record):
        return record.footprint is not None and len(record.footprint.points) >= 3

    def _draw_piece_line(self, draw, piece, cfg, color, *, casing):
        points = [self.ctx.transform(p.x, p.z) for p in piece.points]
        if len(points) < 2:
            return
        width = self._fill_width(piece.road) + (self._border_width(cfg) if casing else 0)
        if width <= 0:
            return
        if casing and cfg.get("dash"):
            self._draw_fast_dashed(draw, points, color, width, cfg["dash"])
            return
        self._stroke(draw, points, color, width, piece.start <= 1e-6,
                     piece.end >= piece.road.length-1e-6)

    def _stroke(self, draw, points, color, width, round_start, round_end):
        # 分段平切，转角补圆，避免锐角处的斜接尖刺。人为切口保留平头。
        pen = aggdraw.Pen(color, width)
        for a, b in zip(points, points[1:]):
            draw.line((*a, *b), pen)
        start = 0 if round_start else 1
        stop = len(points) if round_end else len(points)-1
        self._draw_fast_circles(draw, points[start:stop], width*.5, color)

    def _junctions(self, order, records, bbox):
        """保持仅有中心线的道路路口在 PNG 中的宽度过渡。"""
        fallback_ids = {r.id for r in records if not self._has_footprint(r)}
        result = defaultdict(list)
        if not fallback_ids:
            return result
        scale = max(float(self.ctx.transform.scale), 1e-9)
        growth = self.ctx.shared.get("city_growth")
        for junction in self.scene.junctions_in(bbox):
            # 中心线路口只在其道路齐全后绘制，保留现状的连接形状。
            if growth and any(growth[0].segments.get(sid, 100) > growth[1] for sid in junction.segment_ids):
                continue
            groups = defaultdict(list)
            for sid in junction.segment_ids:
                if sid in fallback_ids:
                    road = self.scene.roads_by_id[sid]
                    pieces = order.pieces[sid]
                    endpoint = pieces[0] if road.start_node_id == junction.node_id else pieces[-1]
                    groups[self._rank(endpoint)].append(sid)
            for rank, ids in groups.items():
                if len(ids) < 2:
                    continue
                active = type(junction)(junction.node_id, tuple(ids), junction.x,
                                        junction.z, junction.mean_y, junction.bbox)
                primary = junction_primary(self.scene, active)
                cfg = self._cfg_record(primary)
                mesh = build_junction_mesh(
                    self.scene, active, lambda r: self._fill_width(r)/scale,
                    lambda r: self._border_width(self._cfg_record(r))/scale)
                result[rank].append((mesh, hex_to_rgb(cfg.get("border", "#C3C8D2")),
                                    hex_to_rgb(cfg.get("fill", "#FFFFFF"))))
        return result

    def _draw_surfaces(self, draw, polygons, color):
        brush = aggdraw.Brush(color)
        for polygon in polygons:
            path = aggdraw.Path()
            for index, ring in enumerate(polygon):
                pixels = [self.ctx.transform(x, z) for x, z in ring]
                area = sum(a[0]*b[1]-b[0]*a[1] for a, b in zip(pixels, pixels[1:]))
                if (area > 0) != (index == 0):
                    pixels.reverse()
                path.moveto(*pixels[0])
                for point in pixels[1:]:
                    path.lineto(*point)
                path.close()
            draw.path(path, None, brush)

    def _draw_fast_polygons(self, draw, polygons, color) -> None:
        brush = aggdraw.Brush(color)
        for polygon in polygons:
            if len(polygon) < 3:
                continue
            coords = tuple(
                value
                for x, z in polygon
                for value in self.ctx.transform(x, z)
            )
            draw.polygon(coords, None, brush)

    @staticmethod
    def _draw_fast_circles(draw, points, radius, color) -> None:
        if radius <= 0:
            return
        brush = aggdraw.Brush(color)
        for x, y in points:
            draw.ellipse(
                (x - radius, y - radius, x + radius, y + radius),
                None, brush,
            )

    def _draw_fast_dashed(self, draw, points, color, width, dash) -> None:
        scale = self._aa_k
        dash_len = float(dash[0]) * scale
        gap_len = float(dash[1]) * scale
        if dash_len <= 0 or gap_len <= 0:
            raise ValueError('Road dash and gap lengths must be positive')
        pen = aggdraw.Pen(color, width)
        # Carry dash phase through bends instead of restarting at each vertex.
        on, remaining = True, dash_len
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            dx, dy = bx - ax, by - ay
            length = math.hypot(dx, dy)
            if length <= 1e-7:
                continue
            cursor = 0.0
            while cursor < length:
                end = min(cursor + remaining, length)
                if on:
                    t0, t1 = cursor / length, end / length
                    draw.line((
                        ax + dx * t0, ay + dy * t0,
                        ax + dx * t1, ay + dy * t1,
                    ), pen)
                remaining -= end - cursor
                cursor = end
                if remaining <= 1e-7:
                    on = not on
                    remaining = dash_len if on else gap_len

    def _visible(self, record: RoadRecord) -> bool:
        return visible_at_abstract_level(
            record.level, self._lvl, has_highways=self._has_highways,
        )

    def _cfg_record(self, record: RoadRecord) -> dict:
        return self._styles[record.level, record.mode]

    def _fill_width(self, record: RoadRecord) -> float:
        return self._cfg_record(record)['line_width'] * self._aa_k

    def _border_width(self, cfg: dict) -> float:
        return cfg['border_width'] * self._aa_k
