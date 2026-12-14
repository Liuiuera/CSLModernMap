"""按类型逐层绘制物理轨道。PNG 和 Viewer 共用轨道链和有序笔画。"""
from __future__ import annotations

import math

import aggdraw

from ..cmm.model import NetworkKind
from ..spatial import intersects
from ..theme_contract import field_default
from .base import Layer, RenderContext

# 轨道类型 → CMM NetworkKind（绘制语义对应旧 SegmentType 轨道标志位）
_KIND_BY_NETWORK = {
    NetworkKind.RAIL: "train",
    NetworkKind.TRAM: "tram",
    NetworkKind.METRO: "metro",
    NetworkKind.MONORAIL: "monorail",
    NetworkKind.CABLECAR: "cablecar",
}
_KINDS = ("train", "tram", "metro", "monorail", "cablecar")
# 绘制顺序（自底向上，同 CSLMapView）
_DRAW_ORDER = ("metro", "tram", "cablecar", "monorail", "train")


def _color_parts(value, default: str, inherited_alpha=None) -> tuple[str, float]:
    if isinstance(value, dict):
        color = str(value.get("color", default))
        alpha = value.get("alpha", inherited_alpha)
    else:
        color = str(value or default)
        alpha = inherited_alpha
    opacity = 1.0 if alpha is None else max(0.0, min(1.0, float(alpha) / 255.0))
    return color, opacity


def railway_kind_config(raw, kind: str) -> dict:
    """按 PNG 图层的规则精确解析铁路类型。"""
    root = raw if isinstance(raw, dict) else {}
    cfg = root.get(kind) or {}
    if not isinstance(cfg, dict):
        cfg = {}
    if not cfg and kind == "train":
        cfg = {"line": root.get("line", "#C36E69"),
               "dash": root.get("dash", "#FFFFFF")}
    return cfg


def resolve_railway_style(raw) -> dict:
    """返回 PNG 和预览共享的铁路分类绘制参数。"""
    result = {}
    strokes = []
    for kind in _DRAW_ORDER:
        cfg = raw[kind]
        base_color, base_opacity = _color_parts(
            cfg.get("line"), "#C36E69", cfg.get("alpha"))
        dash_color, dash_opacity = _color_parts(
            cfg.get("dash"), "#FFFFFF", cfg.get("alpha"))
        paint = {
            "baseColor": base_color,
            "baseOpacity": base_opacity,
            "width": float(cfg["width"]),
            "stationWidth": float(
                cfg.get("station_width") or cfg.get("width")),
            "dashEnabled": bool(cfg.get("dash")),
            "dashColor": dash_color,
            "dashOpacity": dash_opacity,
            "dashWidth": float(cfg["dash_width"] if "dash_width" in cfg
                               else field_default(("railway", kind, "dash_width"))),
            "dashPattern": [float(value) for value in
                            (cfg.get("pattern") or [2, 4])],
        }
        result[kind] = paint

        def stroke(part, color, opacity, width, *, station=None, pattern=None, road_level=None):
            item = dict(id=f"railway-{part}-{kind}", kind=kind, part=part,
                        color=color, opacity=opacity, width=width, station=station, pattern=pattern)
            if road_level:
                item.update(id=f"{item['id']}-{road_level}", roadLevel=road_level)
            strokes.append(item)

        if kind == "tram" and cfg.get("road_casing"):
            color, opacity = _color_parts(cfg["road_casing"], "#FFFFFF", cfg.get("alpha"))
            stroke("casing", color, opacity, cfg["road_casing_width"])
        stroke("base", paint["baseColor"], paint["baseOpacity"], paint["width"], station=False)
        stroke("station", paint["baseColor"], paint["baseOpacity"], paint["stationWidth"], station=True)
        if kind == "tram":
            for level, value in cfg.get("road_line", {}).items():
                color, opacity = _color_parts(value, base_color, cfg.get("alpha"))
                stroke("road-line", color, opacity, paint["width"], road_level=level, station=False)
                stroke("road-station", color, opacity, paint["stationWidth"], road_level=level, station=True)
        if paint["dashEnabled"] and paint["dashWidth"] > 0:
            stroke("core", paint["dashColor"], paint["dashOpacity"], paint["dashWidth"],
                   station=None if cfg.get("station_core") else False,
                   pattern=None if cfg.get("continuous_core") else paint["dashPattern"])
        if cfg.get("decoration_span") and cfg["decoration_length"] and cfg["decoration_width"]:
            # 横饰沿轨方向的厚度与间距转换为笔宽倍数。
            across = 2 * cfg["decoration_length"]
            span = cfg["decoration_span"]
            thickness = min(cfg["decoration_width"], span)
            stroke("decoration", paint["baseColor"], paint["baseOpacity"], across, station=False,
                   pattern=[thickness / across, (span - thickness) / across])
    return {"types": result, "drawOrder": list(_DRAW_ORDER),
            "strokes": strokes if raw.get("enabled", True) else []}


def _tram_parent_road(document, network):
    if network.kind == NetworkKind.ROAD:
        return network
    key = str(network.id)
    sources = document.extensions
    cs1 = sources.get("cs1", {}).get("network_sources", {}).get(key, {})
    cs2 = sources.get("cs2", {}).get("derived_networks", {}).get(key, {})
    if cs1.get("derived_track") == "TRAM":
        road_id = cs1.get("segment_id")
    elif cs2.get("role") == "track_overlay":
        road_id = cs2.get("source_entity")
    else:
        return None
    road = document.network(road_id) if type(road_id) is int else None
    return road if road is not None and road.kind == NetworkKind.ROAD else None


def _chain_bbox(pts_world) -> tuple:
    """世界坐标点列的 AABB (x0, z0, x1, z1)。"""
    xs = [p.x for p in pts_world]
    zs = [p.z for p in pts_world]
    return (min(xs), min(zs), max(xs), max(zs))


def _wkey(pt) -> tuple:
    """端点世界坐标量化（0.1 米容差内视为同一端点）。"""
    return (round(pt.x * 10) / 10, round(pt.z * 10) / 10)


class RailwayLayer(Layer):
    """铁路/轨道渲染器。"""

    name = "railway"

    def render(self, ctx: RenderContext, document) -> None:
        if not document.networks:
            return
        rail_cfg = ctx.style.get("railway", {})
        if rail_cfg.get("enabled", True) is False:
            return
        aa = ctx.zoom / ctx.final_zoom
        self._agg = aggdraw.Draw(ctx.image)
        if growth := ctx.shared.get("city_growth"):
            index, stage = growth
            if "growth_railway_chains" not in ctx.shared:
                ctx.shared["growth_railway_chains"] = {
                    kind: [(pts, station, road_level) for first, pts, station, road_level in items if first <= stage]
                    for kind, items in self.dated_chains(document, index.segments).items()
                }
            chains = ctx.shared["growth_railway_chains"]
        elif ctx.session is not None:
            chains = ctx.session.service_cache.get_or_compute(
                "railway_chains", {}, lambda: self._build_chains(document))
        else:
            if "railway_chains" not in ctx.shared:
                ctx.shared["railway_chains"] = self._build_chains(document)
            chains = ctx.shared["railway_chains"]

        # 整链投影保留跨瓦片的虚线相位，路权衬边单独选择子段。
        visible = {}
        for kind, items in chains.items():
            for points, station, road_level in items:
                if intersects(_chain_bbox(points), ctx.world_x0, ctx.world_z0,
                              ctx.world_x1, ctx.world_z1):
                    coords = [ctx.transform(p.x, p.z) for p in points]
                    role = "road-tram" if road_level is not None else "track"
                    visible.setdefault((kind, role), []).append((coords, station))
                    if road_level:
                        visible.setdefault((kind, road_level), []).append((coords, station))

        for stroke in resolve_railway_style(rail_cfg)["strokes"]:
            width = stroke["width"] * aa
            if width <= 0:
                continue
            pen = aggdraw.Pen(stroke["color"], width, round(stroke["opacity"] * 255))
            group = stroke.get("roadLevel") or ("road-tram" if stroke["part"] == "casing" else "track")
            for pts, station in visible.get((stroke["kind"], group), ()):
                if stroke["station"] is not None and stroke["station"] != station:
                    continue
                if stroke["pattern"] is None:
                    self._agg.line(tuple(v for xy in pts for v in xy), pen)
                else:
                    self._draw_dashed_chain(pts, pen, [d * width for d in stroke["pattern"]],
                                            centered=stroke["part"] == "decoration")
        self._agg.flush()

    def _build_chains(self, document) -> dict:
        return {kind: [(pts, station, road_level) for _, pts, station, road_level in items]
                for kind, items in self.dated_chains(document).items()}

    def dated_chains(self, document, stages=None) -> dict:
        buckets: dict = {kind: {} for kind in _KINDS}
        for network in document.networks:
            types = (network.kind, *getattr(network, "track_kinds", ()))
            kinds = [_KIND_BY_NETWORK[t] for t in types if t in _KIND_BY_NETWORK]
            if not kinds:
                continue
            pts = list(network.geometry.points)
            if len(pts) < 2:
                start = document.node(network.start_id)
                end = document.node(network.end_id)
                pts = [n.pos for n in (start, end) if n is not None]
            if len(pts) < 2:
                continue
            first = stages.get(network.id, 100) if stages is not None else 100
            for kind in kinds:
                buckets[kind].setdefault(first, []).append((network, pts))

        result = {kind: [] for kind in _KINDS}
        for kind, by_stage in buckets.items():
            road_segments = {}
            for first, items in by_stage.items():
                rails = []
                for network, pts in items:
                    station = self._is_station(network, kind)
                    if station:
                        result[kind].append((first, pts, True, None))
                    else:
                        rails.append(pts)
                    if kind == "tram" and (road := _tram_parent_road(document, network)) is not None:
                        level = road.level.value.lower() if road.level else ""
                        road_stage = max(first, stages.get(road.id, 100)) if stages is not None else first
                        road_segments.setdefault((road_stage, level, station), []).append(pts)
                result[kind].extend((first, pts, False, None) for pts in self._merge_chains_world(rails))
            for (first, level, station), segments in road_segments.items():
                result[kind].extend((first, pts, station, level) for pts in self._merge_chains_world(segments))
        return result

    @staticmethod
    def _is_station(network, kind: str) -> bool:
        """站台段：缆车站段名含 Stop，其余含 Station（同 CSLMapView）。"""
        name = str(network.name or network.kind.value or "").lower()
        return network.platform or ("stop" in name if kind == "cablecar" else "station" in name)

    @staticmethod
    def _merge_chains_world(items) -> list:
        """端点贪心链合并（世界坐标点列）：端点（0.1m 容差）相连的轨道段
        合并为一条连续折线，使虚线相位能沿整条轨道连续推进。

        结果与渲染区域无关（可在全图一次合并后缓存），瓦片按区域只取
        相交链绘制，避免分块渲染重复 O(N²) 链合并且相位跨瓦片不重置。
        """
        if not items:
            return []
        segs = []
        for pts in items:
            segs.append((_wkey(pts[0]), _wkey(pts[-1]), pts))
        remaining = list(range(len(segs)))
        chains: list = []
        while remaining:
            idx = remaining.pop(0)
            _, _, pts = segs[idx]
            chain_pts = list(pts)
            changed = True
            while changed:
                changed = False
                c_end = _wkey(chain_pts[-1])
                c_start = _wkey(chain_pts[0])
                for j in range(len(remaining) - 1, -1, -1):
                    s2, e2, p2 = segs[remaining[j]]
                    if s2 == c_end:      # 正向接尾
                        chain_pts.extend(p2[1:])
                    elif e2 == c_end:    # 反向接尾
                        chain_pts.extend(p2[-2::-1])
                    elif e2 == c_start:  # 反向接头
                        chain_pts = p2[:-1] + chain_pts
                    elif s2 == c_start:  # 正向接头
                        chain_pts = p2[::-1][:-1] + chain_pts
                    else:
                        continue
                    del remaining[j]
                    changed = True
                    break
            chains.append(chain_pts)
        return chains

    def _draw_dashed_chain(self, pts, pen, pattern, *, centered=False):
        # 横饰从半个间距起步，短虚芯由链端开始。两者跨折点持续推进。
        index = len(pattern) - 1 if centered else 0
        on = not centered
        remain = pattern[index] / 2 if centered else pattern[index]
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            dx, dy = bx - ax, by - ay
            dist = math.hypot(dx, dy)
            if dist < 1e-6:
                continue
            ux, uy = dx / dist, dy / dist
            t = 0.0
            while t < dist - 1e-6:
                step = min(remain, dist - t)
                if on and step > 0:
                    self._agg.line((ax + ux * t, ay + uy * t,
                                    ax + ux * (t + step), ay + uy * (t + step)), pen)
                t += step
                remain -= step
                if remain <= 1e-6:
                    index = (index + 1) % len(pattern)
                    on = not on
                    remain = pattern[index]
