"""普通地图和公共交通图共用的地理线路、站点与沿线徽章。"""
from __future__ import annotations

import math
from functools import lru_cache, partial

import aggdraw
from PIL import Image, ImageDraw, ImageFont

from .. import transit, transit_badge_layout
from .._paths import resource_dir
from ..cmm import TransitKind
from ..data import MapData, Point
from ..fonts import load_pillow_font
from ..path_model import bounded_offset, from_point_list, normalize_angle
from ..performance import perf_span
from ..services.transit.color import display_color, view_line_colors
from ..style import hex_to_rgb
from ..transit_context import build_transit_context
from ..transit_label_styles import badge_layout_options
from ..transit_station_symbols import interchange_master
from .base import Layer, RenderContext


@lru_cache(maxsize=1)
def _station_master():
    with Image.open(resource_dir("resources") / "icons/rmp/chongqingrt-basic.png") as source:
        return source.convert("RGBA")


@lru_cache(maxsize=128)
def _station_icon(size: int, color: str) -> Image.Image:
    """先为母版的深色笔画上色，再缩放，保留透明边缘。"""
    import numpy as np

    pixels = np.array(_station_master())
    dark = (pixels[..., 3] > 0) & (pixels[..., :3] < 80).all(axis=2)
    pixels[dark, :3] = hex_to_rgb(color)
    return Image.fromarray(pixels).resize((size, size), Image.Resampling.LANCZOS)


def _luminance(rgb) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _clip_segment_to_box(p0, p1, box: tuple[float, float, float, float]):
    """返回线段进入/离开矩形的参数；无交集返回 None。"""
    x0, z0 = p0.x, p0.z
    dx, dz = p1.x - x0, p1.z - z0
    xmin, zmin, xmax, zmax = box
    t_enter, t_exit = 0.0, 1.0
    for p, q in (
        (-dx, x0 - xmin),
        (dx, xmax - x0),
        (-dz, z0 - zmin),
        (dz, zmax - z0),
    ):
        if abs(p) < 1e-12:
            if q < 0.0:
                return None
            continue
        t = q / p
        if p < 0.0:
            if t > t_exit:
                return None
            t_enter = max(t_enter, t)
        else:
            if t < t_enter:
                return None
            t_exit = min(t_exit, t)
    if t_enter > t_exit:
        return None
    return max(0.0, t_enter), min(1.0, t_exit)


def _lerp_point(p0: Point, p1: Point, t: float) -> Point:
    return Point(
        p0.x + (p1.x - p0.x) * t,
        p0.y + (p1.y - p0.y) * t,
        p0.z + (p1.z - p0.z) * t,
    )


def _clip_world_polyline(
    pts: list[Point],
    box: tuple[float, float, float, float] | None,
    source_box: tuple[float, float, float, float] | None = None,
) -> list[tuple[list[Point], float]]:
    """按世界坐标裁剪线路，返回连续子路径及其原始弧长起点。"""
    if len(pts) < 2:
        return []
    if box is None:
        return [(pts, 0.0)]
    if source_box is not None and (
        source_box[2] < box[0] or source_box[0] > box[2]
        or source_box[3] < box[1] or source_box[1] > box[3]
    ):
        return []
    if all(
        box[0] <= p.x <= box[2] and box[1] <= p.z <= box[3]
        for p in pts
    ):
        return [(pts, 0.0)]

    cumulative = [0.0]
    for p0, p1 in zip(pts, pts[1:]):
        cumulative.append(
            cumulative[-1] + math.hypot(p1.x - p0.x, p1.z - p0.z))

    result: list[tuple[list[Point], float]] = []
    current: list[Point] = []
    current_start = 0.0

    def append_point(point: Point) -> None:
        if not current:
            current.append(point)
            return
        last = current[-1]
        if abs(last.x - point.x) > 1e-9 or abs(last.z - point.z) > 1e-9:
            current.append(point)

    def finish_current() -> None:
        nonlocal current
        if len(current) >= 2:
            result.append((current, current_start))
        current = []

    for index, (p0, p1) in enumerate(zip(pts, pts[1:])):
        seg_len = cumulative[index + 1] - cumulative[index]
        if seg_len <= 1e-12:
            continue
        clipped = _clip_segment_to_box(p0, p1, box)
        if clipped is None:
            finish_current()
            continue
        t_enter, t_exit = clipped
        enter_point = _lerp_point(p0, p1, t_enter)
        exit_point = _lerp_point(p0, p1, t_exit)
        if not current:
            current_start = cumulative[index] + seg_len * t_enter
        elif (abs(current[-1].x - enter_point.x) > 1e-9
              or abs(current[-1].z - enter_point.z) > 1e-9):
            finish_current()
            current_start = cumulative[index] + seg_len * t_enter
        append_point(enter_point)
        append_point(exit_point)
        if t_exit < 1.0 - 1e-12:
            finish_current()
    finish_current()
    return result


def _catmull_rom(points, samples: int):
    """Catmull-Rom 样条：曲线经过全部控制点，段间圆滑过渡。

    points: [(x, z), ...] 世界/像素坐标控制点。
    samples: 每个控制点区间插值的采样数。
    返回平滑后的点列（含首尾控制点）。
    """
    if len(points) < 3:
        return list(points)
    out = [points[0]]
    n = len(points)
    for i in range(n - 1):
        p0 = points[i - 1] if i > 0 else points[i]
        p1 = points[i]
        p2 = points[i + 1]
        p3 = points[i + 2] if i + 2 < n else points[i + 1]
        for s in range(1, samples + 1):
            t = s / samples
            t2, t3 = t * t, t * t * t
            x = (
                0.5
                * (2 * p1[0] + (-p0[0] + p2[0]) * t
                   + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                   + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            )
            z = (
                0.5
                * (2 * p1[1] + (-p0[1] + p2[1]) * t
                   + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                   + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            )
            out.append((x, z))
    if out[-1] != points[-1]:
        out[-1] = points[-1]
    return out


def _stable_corridor_line_ids(line_ids, tr_by_id: dict) -> list[int]:
    """按交通 mode 注册优先级和线路 id 给走廊线路稳定排序。"""
    mode_priority = {mode: rank
                     for rank, mode in enumerate(transit.TYPE_REGISTRY)}

    def sort_key(tid):
        tr = tr_by_id.get(tid)
        mode = ((transit.normalize_type(tr.type) or tr.type)
                if tr is not None else "")
        return (
            mode_priority.get(mode, len(mode_priority)),
            int(getattr(tr, "id", 0) or 0) if tr is not None else 0,
            str(getattr(tr, "name", "") or "") if tr is not None else "",
        )

    return sorted(dict.fromkeys(line_ids), key=sort_key)


def _connected_segment_chains(mapdata: MapData,
                              segment_ids) -> list[tuple[list[int], int]]:
    """把同样式的实体线段追踪为最长无分支链。"""
    segments = {
        int(segment_id): mapdata.segment(int(segment_id))
        for segment_id in dict.fromkeys(segment_ids)
        if mapdata.segment(int(segment_id)) is not None
    }
    adjacency: dict[int, list[int]] = {}
    isolated = []
    for segment_id, segment in segments.items():
        if segment.start_node_id == segment.end_node_id:
            isolated.append(([segment_id], segment.start_node_id))
            continue
        adjacency.setdefault(segment.start_node_id, []).append(segment_id)
        adjacency.setdefault(segment.end_node_id, []).append(segment_id)
    for values in adjacency.values():
        values.sort()

    unused = set(segments) - {chain[0] for chain, _node in isolated}
    chains = list(isolated)

    def follow(start_node: int, first_segment: int):
        chain = []
        node = start_node
        segment_id = first_segment
        while segment_id in unused:
            unused.remove(segment_id)
            chain.append(segment_id)
            segment = segments[segment_id]
            next_node = (segment.end_node_id
                         if node == segment.start_node_id
                         else segment.start_node_id)
            candidates = [candidate
                          for candidate in adjacency.get(next_node, ())
                          if candidate in unused]
            if len(adjacency.get(next_node, ())) != 2 or not candidates:
                break
            node = next_node
            segment_id = candidates[0]
        return chain

    for node in sorted(adjacency):
        if len(adjacency[node]) == 2:
            continue
        for segment_id in adjacency[node]:
            if segment_id in unused:
                chain = follow(node, segment_id)
                if chain:
                    chains.append((chain, node))
    while unused:
        first_segment = min(unused)
        segment = segments[first_segment]
        chain = follow(segment.start_node_id, first_segment)
        if chain:
            chains.append((chain, segment.start_node_id))
    return chains


def _dashed_segments(pts: list, pattern: tuple, dash_offset: float = 0.0) -> list:
    """按虚实 pattern（on, off, ...）把像素点列切成若干实线段。

    aggdraw 的 Pen 不支持虚线，此处按弧长累加切段、逐段实线绘制，
    模拟虚线观感。pattern 单位 = 像素（分辨率自适应）。
    """
    pattern = tuple(float(value) for value in pattern if float(value) > 0)
    if len(pts) < 2 or not pattern:
        return []
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0],
                                        pts[i][1] - pts[i - 1][1]))
    total = cum[-1]
    if total <= 0:
        return []
    segs = []
    pos = 0.0
    pi = 0
    on = True
    pattern_total = sum(pattern)
    phase = float(dash_offset) % pattern_total
    while phase > 1e-12:
        span = pattern[pi % len(pattern)]
        if phase < span:
            span -= phase
            phase = 0.0
            break
        phase -= span
        pi += 1
        on = not on
    else:
        span = pattern[pi % len(pattern)]
    start_index = 0
    end_index = 0
    while pos < total - 1e-9:
        span = float(span)
        if span <= 0:
            pi += 1
            on = not on
            span = pattern[pi % len(pattern)]
            continue
        end = min(pos + span, total)
        if on:
            start_index = _advance_index(cum, pos, start_index)
            end_index = _advance_index(cum, end, end_index)
            segs.append(_subpolyline(
                pts, cum, pos, end,
                start_index=start_index, end_index=end_index,
            ))
        pos = end
        on = not on
        pi += 1
        span = pattern[pi % len(pattern)]
    return segs


def _advance_index(cum: list, t: float, index: int) -> int:
    """把累计长度索引单调推进到 ``t`` 所在的线段。"""
    index = max(0, min(index, len(cum) - 2))
    while index < len(cum) - 2 and cum[index + 1] < t:
        index += 1
    return index


def _subpolyline(
    pts: list,
    cum: list,
    t0: float,
    t1: float,
    *,
    start_index: int | None = None,
    end_index: int | None = None,
) -> list:
    """取点列中弧长 [t0, t1] 的子折线（两端插值）。"""
    if t1 - t0 < 1e-9:
        return []
    i = (_advance_index(cum, t0, 0)
         if start_index is None else start_index)
    j = (_advance_index(cum, t1, i)
         if end_index is None else end_index)
    out = [_point_at_index(pts, cum, t0, i)]
    for k in range(i + 1, j + 1):
        out.append(pts[k])
    out.append(_point_at_index(pts, cum, t1, j))
    # 去重相邻重复点
    dedup = [out[0]]
    for p in out[1:]:
        if abs(p[0] - dedup[-1][0]) > 0.5 or abs(p[1] - dedup[-1][1]) > 0.5:
            dedup.append(p)
    return dedup


def _point_at_index(pts: list, cum: list, t: float, index: int) -> tuple:
    """使用已定位索引按弧长插值，避免再次从线路起点扫描。"""
    i = max(0, min(index, len(cum) - 2))
    span = max(cum[i + 1] - cum[i], 1e-9)
    tt = (t - cum[i]) / span
    p0, p1 = pts[i], pts[i + 1]
    return (p0[0] + (p1[0] - p0[0]) * tt,
            p0[1] + (p1[1] - p0[1]) * tt)


class TransportLayer(Layer):
    name = "transport"
    # 在合并后的画布上绘制，避免徽章被瓦片边界裁切。
    late = True

    def __init__(self, transit_view: bool = False):
        super().__init__()
        self.transit_view = transit_view
        self._artwork = None
        self._performance = None

    def render(self, ctx: RenderContext, document) -> None:
        mapdata = ctx.session._legacy_view() if ctx.session is not None else document
        cfg = ctx.style.get("transports", {})
        if cfg.get("abstract") or cfg.get("pure"):
            raise ValueError("原生地铁 PNG 已退役，请使用 RMP 工程编辑器")
        enabled = transit.resolve_enabled(
            cfg.get("enabled", list(transit.TYPE_REGISTRY)))
        # 常规地图按内容密度过滤线路；公共交通专用视图的叠加层必须完整。
        if not self.transit_view and ctx.detail_policy.transit_types is not None:
            enabled = [
                key for key in enabled
                if key in ctx.detail_policy.transit_types
            ]
        if not enabled:
            return
        self.ctx = ctx
        self._artwork = ctx.shared.get("artwork_capture")
        self._performance = ctx.performance
        self._cfg = cfg
        self._pixel_aa = ctx.zoom / ctx.final_zoom
        # 交通线路标签统一读取主题 transports.label.font；旧主题没有该字段
        # 时默认使用黑体（SimHei）。
        self._font_family = (cfg.get("label", {}) or {}).get("font") or "SimHei"
        # 公共交通图模式的线路样式/标签覆盖（YAML transports.transit_view 可调）
        self._tv = cfg.get("transit_view", {}) if self.transit_view else {}
        self._font_cache = {}

        lines_visible = cfg.get("lines_visible", True)
        composite = (cfg.get("transit_view") or {}).get("composite_corridors", True)
        context_key = ("transport.context", id(mapdata), id(cfg), tuple(enabled), self.transit_view)
        if context_key not in ctx.shared:
            ctx.shared[context_key] = build_transit_context(
                mapdata, cfg, enabled, facilities=False, session=ctx.session)
        self._transit_model, self._render_lines, self._geometry_by_line_id = ctx.shared[context_key]
        if (ctx.session is not None and lines_visible and composite
                and any(line.kind == TransitKind.BUS for line in self._transit_model.lines)):
            from ..carrier import build_bus_corridors

            bus_key = ("transport.bus_corridors", context_key)
            if bus_key not in ctx.shared:
                layout = build_bus_corridors(ctx.session.document, self._transit_model)
                ctx.shared[bus_key] = layout.line_geometries()
                ctx.shared["bus_corridor_report"] = layout.recovery_report()
            self._geometry_by_line_id = {**self._geometry_by_line_id, **ctx.shared[bus_key]}

        self._view_colors = {}
        if "line_color_mode" in cfg:
            lines = ctx.session.document.transit_lines if ctx.session is not None else mapdata.transports
            self._view_colors = view_line_colors(lines, cfg["line_color_mode"])
        self._raw_line_by_id = {line.id: line for line in self._render_lines}
        self._line_by_id = {line.id: line for line in self._transit_model.lines}
        line_cfg = cfg.get("line") or {}
        self._halo_color = str(line_cfg.get("halo_color", "#FFFFFF"))
        self._halo_ratio = float(line_cfg.get("halo_ratio", 1.6))
        self._round_factor = float(line_cfg.get("round_factor", 3.0))

        lines = self._render_lines if lines_visible else ()
        if lines:
            agg = aggdraw.Draw(ctx.image)
            if self.transit_view and composite:
                self._draw_bundles(agg, self._bundle_plans(lines, mapdata))
            else:
                for index, line in enumerate(lines):
                    ctx.report(index / len(lines), line.name or line.type)
                    if self._artwork is not None:
                        self._artwork.prefix = f"line:{line.id}"
                    self._draw_line(agg, line)
            agg.flush()

        label = cfg.get("label", {})
        if lines and label.get("enabled", True) and ctx.zoom >= float(label.get("min_zoom", 0.5)):
            samples = max(int(cfg.get("smooth", 10) * ctx.zoom), 6)
            if self.transit_view:
                draw_labels = partial(self._draw_line_labels_view, mapdata, samples)
                if self._artwork is None:
                    draw_labels()
                else:
                    self._artwork.labels.append(draw_labels)
            else:
                placed = []
                for line in lines:
                    if line.name:
                        pts = self._label_pixels(line, samples)
                        self._draw_line_labels(line, pts, label, placed)

        station = cfg.get("station") or {}
        if self._render_lines and station.get("enabled") and ctx.zoom >= float(station.get("min_zoom", 0.5)):
            from .poi_icon_layer import POIIconLayer
            items = self._station_poi_items(station)
            POIIconLayer().render_station_items(ctx, items)

    def _project(self, points):
        pixels = []
        for point in points:
            px, py = self.ctx.transform(point.x, point.z)
            if pixels and abs(px - pixels[-1][0]) < 0.5 and abs(py - pixels[-1][1]) < 0.5:
                continue
            pixels.append((px, py))
        return pixels

    def _label_pixels(self, line, samples):
        # 徽章沿整条线路排布，不能按可见片段重新起算间距。
        geometry = self._geometry_by_line_id[line.id]
        pts = self._project(geometry.points)
        td = transit.type_def(line.type)
        if td.schematic_fallback and not td.track_flag:
            return _catmull_rom(pts, samples)
        return pts

    def _visible_paths(self, parts, width):
        """先在世界坐标裁剪，保留虚线相对于原路径的起点。"""
        ctx = self.ctx
        bounds = (ctx.world_x0, ctx.world_z0, ctx.world_x1, ctx.world_z1)
        scale = abs(float(getattr(ctx.transform, "scale", 0.0))) or 1.0
        for part in parts:
            if len(part) < 2:
                continue
            box = (min(p.x for p in part), min(p.z for p in part),
                   max(p.x for p in part), max(p.z for p in part))
            for segment, start in _clip_world_polyline(part, bounds, source_box=box):
                pts = self._project(segment)
                if len(pts) < 2:
                    continue
                path = from_point_list(pts, round_factor=max(width * self._round_factor, 8.0))
                sampled = path.to_sampled_points(max(10, int(width * 2.0)))
                if len(sampled) >= 2:
                    yield sampled, start * scale

    def _line_paths(self, line, width):
        with perf_span(self._performance, "transport.line_geometry_clip"):
            geometry = self._geometry_by_line_id[line.id]
            paths = list(self._visible_paths(geometry.parts or (geometry.points,), width))
            if self._performance is not None:
                self._performance.add_counter("transport.world_points", len(geometry.points))
                self._performance.add_counter("transport.visible_segments", len(paths))
            return paths

    def _lane(self, line):
        td = transit.type_def(line.type)
        return {"color": self._resolve_color(line, td), "width": self._resolve_width(td),
                "dash": self._resolve_dash(td)}

    def _draw_line(self, agg, line):
        lane = self._lane(line)
        color, width, dash = lane["color"], lane["width"], lane["dash"]
        for pts, offset in self._line_paths(line, width):
            if dash:
                self._draw_dashed(agg, pts, color, width, dash, dash_offset=offset)
            else:
                self._draw_stroked_line(agg, pts, color, width)
                if width < 1.0:
                    continue
                for point in (pts[0], pts[-1]):
                    self._agg_cap(agg, point, self._halo_color, width * self._halo_ratio)
                    self._agg_cap(agg, point, color, width)

    def _bundle_lanes(self, occupants):
        # 同一逻辑线路的去返程共用一条色带。不同线路即使同色也保留各自的槽位。
        lanes = []
        seen = set()
        for line_id in _stable_corridor_line_ids(occupants, self._raw_line_by_id):
            group = self._transit_model.group_of.get(line_id)
            if group is not None:
                if group.id in seen:
                    continue
                seen.add(group.id)
            lanes.append(self._lane(self._raw_line_by_id[line_id]))
        return lanes

    def _bundle_plans(self, line_list, mapdata):
        """以实体 segment ID 聚合走廊，生成单外框复合色带计划。"""
        segment_lines: dict[int, list[int]] = {}
        traced_lines = set()

        for index, tr in enumerate(line_list):
            self.ctx.report(index / len(line_list), tr.name or tr.type)
            td = transit.type_def(tr.type)
            if td is None or td.airborne:
                continue
            if not (td.chain_preferred or td.schematic_fallback):
                continue
            geometry = self._geometry_by_line_id[tr.id]
            if geometry.kind != "path_chain":
                continue
            if geometry.parts:
                continue  # 显式有向区间使用原生点列，不经旧网络节点重新定向。
            valid_ids = [segment_id for segment_id in geometry.path_segment_ids
                         if mapdata.segment(segment_id) is not None]
            if not valid_ids:
                continue
            first_node = next((node for stop in tr.stops
                               if (node := mapdata.node(stop.node_id)) is not None), None)
            if first_node is None or len(mapdata._chain_to_points(
                    valid_ids, first_node.pos)) < 2:
                continue
            traced_lines.add(tr.id)
            for segment_id in dict.fromkeys(valid_ids):
                segment_lines.setdefault(segment_id, []).append(tr.id)

        style_segments: dict[tuple, list[int]] = {}
        style_lanes: dict[tuple, list[dict]] = {}
        for segment_id, occupants in segment_lines.items():
            lanes = self._bundle_lanes(occupants)
            if not lanes:
                continue
            key = tuple((
                lane["color"].upper(),
                round(float(lane["width"]), 3),
                tuple(round(float(value), 3)
                      for value in lane["dash"]),
            ) for lane in lanes)
            style_segments.setdefault(key, []).append(segment_id)
            style_lanes[key] = lanes

        plans = []
        for key in sorted(style_segments, key=str):
            lanes = style_lanes[key]
            width = max((lane["width"] for lane in lanes), default=1.0)
            for segment_ids, start_node in _connected_segment_chains(
                    mapdata, style_segments[key]):

                node = mapdata.node(start_node)
                if node is None:
                    continue
                points = mapdata._chain_to_points(segment_ids, node.pos)
                for pixels, _ in self._visible_paths((points,), width):
                    plans.append({
                        "points": pixels,
                        "lanes": lanes,
                        "dash_offset": 0.0,
                        "artwork_key": "segments:" + ",".join(map(str, sorted(segment_ids))),
                    })
        # 缺失 Path 链的线路不猜测共廊：保留中心线几何，
        # 但仍纳入统一的“先外框、后色芯”绘制，避免白边相互切割。
        for tr in line_list:
            if tr.id in traced_lines:
                continue

            lane = self._lane(tr)
            for sampled, dash_offset in self._line_paths(tr, lane["width"]):
                plans.append({"points": sampled, "lanes": [lane],
                              "dash_offset": dash_offset, "artwork_key": f"line:{tr.id}"})
        if self._performance is not None:
            self._performance.add_counter(
                "transport.bundle_segments", len(segment_lines))
            self._performance.add_counter(
                "transport.bundle_paths", len(plans))
        return plans

    def _bundle_metrics(self, lanes) -> tuple[float, float, float]:
        base_width = max((float(lane["width"]) for lane in lanes),
                         default=1.0)
        count = max(len(lanes), 1)
        if count == 1:
            stripe_width = base_width
            core_width = base_width
        else:
            stripe_ratio = max(float(self._tv.get(
                "composite_stripe_ratio", 0.46)), 0.2)
            min_stripe = max(float(self._tv.get(
                "composite_min_stripe", 1.15)), 0.5)
            stripe_width = max(base_width * stripe_ratio, min_stripe)
            core_width = stripe_width * count
        casing_width = core_width + base_width * max(
            self._halo_ratio - 1.0, 0.35)
        return stripe_width, core_width, casing_width

    def _agg_line(self, agg, points, color: str, width: float) -> None:
        if len(points) < 2 or width <= 0:
            return
        agg.line([coordinate for point in points for coordinate in point],
                 aggdraw.Pen(color, width))
        if self._artwork is not None:
            self._artwork.line(points, width, color)

    def _agg_cap(self, agg, point, color: str, width: float) -> None:
        radius = max(float(width), 0.0) / 2.0
        if radius <= 0:
            return
        agg.ellipse((point[0] - radius, point[1] - radius,
                     point[0] + radius, point[1] + radius),
                    None, aggdraw.Brush(color))
        if self._artwork is not None:
            self._artwork.cap(point, width, color)

    def _draw_bundle_casing(self, agg, plan) -> None:
        points, lanes = plan["points"], plan["lanes"]
        _stripe_width, _core_width, casing_width = self._bundle_metrics(lanes)
        dash = lanes[0]["dash"] if len(lanes) == 1 else ()
        pieces = (_dashed_segments(points, dash, plan["dash_offset"])
                  if dash else [points])
        for piece in pieces:
            self._agg_line(agg, piece, self._halo_color, casing_width)
            self._agg_cap(agg, piece[0], self._halo_color, casing_width)
            self._agg_cap(agg, piece[-1], self._halo_color, casing_width)

    def _draw_bundle_core(self, agg, plan) -> None:
        points, lanes = plan["points"], plan["lanes"]

        stripe_width, _, _ = self._bundle_metrics(lanes)
        count = len(lanes)
        for index, lane in enumerate(lanes):
            distance = (index - (count - 1) / 2.0) * stripe_width
            stripe_points = bounded_offset(points, distance)
            dash = lane["dash"]
            pieces = (_dashed_segments(
                stripe_points, dash, plan["dash_offset"])
                if dash else [stripe_points])
            # 色带略微重叠，避免抗锯齿取样在带与带之间留白缝。
            draw_width = stripe_width + (0.32 if count > 1 else 0.0)
            for piece in pieces:
                self._agg_line(
                    agg, piece, lane["color"], draw_width)
                self._agg_cap(
                    agg, piece[0], lane["color"], draw_width)
                self._agg_cap(
                    agg, piece[-1], lane["color"], draw_width)

    def _draw_bundles(self, agg, plans) -> None:
        """全部走廊先画一次外框，再画复合色芯，杜绝白边覆盖。"""
        for plan in plans:
            if self._artwork is not None:
                self._artwork.prefix = "corridor:" + plan["artwork_key"] + ":casing"
            self._draw_bundle_casing(agg, plan)
        for plan in plans:
            if self._artwork is not None:
                self._artwork.prefix = "corridor:" + plan["artwork_key"] + ":core"
            self._draw_bundle_core(agg, plan)

    def _type_cfg(self, key: str) -> dict:
        return (self._cfg.get("types") or {}).get(key) or {}

    def _resolve_width(self, td) -> float:
        return float(self._type_cfg(td.key)['width']) * self._pixel_aa

    def _resolve_dash(self, td) -> tuple:
        tcfg = self._type_cfg(td.key)
        d = tcfg.get("dash")
        if d is None:
            d = td.style.get("dash")
        if not d:
            return ()
        return tuple(float(x) * (self._pixel_aa) for x in d if float(x) > 0)

    def _resolve_color(self, tr, td):
        return display_color(self._line_by_id[tr.id], self._transit_model,
                             self._type_cfg(td.key), td.style, self._view_colors)

    def _draw_dashed(
        self, agg, pts: list, color: str, width: float, dash: tuple,
        dash_offset: float = 0.0,
    ) -> None:
        """按虚实模式分段绘制（aggdraw 不支持虚线，手工切段）。"""
        segments = _dashed_segments(pts, dash, dash_offset=dash_offset)
        if self._performance is not None:
            self._performance.add_counter(
                "transport.dash_segments", len(segments))
        for sub in segments:
            if len(sub) >= 2:
                self._draw_stroked_line(agg, sub, color, width)

    def _draw_stroked_line(self, agg, pts, color, width):
        self._agg_line(agg, pts, self._halo_color, width * self._halo_ratio)
        self._agg_line(agg, pts, color, width)

    @staticmethod
    def _badge_occupancy(image, x: int, y: int,
                          width: int, height: int) -> float:
        """估算徽章候选矩形的已有内容占用率，数值越低越空。"""
        x0 = max(int(x), 0)
        y0 = max(int(y), 0)
        x1 = min(int(x + width), image.width)
        y1 = min(int(y + height), image.height)
        if x1 <= x0 or y1 <= y0:
            return 1.0
        crop = image.crop((x0, y0, x1, y1))
        if "A" in crop.getbands():
            signal = crop.getchannel("A")
        else:
            # RGB 画布的后备判定：以左上角像素作为背景样本。
            from PIL import ImageChops
            bg = Image.new(crop.mode, crop.size, crop.getpixel((0, 0)))
            signal = ImageChops.difference(crop, bg).convert("L")
        sample_w = max(1, min(64, crop.width // 8 or crop.width))
        sample_h = max(1, min(64, crop.height // 8 or crop.height))
        signal = signal.resize((sample_w, sample_h), Image.Resampling.BILINEAR)
        pixels = list(signal.get_flattened_data()
                      if hasattr(signal, "get_flattened_data") else signal.getdata())
        return sum(pixels) / max(255.0 * len(pixels), 1.0)

    def _station_poi_items(self, scfg):
        from .poi_icon_layer import POIItem
        radius = scfg["diameter"] * self._pixel_aa / 2
        w, h = self.ctx.image.size
        ncfg = scfg["names"]
        font_size = ncfg["size"] * self._pixel_aa
        items = []
        stations = self._transit_model.stations
        if self._artwork is not None:
            stations = sorted(stations, key=lambda item: item.id)
        for station in stations:
            if station.position is None:
                continue
            px, py = self.ctx.transform(station.position.x, station.position.z)
            if self._artwork is None and not (0 <= px <= w and 0 <= py <= h):
                continue
            if self._artwork is not None:
                self._artwork.diagnostics["symbols"].append({
                    "id": f"station:{station.id}", "baseRadius": radius,
                    "radius": radius, "constraint": "base"})
            transfer = self._transit_model.is_transfer(station)
            color = None
            if not transfer:
                for line_id in station.serving_line_ids:
                    line = self._raw_line_by_id.get(line_id)
                    if line is not None:
                        color = self._resolve_color(line, transit.type_def(line.type))
                        break
            name_style = {
                "name_size": font_size,
                "name_color": ncfg.get("transfer_color", ncfg.get("color", "#344054")) if transfer else ncfg.get("color", "#344054"),
                "name_offset": float(ncfg['gap']) * self._pixel_aa,
                "name_stroke": ncfg.get("stroke_fill", "#FFFFFF"),
                "name_stroke_width": float(ncfg.get("stroke_width", 1)) * self._pixel_aa,
            }
            items.append(POIItem(px, py, "", station.name.text, "station", 100, "station",
                poi_id=f"station:{station.id}", group_id=f"station:{station.id}", poi_group="transit",
                world_x=station.position.x, world_z=station.position.z,
                draw_name=bool(ncfg.get("enabled", self.transit_view)),

                symbol=partial(self._paint_station, px, py, radius, scfg,
                               station_id=station.id, transfer=transfer, color=color),
                symbol_box=(px-radius, py-radius, px+radius, py+radius),
                name_style=name_style,
                name_font=self._get_font(font_size, bold=bool(ncfg.get("transfer_bold" if transfer else "bold", False)),
                    minimum_size=1),
                serving_line_ids=tuple(station.serving_line_ids), member_stop_ids=tuple(station.member_stop_ids)))
        return items

    def _paint_station(self, px, py, radius, scfg, *, station_id, transfer, color):
        diameter = radius * 2
        bounds = (px-radius, py-radius, px+radius, py+radius)
        aa = 4
        side = max(1, math.ceil(diameter * aa))
        if transfer:
            patch = interchange_master().resize((side, side), Image.Resampling.LANCZOS)
        elif scfg.get('design') == 'rmg':
            patch = _station_icon(side, color or scfg.get('outline', '#3A3F4A'))
        else:
            patch = Image.new('RGBA', (side, side))
            outline = scfg.get('outline', '#3A3F4A')
            fill = scfg.get('fill', '#FFFFFF')
            # AGG 采用连续坐标，保留小数外径；描边通过内部填充实现。
            draw = aggdraw.Draw(patch)
            draw.ellipse((0, 0, side, side), None, aggdraw.Brush(outline))
            border = min(float(scfg['border_width']) * self._pixel_aa / diameter, .5) * side
            if border < side/2:
                draw.ellipse((border, border, side-border, side-border), None, aggdraw.Brush(fill))
            draw.flush()
            if color:
                draw = aggdraw.Draw(patch)
                inner = side * .175
                draw.ellipse((side/2-inner, side/2-inner, side/2+inner, side/2+inner),
                             None, aggdraw.Brush(color))
                draw.flush()
        if self._artwork is not None:
            self._artwork.image(f'station:{station_id}', patch, bounds)
        # 同一外径框放到像素网格，小数位置只在最后一次采样时量化。
        x0, y0 = math.floor(bounds[0]), math.floor(bounds[1])
        x1, y1 = math.ceil(bounds[2]), math.ceil(bounds[3])
        local = patch.transform((max(1, (x1-x0)*aa), max(1, (y1-y0)*aa)),
            Image.Transform.AFFINE, (side/diameter/aa, 0, (x0-bounds[0])*side/diameter,
                                     0, side/diameter/aa, (y0-bounds[1])*side/diameter),
            Image.Resampling.BICUBIC)
        local = local.resize((x1-x0, y1-y0), Image.Resampling.LANCZOS)
        if self.ctx.image.mode == 'RGBA':
            self.ctx.image.alpha_composite(local, (x0, y0))
        else:
            self.ctx.image.paste(local, (x0, y0), local)
    def _draw_line_labels(self, tr, smooth: list, cfg: dict, placed: list) -> None:
        if len(smooth) < 2:
            return
        layout_scale = 1 if self._artwork is not None else self._pixel_aa
        interval_px = float(cfg.get("repeat_interval", 600)) * layout_scale
        min_gap = float(cfg.get("min_gap", 350)) * layout_scale
        max_per_line = int(cfg.get("max_per_line", 4))
        line_color = self._resolve_color(tr, transit.type_def(tr.type))
        rgb = hex_to_rgb(line_color)

        # 累计弧长
        cum = [0.0]
        for i in range(1, len(smooth)):
            cum.append(
                cum[-1] + math.hypot(smooth[i][0] - smooth[i - 1][0], smooth[i][1] - smooth[i - 1][1])
            )
        total = cum[-1]
        if total <= 0:
            return

        targets = [cum[0]]
        while targets[-1] + interval_px <= total - 1:
            targets.append(targets[-1] + interval_px)
        # 线路中点也放一个
        mid = total / 2.0
        if all(abs(t - mid) > interval_px * 0.4 for t in targets):
            targets.append(mid)
        targets.sort()

        count = i = 0
        for t in targets:
            if count >= max_per_line:
                break
            while i < len(cum) - 2 and cum[i + 1] < t:
                i += 1
            p0, p1 = smooth[i], smooth[i + 1]
            tt = (t - cum[i]) / max(cum[i + 1] - cum[i], 1e-9)
            px = p0[0] + (p1[0] - p0[0]) * tt
            py = p0[1] + (p1[1] - p0[1]) * tt
            if not (0 <= px <= self.ctx.image.width and 0 <= py <= self.ctx.image.height):
                continue
            # 与已放置的同名徽章间距检查
            if any(math.hypot(px - qx, py - qy) < min_gap for qx, qy in placed):
                continue
            if count == 0:
                raster_scale = 4 if self._artwork is not None else 1
                badge = self._make_badge(tr.name, rgb, cfg, raster_scale=raster_scale)
                if badge is None:
                    return
                if self._artwork is not None:
                    font = self._get_font(max(float(cfg.get('size', 9)) * self._pixel_aa*8, 1), bold=True)
                    run = self._artwork.font_details(tr.name, font) | {
                        'text': tr.name, 'fontSize': font.size/8, 'rasterScale': 4}
            # 沿屏幕切线旋转同一张徽章，文字保持正立。
            i0, i1 = max(0, i - 1), min(len(smooth) - 1, i + 2)
            angle = normalize_angle(math.degrees(
                math.atan2(smooth[i1][1] - smooth[i0][1], smooth[i1][0] - smooth[i0][0])
            ))
            img = badge.rotate(-angle, expand=True, resample=Image.BICUBIC)
            if self._artwork is not None:
                x, y = px-img.width/8, py-img.height/8
                self._artwork.image(f'line-label:{tr.id}', img,
                    (x, y, x+img.width/4, y+img.height/4), text_run=run | {'angle': angle})
            else:
                x = int(round(px - img.width / 2))
                y = int(round(py - img.height / 2))
                self.ctx.image.paste(img, (x, y), img)
            placed.append((px, py))
            count += 1

    # ---- 公共交通图：重合线路拼接标签（参考逆向 MergedLineNumbering） ----

    def _draw_line_labels_view(self, mapdata, samples):
        """按共享预设放置沿线标签，并横向拼接相近的线路标签。"""
        layout_scale = self._pixel_aa
        raster_scale = 4 if self._artwork else 1
        lv = badge_layout_options(self._tv)
        lv['size'] = float(lv['size']) * layout_scale * raster_scale
        clearance_padding = float(lv.get("clearance_padding", 14.0)) * layout_scale
        visual_pad = max(round(clearance_padding), 2)
        min_gap = float(lv["min_gap"]) * layout_scale
        repeat_interval = float(lv["repeat_interval"]) * layout_scale
        merge_dist = float(lv["merge_dist"]) * layout_scale

        step = float(lv['candidate_interval']) * layout_scale
        candidate_limit = max(int(lv['candidate_limit']), int(lv['max_per_line']))
        # 收集所有启用线路的沿线候选点
        cands: list = []
        for tr in sorted(self._render_lines, key=lambda line: line.id) if self._artwork else self._render_lines:
            td = transit.type_def(tr.type)
            kind = transit.normalize_type(tr.type) or tr.type

            if not tr.name:
                continue
            pts = self._label_pixels(tr, samples)
            rgb = hex_to_rgb(self._resolve_color(tr, td))
            points = transit_badge_layout.candidate_points(
                pts, step, candidate_limit, *self.ctx.image.size)
            cands.extend((x, y, (tr.name, rgb), kind) for x, y in points)

        groups = transit_badge_layout.group_candidates(cands, merge_dist)

        # 站点与交通 POI 共用 transport stop 位置；POI 图层稍后绘制，
        # 因此在这里先把这些位置作为障碍物纳入净空评分。
        obstacle_points = []
        seen_obstacles = set()

        # CS2 的同一节点可服务多条线路，按线路和节点一次索引原生站点。
        station_keys = {key for station in self._transit_model.stations for key in station.member_stop_keys}
        stops = {}
        for stop in self._transit_model.stops:
            if stop.stop_key in station_keys:
                for line_id in stop.serving_line_ids:
                    stops.setdefault((line_id, stop.key.node_id), stop)
        for tr in self._render_lines:
            for stop in tr.stops:
                semantic = stops.get((tr.id, int(stop.node_id)))
                if semantic is not None and semantic.key.namespace:
                    position = semantic.position
                else:
                    node = mapdata.node(stop.node_id)
                    position = node.pos if node is not None else None
                if position is None:
                    continue
                px, py = self.ctx.transform(position.x, position.z)
                key = (int(round(px)), int(round(py)))
                if key not in seen_obstacles:
                    seen_obstacles.add(key)
                    obstacle_points.append((px, py))

        # 先生成所有实际尺寸的徽章，再综合评价：画布外溢、站点/POI
        # 冲突、当前交通图像素占用、最近净空。评分最低者优先放置。
        prepared = []
        badges = {}
        for gx, gy, uniq, kinds in groups:
            badge_key = (tuple(uniq), tuple(kinds))
            if badge_key not in badges:
                badges[badge_key] = self._make_view_badge(uniq, lv, kinds=kinds)
            badge = badges[badge_key]
            bw, bh = badge.width/raster_scale, badge.height/raster_scale
            x = int(round(gx - bw / 2))
            y = int(round(gy - bh / 2))
            bb = (x, y, x + bw, y + bh)
            outside, obstacle_cost, clearance = transit_badge_layout.obstacle_score(
                bb, obstacle_points, self.ctx.image.size, clearance_padding)
            visual_occupancy = self._badge_occupancy(
                self.ctx.image,
                x - visual_pad, y - visual_pad,
                math.ceil(bw) + visual_pad * 2,
                math.ceil(bh) + visual_pad * 2,
            )
            prepared.append((
                outside, obstacle_cost, visual_occupancy, -clearance,
                gx, gy, bb, badge, uniq, kinds,
            ))

        transit_badge_layout.rank_candidates(prepared)
        placed: list = []
        shared_occupancy = self.ctx.shared.get('poi_name_occupancy') if self._artwork else None
        blocked = shared_occupancy.overlaps if shared_occupancy is not None else lambda box: False
        label_counts = {}
        max_per_line = max(int(lv.get("max_per_line", 12)), 1)
        for (_outside, _obstacle_cost, _occupancy, _neg_clearance,
             gx, gy, bb, badge, uniq, kinds) in prepared:
            reason = transit_badge_layout.placement_reason(
                gx, gy, bb, uniq, min_gap, repeat_interval, max_per_line,
                placed, label_counts, blocked)
            if reason != 'placed':
                if self._artwork:
                    self._artwork.diagnostics['badges'].append({'box': bb, 'reason': reason})
                continue
            x, y = int(bb[0]), int(bb[1])
            painted = badge.resize((max(round(bb[2]-bb[0]), 1), max(round(bb[3]-bb[1]), 1)), Image.Resampling.LANCZOS) if self._artwork else badge
            self.ctx.image.paste(painted, (x, y), painted)
            if self._artwork is not None:
                key = ",".join(sorted(name for name, _rgb in uniq))
                text = "".join(name for name, _rgb in uniq)
                font = self._get_font(max(round(lv["size"] * 2), 1), bold=True, minimum_size=1)
                details = self._artwork.font_details(text, font)
                self._artwork.image("line-label:" + key, badge, bb,
                    text_run={**details, "text": text,
                              'fontSize': font.size/4,
                              "labels": [name for name, _rgb in uniq], "rasterScale": 4})
                shared_occupancy.add(bb, 'line-label:'+key)
                self._artwork.diagnostics['badges'].append({'box': bb, 'labels': uniq, 'reason': 'placed'})

    def _make_view_badge(self, items: list, lv: dict, *, kinds=None):
        """使用共享线路标签预设绘制，可保留整组线路的颜色与类型。"""
        from ..transit_label_styles import DEFAULT_PRESET, render_badges
        size = max(float(lv["size"]), 1.0)
        preset = lv.get("preset", DEFAULT_PRESET)
        if preset == "classic":
            preset = DEFAULT_PRESET
        return render_badges(items, kinds, preset, size,
                             self._get_font(max(round(size * 2), 1), bold=True, minimum_size=1),
                             self.ctx.style.data.get("canvas", {}).get("background", "#F6F7F9"))

    def _make_badge(self, text: str, line_rgb, cfg: dict, *, raster_scale=1):
        """绘制线路名徽章（白底圆角矩形 + 线路色文字/边框），2x 超采样抗锯齿。"""
        size = max(float(cfg.get("size", 9)) * self._pixel_aa, 1.0) * raster_scale
        pad = max(float(cfg.get("padding", 6)) * self._pixel_aa, 0.0) * raster_scale
        border_w = max(float(cfg.get("border_width", 1.2)) * self._pixel_aa, 0.0) * raster_scale
        filled = cfg.get("badge_style") == "color_fill"
        font = self._get_font(size * 2, bold=True)
        bbox = self.ctx.draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if tw <= 0 or th <= 0:
            return None
        padding = cfg.get('capture_padding', 3) * self._pixel_aa * raster_scale
        bw2 = max(int(math.ceil(tw + (pad + border_w + padding) * 2)), 2)
        bh2 = max(int(math.ceil(th + (pad + border_w + padding) * 2)), 2)
        radius = min(bw2, bh2) // 2
        img = Image.new("RGBA", (bw2, bh2), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if filled:
            text_rgb = (255, 255, 255)
            d.rounded_rectangle((0, 0, bw2 - 1, bh2 - 1), radius=radius, fill=line_rgb + (255,))
        else:
            color = cfg.get("text_color")
            text_rgb = hex_to_rgb(color) if color else (hex_to_rgb("#3A3F4A") if _luminance(line_rgb) > 170 else line_rgb)
            d.rounded_rectangle(
                (0, 0, bw2 - 1, bh2 - 1), radius=radius,
                fill=hex_to_rgb(cfg.get("bg", "#FFFFFF")) + (255,),
                outline=line_rgb + (255,), width=max(int(border_w * 2), 1),
            )
        d.text(((bw2 - tw) / 2 - bbox[0], (bh2 - th) / 2 - bbox[1]),
               text, font=font, fill=text_rgb + (255,))
        # 缩小到 1x
        w1 = max(int(round(bw2 / 2)), 1)
        h1 = max(int(round(bh2 / 2)), 1)
        return img.resize((w1, h1), Image.LANCZOS)

    def _get_font(self, size_px: float, bold: bool = False, *, minimum_size: int = 6) -> ImageFont.FreeTypeFont:
        size = max(round(size_px), minimum_size)
        key = self._font_family, size, bold
        if key not in self._font_cache:
            self._font_cache[key] = load_pillow_font(size, self._font_family, bold, minimum_size=minimum_size)
        return self._font_cache[key]
