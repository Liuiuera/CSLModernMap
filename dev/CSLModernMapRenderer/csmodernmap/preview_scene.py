"""编译版本化的 MapLibre 预览场景并提供本地资源服务。

预览直接使用 DocumentSession，不重复解析存档；地形图像复用正式地形图层。资源按场景版本固定，路况首次请求时才生成。"""
from __future__ import annotations

from .zone_geometry import district_grid_mask, grid_rings
from .map_extent import layer_grid_bounds
from .path_model import chaikin

import hashlib
import base64
import json
import logging
import mimetypes
import os
import secrets
import shutil
import tempfile
import threading
import time
from contextlib import ExitStack
from functools import lru_cache
from math import cos, hypot, isfinite, log2, sin
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import numpy as np
from PIL import Image, ImageFilter

from .performance import perf_span, measured, current_recorder
from .road_geometry import clip_polyline_span
from .road_hierarchy import (
    RoadLevel,
    road_style_candidates,
    road_style_config,
)
from .preview_road_order import (VERSION as ROAD_ORDER_VERSION, build_road_order,
                                 flat_piece_key, pixel_road_geometry)
from . import pixel_sizes
from .traffic import DIRECTION_BACKWARD, DIRECTION_FORWARD
from .i18n import tr
from .building_categories import building_categories, category_palette
from .view_settings import DEFAULT_STATION_MERGE_ENABLED, DEFAULT_STATION_MERGE_RANGE
from .cmm.model import NetworkKind
from .city_growth import GROWTH_LAYERS, GrowthIndex, stage_visibility, validate_stage


LOGGER = logging.getLogger(__name__)

# 路况方向统计的属性前缀。
_TRAFFIC_BANDS = ((DIRECTION_FORWARD, "forward"), (DIRECTION_BACKWARD, "backward"))


SCHEMA_VERSION = 1
METERS_PER_DEGREE = 111_195.0
_LEVEL_RANK = {
    RoadLevel.QUAY: 0,
    RoadLevel.BEAUTIFICATION: 1,
    RoadLevel.SPECIAL: 2,
    RoadLevel.BRANCH: 3,
    RoadLevel.MAIN: 4,
    RoadLevel.HIGHWAY: 5,
}
_LEVEL_MIN_FILL_PX = {
    RoadLevel.HIGHWAY: 1.8,
    RoadLevel.MAIN: 1.4,
    RoadLevel.BRANCH: 0.8,
    RoadLevel.SPECIAL: 0.8,
    RoadLevel.QUAY: 2.0,
    RoadLevel.BEAUTIFICATION: 0.5,
}

_ROAD_CHAIN_VERSION = 3
_ROAD_WIDTH_EPSILON = 0.1
_ROAD_TRANSITION_SLICES = 8
_WATER_PREVIEW_VERSION = 3
_WATER_PREVIEW_UPSCALE = 4
# 保留 CS1 1081² 网格的四倍采样，CS2 4096² 网格使用原始分辨率。
_WATER_PREVIEW_MAX_GRID_EDGE = 1081 * _WATER_PREVIEW_UPSCALE
_WATER_PREVIEW_RDP = 3.0
_WATER_PREVIEW_CHAIKIN = 2
_WATER_PREVIEW_MIN_AREA = 45.0
_BUILT_PREVIEW_CHAIKIN_MAX = 2


def _preview_render_stack() -> tuple[str, ...]:
    """从共享图层目录读取实际绘制顺序。"""
    from .layers.registry import painter_order_keys

    return painter_order_keys()


def world_to_geo(x: float, z: float) -> list[float]:
    """与正式渲染器一致：屏幕向右是负 Z，向上是正 X。"""
    return [-float(z) / METERS_PER_DEGREE, float(x) / METERS_PER_DEGREE]


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


@measured("preview.fingerprint")
def _document_fingerprint(document) -> str:
    metadata = getattr(document, "metadata", None)
    origin = getattr(metadata, "origin", None)
    payload = {
        "schema": getattr(document, "schema_version", "cmm-v1"),
        "source": getattr(origin, "source_name", ""),
        "exported": getattr(metadata, "exported_at", ""),
        "nodes": len(getattr(document, "nodes", ())),
        "networks": len(getattr(document, "networks", ())),
        "lastNetwork": max(
            (int(getattr(item, "id", 0)) for item in document.networks),
            default=0,
        ),
        "streetNames": [[item.id, item.display_name, item.game_name] for item in document.networks],
        # 设施由这些精确事实推导，场景身份必须包含它们，避免父级链接或网格改变后复用旧预览。
        "buildings": [
            {
                "id": int(getattr(item, "id", 0)),
                "parent": str(getattr(item, "parent_building_id", "")
                               or getattr(item, "parent_id", "") or ""),
                "child": str(getattr(item, "sub_building_id", "") or ""),
                "displayName": getattr(item, "display_name").to_dict(),
                "category": [item.category_id, item.category_name, item.category_locale],
                "growth": [item.growth_kind, item.growth_use],
                "height": [item.height_m, item.base_elevation_m, item.height_source],
                "children": sorted(int(value) for value in
                                   (getattr(item, "child_ids", ()) or ())),
                "points": [
                    [float(getattr(point, "x", 0.0)),
                     float(getattr(point, "z", 0.0))]
                    for point in getattr(getattr(item, "footprint", None),
                                         "points", ())
                ],
            }
            for item in document.buildings
        ],
        "zones": [
            {
                "id": int(getattr(item, "id", 0)),
                "kind": str(getattr(item, "kind", "")),
                "raw": str(getattr(item, "source_raw", "")),
                "cell": float(getattr(item, "grid_cell", 0.0) or 0.0),
                "grid": [
                    [float(getattr(point, "x", 0.0)),
                     float(getattr(point, "z", 0.0))]
                    for point in getattr(item, "grid_points", ())
                ],
            }
            for item in document.districts if not item.is_background
        ],
    }
    return hashlib.sha256(_json_bytes(payload)).hexdigest()[:24]





def road_theme(style: Any) -> dict:
    data = getattr(style, 'data', style)
    pixel_sizes.validate(data)
    roads = data['roads']
    levels = {}
    for level in RoadLevel:
        for mode in ('ground', 'elevated', 'tunnel'):
            cfg = road_style_config(roads, level, mode)
            mode_enabled = roads.get({'tunnel': 'tunnel', 'elevated': 'bridge'}.get(mode, ''), {}).get('enabled', True)
            levels[f'{level.value}:{mode}'] = {
                'fill': cfg.get('fill', '#FFFFFF'), 'border': cfg.get('border', '#C3C8D2'),
                'lineWidth': cfg['line_width'], 'borderPx': cfg['border_width'],
                'dash': cfg.get('dash'), 'enabled': cfg.get('enabled', True) and mode_enabled}
    return {'background': data.get('canvas', {}).get('background', '#F6F7F9'),
            'sizeContract': pixel_sizes.CONTRACT, 'opacity': roads.get('opacity', 1), 'levels': levels}


def _preview_number(value: Any, default: float) -> float:
    return float(default if value is None else value)




def _preview_pixel_size(value: Any, default: float) -> float:
    return float(default if value is None else value)


@lru_cache(maxsize=1)
def _interchange_icon() -> str:
    from io import BytesIO
    from .transit_station_symbols import interchange_master
    output = BytesIO()
    interchange_master().save(output, format='PNG')
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def _transit_label_style(data: dict) -> dict:
    """公共交通视图线路标签的视觉 token。

    与导出侧共用主题 ``transit_view`` 段（规范全文见
    ``docs/tasks/公共交通视图-整改-20260910/01-线路标签视觉统一-20260914.md``），
    尺寸使用入口已经解析元素倍率后的像素长度。
    """
    transport = data.get("transports") or data.get("transport") or {}
    # ``transit_view`` 与 ``label`` 都是 transports 段的子键（导出侧 cfg 即该段）；
    # 兼容主题把 ``transit_view`` 放在顶层的写法。
    view = transport.get("transit_view") or data.get("transit_view") or {}
    label = transport.get("label") or {}

    size = _preview_pixel_size(view.get("label_size"), 15.0)
    from .transit_label_styles import PRESETS, badge_layout_options, palette, preview_icons

    layout = badge_layout_options(view)

    return {
        "preset": str(view.get("label_preset", "split-sign")),
        "presets": PRESETS,
        "palette": palette(data.get("canvas", {}).get("background", "#F6F7F9")),
        "icons": preview_icons(),
        "fontSizeBase": size,
        # 导出侧 Pillow 只有「加粗 / 不加粗」两档，固定 700 与之对应
        "fontWeight": 700,
        "font": str(label.get("font") or "Microsoft YaHei"),
        "layout": {k: layout[k] for k in ("repeat_interval", "max_per_line", "min_gap",
                                         "merge_dist", "candidate_interval", "candidate_limit",
                                         "clearance_padding")},
        "mergeDistance": layout["merge_dist"],
    }


def _label_halo(section: Any) -> bool:
    """该文字类别是否画描边。

    主题里描边由 ``stroke``（颜色）+ ``stroke_width`` 一起表达：颜色缺失、或宽度
    解析出来是 0，都算关闭（例如 modern 的 building / park / stop 就没有这两项）。

    注意：这条规则对 POI 名字**不适用** —— 它的描边读取 poi_icons.name_stroke_width，
    单独走 :func:`_poi_name_halo`。
    """
    if not isinstance(section, dict) or not section.get("stroke"):
        return False
    return _preview_number(section.get("stroke_width"), 1.0) > 0


def _poi_name_halo(poi: Any) -> bool:
    """POI 描边使用独立的像素宽度。"""
    if not isinstance(poi, dict):
        return True
    return bool(poi.get("name_stroke", "#FFFFFF")) and float(poi.get("name_stroke_width", 0)) > 0


def _label_stroke(section: Any, default_color: str = "#FFFFFF",
                  default_width: float = 1.0) -> dict:
    """该文字类别的描边参数：颜色与已解析的像素宽度。

    与导出侧 ``layers/label_layer.py`` 读同一组主题键（``stroke`` /
    ``stroke_width``）。没有颜色或宽度为 0 视为关闭，Viewer 直接不画。
    """
    if not isinstance(section, dict) or not section.get("stroke"):
        return {"color": default_color, "width": 0.0, "blur": 0.0}
    return {
        "color": str(section.get("stroke")),
        "width": float(_preview_pixel_size(
            section.get("stroke_width"), default_width)),
        "blur": max(0.0, _preview_pixel_size(section.get("stroke_blur"), 0.0)),
    }


def preview_theme(style: Any, options: dict[str, Any] | None = None) -> dict:
    """返回中央预览器使用的全部轻量绘制参数。"""
    data = getattr(style, "data", style) or {}
    from .style import Style
    data = Style(data).data
    options = options or {}
    from .terrain import resolve_terrain_config
    terrain = resolve_terrain_config(data.get("terrain", {}), options.get("terrain"))
    buildings = data.get("buildings", {})
    land_use = data.get("land_use", {})
    district = data.get("district", {})
    from .layers.district_layer import DEFAULT_FILL_COLORS
    district_colors = district.get("fill_colors") or DEFAULT_FILL_COLORS
    zone = data.get("zone", {})
    transport = data.get("transports", data.get("transport", data.get("transit", {})))
    labels = data.get("labels", data.get("label", {}))
    label_default = labels.get("road", labels) if isinstance(labels, dict) else {}
    label_sections = {
        key: (labels.get(key, {}) if isinstance(labels, dict) else {})
        for key in ("district", "road", "building", "park", "stop")
    }
    railway = data.get("railway", {})
    poi = data.get("poi_icons", data.get("poi", {}))
    poi_visibility = poi.get("visibility_snapshot", {}) if isinstance(poi, dict) else {}
    if not isinstance(poi_visibility, dict):
        poi_visibility = {}
    from .poi_profiles import normalize_poi_visibility_snapshot
    poi_visibility = normalize_poi_visibility_snapshot(poi_visibility)
    po = data.get("procedural_objects", {})
    elevation_colors = data.get("terrain", {}).get("elevation_colors") or []
    built_area = data.get("built_area", {})
    from .poi_color import poi_tint_mix_white
    poi_tint_mix = poi_tint_mix_white(buildings)
    from .layers.traffic_layer import resolve_traffic_style
    from .layers.railway_layer import resolve_railway_style
    traffic = resolve_traffic_style(data.get("traffic", {}))
    return {
        "road": road_theme(data),
        "terrain": {
            "color": (elevation_colors[0].get("color") if elevation_colors else
                      data.get("canvas", {}).get("background", "#F6F7F9")),
            "opacity": 1.0,
            "forest": data.get("forest", {}).get("color", "#B8DCA0"),
        },
        "water": {"fill": data.get("water", {}).get("color", "#80D4FE"),
                  "border": data.get("water", {}).get("border", "#60C0E8"),
                  "width": _preview_number(
                      data.get("water", {}).get("border_width"), 1.0)},
        "building": {
            "fill": buildings.get("default", "#D8D2C6"),
            "border": buildings.get("border", "#B9B2A5"),
            "width": _preview_number(buildings.get("border_width"), 1.0),
            "colorMode": str(buildings.get("color_mode", "poi")),
            "poiTintMixWhite": poi_tint_mix,
            "categoryColors": category_palette(buildings),
        },
        "poiVisibility": poi_visibility,
        "built_area": {
            "fill": built_area.get("color", "#F1F0EB"),
            "opacity": float(built_area.get("opacity", 1)),
            "bufferMeters": float(built_area.get("buffer_meters", 60.0)),
            "edgeMeters": (float(built_area.get("edge_meters", 0.0) or 0.0)
                           if terrain["mode"] != "simple" else 0.0),
        },
        "land_use": {"opacity": float(land_use.get("alpha", 110)) / 255.0,
                     "colors": land_use.get("colors", {})},
        "railway": resolve_railway_style(railway),
        "traffic": {"ramp": traffic["ramp"],
                    "noDataColor": traffic["no_data_color"],
                    "widthScale": traffic["width_scale"],
                    "minLanePx": traffic["min_lane_px"]},
        "transit": {"interchangeIcon": _interchange_icon(),
                    "width": _preview_number(transport.get("width"), 3.0),
                    "typeWidths": {str(kind).lower(): _preview_number(
                        cfg.get("width", transport.get("width")), 3.0)
                        for kind, cfg in transport.get("types", {}).items()
                        if isinstance(cfg, dict)},
                    **({'sizeContract': pixel_sizes.CONTRACT,
                        'stationSize': transport['station']['diameter'],
                        'stationBorder': transport['station']['border_width'],
                        'stationFill': transport['station'].get('fill', '#FFFFFF'),
                        'stationOutline': transport['station'].get('outline', '#3A3F4A')}),
                    "label": {
                        "enabled": bool(transport.get("label", {}).get(
                            "enabled", True)),
                        "size": _preview_number(transport.get("label", {}).get(
                            "size"), 12.0),
                        "repeatInterval": _preview_number(
                            transport.get("label", {}).get("repeat_interval"),
                            600.0),
                        "maxPerLine": int(transport.get("label", {}).get(
                            "max_per_line", 4) or 4),
                        "background": str(transport.get("label", {}).get(
                            "bg", "#FFFFFF") or "#FFFFFF"),
                        "border": str(transport.get("label", {}).get(
                            "border", "#D4D9E0") or "#D4D9E0"),
                    },
                    # 公共交通视图线路标签的视觉规范：与导出共用主题
                    # ``transit_view`` 段，预览按画布宽度折算成 CSS 像素。
                    "labelStyle": _transit_label_style(data)},
        "district": {"border": district.get("border", "#A6A6AD"),
                     "width": _preview_number(district.get("border_width"), 1.0),
                     "fill": district_colors[0],
                     "fillColors": district_colors,
                     "opacity": float(district.get("fill_alpha", 90)) / 255.0},
        "zone": {"border": zone.get("border", "#A89880"),
                 "width": _preview_number(zone.get("border_width"), 1.0),
                 "fill": zone.get("fill",
                     zone.get("colors", {}).get("default", "#C8C8C8")),
                 "opacity": float(zone.get("fill_alpha", 90)) / 255.0},
        "poi": {"size": _preview_number(poi.get("icon_size", poi.get("size")), 18.0),
                "overlapAvoidance": (poi.get("active_profile") or {}).get("overlap_avoidance", True),
                "transitOverlapAvoidance": (poi.get("transit_profile") or poi.get("active_profile") or {}).get("overlap_avoidance", True)},
        "baseText": data.get("labels", {}),
        "label": {"color": label_default.get("color", "#39424C"),
                  "size": _preview_number(label_default.get("size"), 12.0),
                  "metrics": {
                      "sizes": {**{key: section.get("size", 12.0)
                                   for key, section in label_sections.items()},
                                "poi": poi.get("name_size", 12)},
                      "strokeWidths": {key: section.get("stroke_width", 0)
                                       for key, section in label_sections.items()},
                      "strokeBlurs": {key: section.get("stroke_blur", 0)
                                      for key, section in label_sections.items()},
                      "poiStrokeWidth": float(poi.get("name_stroke_width", 0)),
                      "station": (transport.get("station", {}).get("names") or {}),
                  },
                  # 文字开关属于展示状态，不属于数据源。Viewer 用这组值
                  # 即时重排标签，切换时无需重新生成整份预览场景。
                  "visibility": {
                      "road": bool(options.get("road_names", True)),
                      "roadPlayer": bool(options.get(
                          "road_player_names", True)),
                      "gameNames": bool(data.get("roads", {}).get("use_game_names", False)),
                      "district": bool(options.get("district_names", True)),
                  },
                  "sizes": {**{
                      key: _preview_number(section.get("size"), 12.0)
                      for key, section in label_sections.items()
                  }, "poi": _preview_number(poi.get("name_size"), 12.0)},
                  # 字体按文字类别各自下发（主题 labels 段的 road / district /
                  # building / park / stop 各有一个 font）。缺项留空串，
                  # 由 Viewer 回退到通用字体，不会画出方框。
                  "fonts": {**{
                      key: str(section.get("font") or "").strip()
                      for key, section in label_sections.items()
                  }, "poi": str(poi.get("font") or "").strip()},
                  "colors": {**{
                      key: section.get("color", label_default.get(
                          "color", "#39424C"))
                      for key, section in label_sections.items()
                  }, **({"poi": poi["name_color"]} if "name_color" in poi else {})},
                  # 描边开关也按类别下发（Viewer 用它决定要不要画 text-shadow）。
                  # POI 走 _poi_name_halo：导出侧那圈白色描边是内置的，不看主题。
                  "halo": bool(label_default.get("stroke", True)),
                  "halos": {**{
                      key: _label_halo(section)
                      for key, section in label_sections.items()
                  }, "poi": _poi_name_halo(poi)},
                  # 描边宽度 / 颜色同样按类别下发。导出侧按主题 stroke_width 画
                  # 1.4~2.6px，而预览曾把宽度写死成 1px 白色 —— 两端粗细对不上，
                  # 这正是「预览描边偏细、看着像丢了」的一半原因。
                  "strokes": {**{
                      key: _label_stroke(section)
                      for key, section in label_sections.items()
                  }, "poi": {
                      "color": str(poi.get("name_stroke", "#FFFFFF") or "#FFFFFF"),
                      # 导出侧 poi_icon_layer：描边宽 = 名字字号 × 0.12
                      "width": float(poi.get('name_stroke_width', 0)),
                  }}},
        "procedural_objects": {
            "fill": po.get("color", po.get("colors", {}).get("unknown", "#D8D2C6")),
            "border": po.get("border", "#8E877C")},
        "watermark": {
            "text": data.get("watermark", {}).get(
                "text", data.get("watermark", {}).get("mod_name", "CSLModernMap")),
            "position": ("bl" if data.get("watermark", {}).get(
                "position", "right_bottom") in ("bl", "left_bottom") else "br"),
            "opacity": float(data.get("watermark", {}).get("opacity", .4)),
        },
    }


def _enum_text(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def _building_display_name(value: Any) -> str:
    """返回导出的玩家或游戏显示名称，绝不使用资源预制件标签。"""
    text = str(getattr(value, "text", "") or "").strip()
    source = str(getattr(value, "source", "") or "").casefold()
    return text if text and source in {"custom", "game"} else ""


def _preview_transit_selection(style: Any, options: dict[str, Any]):
    """为全部预览交通使用方解析同一线路选择。"""
    from .services.transit import TransitSelection

    data = getattr(style, "data", style) or {}
    transport_cfg = data.get("transports", {}) or {}
    raw_types = (options["transit_types"] if "transit_types" in options else
                 transport_cfg.get("enabled")
                 if isinstance(transport_cfg.get("enabled"), (list, tuple))
                 else None)
    raw_lines = next(
        (options[key] for key in
         ("transit_line_ids", "enabled_line_ids", "line_ids")
         if key in options),
        transport_cfg.get("enabled_line_ids", transport_cfg.get("line_ids")),
    )
    return TransitSelection.from_mapping(
        types=raw_types,
        line_ids=raw_lines,
    )


def _preview_station_merge(station_cfg, options):
    return {
        "merge_enabled": bool(options.get("station_merge_enabled", DEFAULT_STATION_MERGE_ENABLED)),
        "merge_range": float(options.get("station_merge_range", DEFAULT_STATION_MERGE_RANGE)),
        "merge_bus_tram": bool(station_cfg.get("merge_bus_tram", True)),
        "merge_train_metro": bool(station_cfg.get("merge_train_metro", False)),
    }


def _preview_transit_model(mapdata, style: Any, options: dict[str, Any], *, session=None):
    """构建线路、站点和 POI 共用的已筛选 CMM 模型。"""
    from .cmm import GroupingParams, StationMergeParams
    from .services.transit import build_transit_model

    data = getattr(style, "data", style) or {}
    transport_cfg = data.get("transports", {}) or {}
    station_cfg = transport_cfg.get("station", {}) or {}
    grouping_cfg = transport_cfg.get("grouping", {}) or {}
    selection = _preview_transit_selection(style, options)
    from .services.transit.color import hex_palette
    params = selection.to_job_params(
        station_merge=StationMergeParams(**_preview_station_merge(station_cfg, options)),
        grouping=GroupingParams(
            by_name=bool(grouping_cfg.get("by_name", True)),
            sequence_fallback=bool(grouping_cfg.get("sequence_fallback", True)),
            share_ratio=float(grouping_cfg.get("share_ratio", 0.0) or 0.0),
            merge_partial_overlap=bool(
                grouping_cfg.get("merge_partial_overlap", True)),
            share_corridors=bool(grouping_cfg.get("share_corridors", False)),
        ),
        auto_color="transit_color_mode" not in options and bool(transport_cfg.get("auto_color", True)),
        palette=tuple(hex_palette(transport_cfg.get("palette", ()))),
    )
    return (session.transit_model(params) if session is not None
            else build_transit_model(mapdata, params))


def _preview_water_upscale(document) -> int:
    water = document.terrain.water_depth.values
    if water is None:
        return _WATER_PREVIEW_UPSCALE
    return max(1, min(_WATER_PREVIEW_UPSCALE,
                      _WATER_PREVIEW_MAX_GRID_EDGE // max(water.shape)))


def _feature(feature_id: str, geometry: dict, **properties: Any) -> dict:
    if properties.get("geometryRole") in ("building", "area"):
        from shapely.geometry import shape
        anchor = shape(geometry).representative_point()
        properties["navigationAnchor"] = [anchor.x, anchor.y]
    return {"type": "Feature", "id": feature_id,
            "properties": {"featureId": feature_id, **properties},
            "geometry": geometry}


def _poi_stop_members(item) -> dict:
    if item.source.kind == "stop":
        members = [ref[5:] for ref in item.derived_from if ref.startswith("stop:")]
        if len(members) > 1:
            return {"memberStopIds": members}
    return {}


def _polygon_geometry(points) -> dict | None:
    ring = [world_to_geo(point.x, point.z) for point in points]
    if len(ring) < 3:
        return None
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    return {"type": "Polygon", "coordinates": [ring]}


def _grid_contour_geometries(items, cell: float, layer, cfg: dict, bounds) -> dict[int, list]:
    """复用行政区和功能区 PNG 图层的平滑轮廓规则，避免预览暴露每个原始网格方块。"""
    items = [item for item in items if item.grid_points]
    if not items:
        return {}
    if cell <= 0:
        cell = max((float(getattr(item, "grid_cell", 0.0) or 0.0)
                    for item in items), default=0.0)
    if cell <= 0:
        cell = float(layer._infer_cell(items))
    if cell <= 0:
        return {}

    result = district_grid_mask(items, cell, bounds, bounds)
    if result is None:
        return {}
    mask, ox, oz = result
    array = np.asarray(mask, dtype=np.int32)
    blur = float(cfg.get("smooth_blur", 1.0) or 0.0)
    upscale = max(1, int(cfg.get("contour_upscale", 2) or 1))
    iterations = max(0, int(cfg.get("smooth_iters", 3) or 0))
    output: dict[int, list] = {}
    for index, item in enumerate(items):
        polygons = []
        for ring in grid_rings(
                array, index + 1, cell, ox, oz, upscale, blur):
            points = chaikin(ring, iterations)
            geo_ring = [world_to_geo(x, z) for x, z in points]
            if len(geo_ring) < 3:
                continue
            if geo_ring[0] != geo_ring[-1]:
                geo_ring.append(geo_ring[0])
            polygons.append([geo_ring])
        if polygons:
            output[int(item.id)] = polygons
    return output


def _line_geometry(points) -> dict | None:
    coordinates = [world_to_geo(point.x, point.z) for point in points]
    if len(coordinates) < 2:
        return None
    return {"type": "LineString", "coordinates": coordinates}


def _traffic_features(segment, road=None) -> list[dict]:
    """共享一份中心线；方向统计和横向位置由查看器绘制。"""
    from shapely.geometry import LineString
    from .road_hierarchy import classify_traffic_segment

    points = segment.world_points()
    if len(points) < 2:
        return []
    road_width = float(segment.width if segment.width > 0 else sum(
        max(float(lane.width), 0.0) for lane in segment.lanes))
    level = road.level if road is not None else classify_traffic_segment(segment)
    properties = dict(
        segmentId=int(segment.segment_id), physicalWidth=float(road.width) if road is not None else road_width,
        styleKey=_road_style_key(road) if road is not None else f"{level.value}:ground",
        level=level.value,
        surface=road is not None and road.footprint is not None and len(road.footprint.points) >= 3,
        geometryRole="traffic", forwardCongestion=-1.0, backwardCongestion=-1.0,
        forwardWidth=0.0, backwardWidth=0.0, forwardOffset=0.0, backwardOffset=0.0)
    directional = {direction: [lane for lane in segment.lanes
        if lane.is_vehicle and lane.width > 0 and lane.direction == direction]
        for direction, _ in _TRAFFIC_BANDS}
    properties["splitDirections"] = all(directional.values())
    properties["forwardSide"] = 1 if (
        segment.direction_offset(DIRECTION_FORWARD, directional[DIRECTION_FORWARD]) >=
        segment.direction_offset(DIRECTION_BACKWARD, directional[DIRECTION_BACKWARD])) else -1
    buckets = segment.directional_lanes()
    congestion_by_direction = segment.directional_congestion(buckets)
    if not buckets:
        properties["splitDirections"] = False
        congestion = float(segment.seg_stats.weighted_avg_congestion)
        if isfinite(congestion) and 0.0 <= congestion <= 1.0:
            properties.update(forwardCongestion=congestion, forwardWidth=road_width)
    for direction, label in _TRAFFIC_BANDS:
        lanes = buckets.get(direction, ())
        total_width = sum(max(float(lane.width), 0.0) for lane in lanes)
        if total_width <= 0.0:
            continue
        properties[label + "Congestion"] = congestion_by_direction[direction]
        properties[label + "Width"] = total_width
        properties[label + "Offset"] = segment.direction_offset(direction, lanes)
    # 保留一份简化中心线，不为路况重新求交或按高度切段。
    line = LineString([(p.x, p.z) for p in points]).simplify(0.25, preserve_topology=False)
    geometry = {"type": "LineString", "coordinates": [
        world_to_geo(x, z) for x, z in line.coords]}
    return [_feature(f"traffic:{segment.segment_id}", geometry, **properties)]


def _traffic_collection(session) -> dict:
    features = []
    snapshot = session.traffic_snapshot()
    if snapshot is not None:
        roads = session.road_scene().roads_by_id
        for segment in snapshot.segments:
            features.extend(_traffic_features(segment, roads.get(segment.segment_id)))
    return {"type": "FeatureCollection", "features": features}


def _road_style_key(road) -> str:
    return f"{road.level.value}:{road.mode}"


def _preview_3d_bridges(scene) -> list[dict]:
    ground_nodes = {
        node for road in scene.roads
        if road.segment.kind is NetworkKind.ROAD and road.mode == "ground"
        for node in (road.start_node_id, road.end_node_id)
    }
    # 沿源路段 XZ 弧长保留交叉区间，斜交范围沿用 RoadScene 的投影跨度。
    exclusions: dict[int, list[tuple[float, float]]] = {}
    for crossing in scene.crossings:
        upper = scene.roads_by_id[crossing.upper_segment_id]
        lower = scene.roads_by_id[crossing.lower_segment_id]
        if upper.mode != "elevated" or lower.mode == "tunnel":
            continue
        d, r = crossing.upper_distance, crossing.span * .5
        exclusions.setdefault(upper.id, []).append((d - r, d + r))
    return [{
        "id": road.id, "start": road.start_node_id, "end": road.end_node_id,
        "groundStart": road.start_node_id in ground_nodes,
        "groundEnd": road.end_node_id in ground_nodes,
        "width": road.width, "styleKey": _road_style_key(road),
        "points": [[p.x, p.y, p.z] for p in road.points],
        **({"pierExclusions": exclusions[road.id]} if road.id in exclusions else {}),
    } for road in scene.roads
        if road.segment.kind is NetworkKind.ROAD and road.mode == "elevated" and road.width > 0]


def _road_sort_value(road, mean_y: float | None = None) -> float:
    """按实际高度确定道路绘制顺序；道路所属地面、高架或隧道模式不能单独决定交叉处上下关系。"""
    height = float(road.mean_y if mean_y is None else mean_y)
    mode_tie = {
        "tunnel": -1.0,
        "ground": 0.0,
        "elevated": 1.0,
    }.get(road.mode, 0.0)
    return height * 1000.0 + _LEVEL_RANK.get(road.level, 0) + mode_tie


def _points_from_node(road, node_id):
    if road.start_node_id == node_id:
        return tuple(road.points)
    if road.end_node_id == node_id:
        return tuple(reversed(road.points))
    return ()


def _compatible_chain_nodes(scene, road_ids: set[int]) -> dict[int, tuple[int, int]]:
    """查找可合并成一条 MapLibre 描边的二度节点。"""
    result = {}
    for junction in scene.junctions:
        if len(junction.segment_ids) != 2:
            continue
        first = scene.roads_by_id.get(junction.segment_ids[0])
        second = scene.roads_by_id.get(junction.segment_ids[1])
        if first is None or second is None:
            continue
        if first.id not in road_ids or second.id not in road_ids:
            continue
        if (_road_style_key(first) == _road_style_key(second)
                and abs(float(first.width) - float(second.width))
                <= _ROAD_WIDTH_EPSILON):
            result[junction.node_id] = (first.id, second.id)
    return result


def _road_chains(scene, roads=None):
    """跨普通二度节点拼接兼容的源路段。"""
    roads = tuple(scene.roads if roads is None else roads)
    road_ids = {road.id for road in roads}
    connections = _compatible_chain_nodes(scene, road_ids)
    visited: set[int] = set()
    chains = []

    def follow(first_id: int, start_node: int):
        records = []
        points = []
        road_id = first_id
        node_id = start_node
        while road_id not in visited:
            road = scene.roads_by_id.get(road_id)
            if road is None:
                break
            oriented = _points_from_node(road, node_id)
            if len(oriented) < 2:
                break
            visited.add(road_id)
            records.append(road)
            if not points:
                points.extend(oriented)
            elif (abs(float(points[-1].x) - float(oriented[0].x))
                  + abs(float(points[-1].z) - float(oriented[0].z)) <= 1e-6):
                points.extend(oriented[1:])
            else:
                points.extend(oriented)
            exit_node = (road.end_node_id if road.start_node_id == node_id
                         else road.start_node_id)
            pair = connections.get(exit_node)
            if pair is None:
                break
            next_id = pair[1] if pair[0] == road_id else pair[0]
            if next_id in visited:
                break
            road_id, node_id = next_id, exit_node
        if records and len(points) >= 2:
            chains.append((records, tuple(points)))

    # 开放链从不兼容连接的端点开始。
    for road in roads:
        if road.id in visited:
            continue
        start = next((node for node in (road.start_node_id, road.end_node_id)
                      if node not in connections), None)
        if start is not None:
            follow(road.id, start)

    # 余下记录是闭合的兼容环。
    for road in roads:
        if road.id not in visited:
            follow(road.id, road.start_node_id)
    return chains


def _road_chain_feature(records, points, chain_index: int):
    road = records[0]
    total_length = sum(max(float(item.length), 0.0) for item in records)
    if total_length > 0:
        physical_width = sum(
            float(item.width) * float(item.length) for item in records
        ) / total_length
        mean_y = sum(
            float(item.mean_y) * float(item.length) for item in records
        ) / total_length
    else:
        physical_width = float(road.width)
        mean_y = float(road.mean_y)
    road_name = next((
        str(getattr(item.segment, "display_name", "")
            or getattr(item.segment, "custom_name", "") or "").strip()
        for item in records
        if str(getattr(item.segment, "display_name", "")
               or getattr(item.segment, "custom_name", "") or "").strip()
    ), "")
    feature_id = f"road-chain:{chain_index}:{min(item.id for item in records)}"
    feature = _feature(
        feature_id, _line_geometry(points), roadId=int(road.id),
        segmentCount=len(records), level=road.level.value, mode=road.mode,
        styleKey=_road_style_key(road), physicalWidth=physical_width,
        lengthMeters=total_length, name=road_name,
        meanHeight=mean_y, sortKey=_road_sort_value(road, mean_y),
        geometryRole="road-edge", navigationAnchor=_road_navigation_anchor(points))
    if len(records) > 1:
        feature["properties"]["roadIds"] = [int(item.id) for item in records]
    if road.level is RoadLevel.QUAY:
        feature["properties"]["quayLine"] = True
    return feature


def _road_surface_feature(road, navigation_anchor=None):
    geometry = _polygon_geometry(road.footprint.points)
    if geometry is None:
        return None
    name = str(
        getattr(road.segment, "display_name", "")
        or getattr(road.segment, "custom_name", "")
        or ""
    ).strip()
    return _feature(
        f"road-surface:{road.id}", geometry, roadId=int(road.id),
        level=road.level.value, mode=road.mode,
        styleKey=_road_style_key(road), physicalWidth=float(road.width),
        lengthMeters=float(road.length), name=name,
        meanHeight=float(road.mean_y),
        sortKey=_road_sort_value(road), geometryRole="road-surface",
        navigationAnchor=navigation_anchor if navigation_anchor is not None else _road_navigation_anchor(road.points))


def _road_navigation_anchor(points):
    from shapely.geometry import LineString
    line = LineString([(point.x, point.z) for point in points])
    point = line.interpolate(.5, normalized=True)
    return world_to_geo(point.x, point.y)


@measured("preview.roads.order_features")
def _ordered_road_features(scene, order=None, *, footprint_factors, growth=None):
    order = build_road_order(scene) if order is None else order
    display = (pixel_road_geometry(scene, order, footprint_factors)[0])
    flat_pieces = sorted((piece for pieces in order.pieces.values() for piece in pieces
                          if piece.flat_group is not None), key=flat_piece_key)
    flat_order = {(piece.road.id, piece.index): index for index, piece in enumerate(flat_pieces)}
    features = []
    fallback_by_rank = {}
    fallback_ids = set()
    for road in scene.roads:
        pieces = order.pieces[road.id]
        surface = (road.footprint is not None
                   and len(road.footprint.points) >= 3)
        navigation_anchor = _road_navigation_anchor(road.points) if surface else None
        if not surface and len(pieces) == 1:
            fallback_ids.add(road.id)
            if pieces[0].flat_group is None:
                fallback_by_rank.setdefault(pieces[0].rank, []).append(road)
                continue
        for piece in pieces:
            paints = display[road.id, piece.index]
            for paint_index, region in enumerate(paints):
                if surface:
                    if not region.rings:
                        continue
                    feature = _road_surface_feature(road, navigation_anchor)
                    polygons = region.polygons or tuple((ring,) for ring in region.rings)
                    coordinates = [[[world_to_geo(x, z) for x, z in ring]
                                    for ring in polygon] for polygon in polygons]
                    feature['geometry'] = ({'type': 'MultiPolygon', 'coordinates': coordinates}
                        if len(coordinates) > 1 else {'type': 'Polygon', 'coordinates': coordinates[0]})
                    feature['properties'].update(styleKey=_road_style_key(region.road),
                        styleOwnerId=region.road.id)
                    if piece.paints:
                        feature['properties']['sourceStyleKey'] = _road_style_key(road)
                else:
                    feature = _road_chain_feature([road], piece.points, piece.index)
                    feature['properties']['geometryRole'] = 'road-piece'
                feature_id = f'road-fragment:{road.id}:{piece.index}'
                if piece.paints:
                    feature_id += f':paint:{paint_index}'
                feature['id'] = feature_id
                feature['properties'].update(featureId=feature_id, rank=piece.rank,
                                             fragmentIndex=piece.index)
                if piece.flat_group is not None:
                    feature['properties'].update(flatGroup=piece.flat_group,
                        sortKey=flat_order[road.id, piece.index])
                features.append(feature)
                if surface and region.boundaries:
                    features.append(_feature(
                        feature_id + ':boundary', {
                            'type': 'MultiLineString',
                            'coordinates': [[world_to_geo(x, z) for x, z in line]
                                            for line in region.boundaries],
                        }, **{**feature['properties'],
                              'featureId': feature_id + ':boundary',
                              'geometryRole': 'road-boundary'}))
    for rank, records in sorted(fallback_by_rank.items()):
        for index, (chain, points) in enumerate(_road_chains(scene, records)):
            feature = _road_chain_feature(chain, points, index)
            # 索引只在单个绘制等级内有效，稳定标识必须包含等级。
            feature_id = f"{feature['id']}:rank:{rank}"
            feature['id'] = feature_id
            feature['properties'].update(featureId=feature_id, rank=rank)
            if growth and len({growth.segments.get(r.id, 100) for r in chain}) > 1:
                parts = []
                for record in chain:
                    part = _road_chain_feature([record], record.points, 0)
                    part["properties"]["rank"] = rank
                    part["growthStart"] = growth.segments.get(record.id, 100)
                    parts.append(part)
                feature["growthParts"] = parts
            features.append(feature)
    if growth:
        for feature in features:
            if "growthParts" not in feature:
                feature["growthStart"] = growth.segments.get(feature["properties"]["roadId"], 100)
    return features, order.diagnostics





def _street_label_features(chains):
    for chain in chains:
        coordinates = []
        for point in chain.points:
            coord = world_to_geo(point.x, point.z)
            if not coordinates or coord != coordinates[-1]:
                coordinates.append(coord)
        if len(coordinates) >= 2:
            yield _feature(f"label:road:{chain.id}", {"type": "LineString", "coordinates": coordinates},
                           text=chain.text, labelType="road", priority=35 + _LEVEL_RANK[RoadLevel(chain.level)],
                           labelScope="road", roadLevel=chain.level, roadId=chain.id,
                           nameSource=chain.source.lower(), geometryRole="label")


def _growth_street_features(session):
    index = GrowthIndex.for_session(session)
    for feature in _street_label_features(index.street_chains(session)):
        feature["growthStart"] = index.segments.get(feature["properties"]["roadId"], 100)
        yield feature


def _rail_features(document, stages=None):
    from .layers.railway_layer import RailwayLayer
    layer = RailwayLayer()
    prefix = "track" if stages is None else "growth-track"
    for kind, chains in layer.dated_chains(document, stages).items():
        for i, (first, points, station, road_level) in enumerate(chains):
            geometry = _line_geometry(points)
            if geometry:
                feature = _feature(f"{prefix}:{kind}:{i}", geometry, railType=kind,
                                   station=station,
                                   lengthMeters=sum(hypot(a.x - b.x, a.z - b.z) for a, b in zip(points, points[1:])),
                                   geometryRole="road-tram" if road_level is not None else "track",
                                   **({"roadLevel": road_level} if road_level else {}))
                if stages is not None:
                    feature["growthStart"] = first
                yield feature


def _visible_growth_features(features, stage):
    return [part for feature in features for part in feature.get("growthParts", (feature,))
            if part.get("growthStart", 100) <= stage]


def _region_geometry(region, rings):
    coordinates = []
    for index in [region["outer"], *region["holes"]]:
        ring = [world_to_geo(x, z) for x, z in rings[index]]
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        signed = sum(a[0]*b[1] - b[0]*a[1] for a, b in zip(ring, ring[1:]))
        if (signed > 0) != (index == region["outer"]):
            ring.reverse()
        coordinates.append(ring)
    return {"type": "Polygon", "coordinates": coordinates}


def _ring_geometries(rings):
    """复用建成区环判断；凹多边形质心可能落在相邻区域或区域外，用边界顶点判断父环。"""
    import numpy as np
    from .built_area import _poly_area, _point_in_poly
    rings = sorted((np.asarray(r) for r in rings if len(r) >= 3),
                   key=_poly_area, reverse=True)
    parents, depths, regions = [], [], {}
    for i, ring in enumerate(rings):
        x, z = ring[0]
        parent = next((j for j in range(i-1, -1, -1)
                       if _point_in_poly(x, z, rings[j])), -1)
        parents.append(parent)
        depth = depths[parent] + 1 if parent >= 0 else 0
        depths.append(depth)
        if depth % 2 == 0:
            regions[i] = {"outer": i, "holes": []}
        else:
            regions[parent]["holes"].append(i)
    return [_region_geometry(reg, rings) for reg in regions.values()]


def _preview_area_square_meters(geometry):
    from .built_area import _poly_area

    coordinates = geometry['coordinates']
    polygons = (coordinates,) if geometry['type'] == 'Polygon' else coordinates
    area = sum(_poly_area(outer) - sum(map(_poly_area, holes)) for outer, *holes in polygons)
    return round(area * METERS_PER_DEGREE ** 2)


@measured("preview.pois.atlas")
def _compile_poi_atlas(root, cfg, keys, *, diagnostics=None):
    from PIL import Image, ImageOps
    from .layers.poi_icon_layer import POIIconLayer
    from .poi_color import dominant_icon_rgb
    layer = POIIconLayer()
    layer._init_icon_tools(cfg)
    layer._load_sprite(cfg)
    statuses = {key: layer.icon_map.icon_status(key) for key in keys}
    hidden_keys = {key for key, status in statuses.items() if status in {"hidden", "empty"}}
    if diagnostics is not None:
        for status in ("hidden", "empty"):
            diagnostics.setdefault(status, []).extend(key for key, value in statuses.items() if value == status)
    keys = sorted(keys - hidden_keys)
    side, columns = 48, 16
    atlas = Image.new("RGBA", (columns*side, max(1, (len(keys)+columns-1)//columns)*side))
    index = {}
    colors = {}
    for n, key in enumerate(keys):
        try:
            icon = layer.icon_map.render_icon(key, layer._sprite_img)
        except FileNotFoundError:
            LOGGER.warning("Missing POI icon asset: %s", key)
            icon = None
        if diagnostics is not None:
            diagnostics.setdefault("missing", []).extend(
                () if icon is not None else (key,))
        if icon is None:
            hidden_keys.add(key)
            continue
        icon = icon.convert("RGBA")
        rgb = dominant_icon_rgb(icon)
        luminance = .299 * rgb[0] + .587 * rgb[1] + .114 * rgb[2]
        if luminance > 200:
            rgb = tuple(max(0, int(value * .7)) for value in rgb)
        colors[key] = "#%02X%02X%02X" % rgb
        icon = ImageOps.contain(icon,
                                (side-4, side-4), Image.Resampling.LANCZOS)
        if not layer.icon_map.get_icon(key).get('borderless', False):
            # 光晕随图稿切换，保持深色图标的灰色外缘。
            icon = icon.convert("RGBA")
            icon_alpha = icon.getchannel("A")
            halo = icon_alpha.filter(ImageFilter.MaxFilter(5))
            halo_rgb = (115, 119, 128) if cfg.get("appearance") == "dark" else (255, 255, 255)
            halo_layer = Image.new("RGBA", icon.size, (*halo_rgb, 220))
            halo_layer.putalpha(halo)
            outlined = Image.new("RGBA", icon.size, (0, 0, 0, 0))
            outlined.alpha_composite(halo_layer)
            outlined.alpha_composite(icon)
            icon = outlined
        x, y = (n % columns)*side, (n // columns)*side
        atlas.paste(icon, (x+(side-icon.width)//2, y+(side-icon.height)//2))
        index[key] = {"x": x, "y": y, "width": side, "height": side, "pixelRatio": 2}
    atlas.save(root / "poi-sprite.png")
    (root / "poi-sprite.json").write_bytes(_json_bytes(index))
    return colors, hidden_keys


def _apply_poi_density(features, cfg):
    """在预览器的整数缩放级别复用正式的两阶段筛选器。"""
    from types import SimpleNamespace
    from .layers.poi_density import select_pois, poi_density_params
    profile = cfg.get("active_profile", {})
    modern = bool(profile.get("view"))
    grid, limit = poi_density_params(profile.get("density_tier", "standard"))
    for feature in features:
        feature["properties"]["visibleZooms"] = []
    for zoom in range(0, 25):
        ppm = 2**zoom / 156543.03392804097
        items = []
        for feature in features:
            props = feature["properties"]
            if (zoom < props["minZoom"]
                    or props.get("iconStatus") in {"missing", "hidden", "empty", "orphan"}):
                continue
            lng, lat = feature["geometry"]["coordinates"]
            items.append(SimpleNamespace(
                px=lng*METERS_PER_DEGREE*ppm, py=-lat*METERS_PER_DEGREE*ppm,
                priority=props["priority"], category=props["category"],
                name_source=props.get("nameSource", "fallback").lower(), label=props["name"], icon_id=props["iconKey"],
                source=props["poiId"], feature=feature,
                group_id=props.get("groupId", ""),
                semantic_level=props.get("semanticLevel", "BUILDING")))
        selected = items
        if (profile.get("density_enabled", True) if modern else cfg.get("visual_merge_enabled", True)):
            selected = select_pois(items,
                grid_size=grid if modern else _preview_number(cfg.get("grid_size", 100), 100),
                max_per_cell=limit if modern else int(cfg.get("max_per_cell", 2)),
                distance_px=0 if modern else float(cfg.get("visual_merge_distance", cfg.get("merge_distance", 48)))*ppm,
                pixels_per_world=ppm, overrides=cfg.get("merge_overrides", {}))
        for item in selected:
            item.feature["properties"]["visibleZooms"].append(zoom)


def _building_category(building) -> str:
    text = f"{getattr(building, 'service', '')} {_enum_text(getattr(building, 'role', ''))}".lower()
    for needle, category in (("residential", "residential"),
                             ("commercial", "commercial"),
                             ("industrial", "industrial"),
                             ("office", "office"),
                             ("transport", "publictransport"),
                             ("beautification", "green")):
        if needle in text:
            return category
    return "public"


def _write_geojson(root: Path, name: str, features: list[dict],
                   revision: int, sources: dict) -> None:
    filename = f"{name}.geojson"
    recorder = current_recorder()
    with perf_span(recorder, f"preview.serialize.{name}"):
        payload = _json_bytes({"type": "FeatureCollection", "features": features})
    with perf_span(recorder, f"preview.write.{name}"):
        (root / filename).write_bytes(payload)
    if recorder is not None:
        recorder.set_counter(f"source.{name}.features", len(features))
        recorder.set_counter(f"source.{name}.bytes", len(payload))
    sources[name] = f"{filename}?revision={revision}"


@measured("preview.builtArea.texture")
def _write_distance_texture(root: Path, field, revision: int) -> dict:
    """写出可供 WebGL 线性采样的有符号距离纹理。"""
    step_meters = 1.0
    distance = np.asarray(field.data, dtype=np.float32)
    packed = np.clip(
        np.rint(distance / step_meters) + 32768.0, 0, 65535,
    ).astype(np.uint16)
    encoded = np.zeros((*packed.shape, 3), dtype=np.uint8)
    encoded[..., 0] = (packed >> 8).astype(np.uint8)
    encoded[..., 1] = (packed & 255).astype(np.uint8)
    filename = "built-area-surface.png"
    Image.fromarray(encoded, mode="RGB").save(
        root / filename, format="PNG", optimize=True)
    return {
        "url": f"{filename}?revision={revision}",
        "encoding": "signed-distance-rg16",
        "zero": 32768.0,
        "stepMeters": step_meters,
        "sampling": "linear",
    }


def _preview_poi_params(style, options):
    from dataclasses import replace
    from .services.poi import POIJobParams

    data = getattr(style, "data", style)
    cfg = data.get("poi_icons", {})
    params = POIJobParams.from_style(data)
    selection = _preview_transit_selection(data, options)
    params = replace(params,
        transit_types=options.get("poi_transit_types", selection.types),
        transit_line_ids=options.get("poi_transit_line_ids", selection.line_ids))
    transit_cfg = {**cfg, "active_profile": cfg.get("transit_profile", cfg.get("active_profile"))}
    transit_params = POIJobParams.from_style({**data, "poi_icons": transit_cfg}, scope="transit")
    return params, replace(transit_params,
        min_priority=0, categories=(),
        transit_types=options.get("transit_view_types"),
        transit_line_ids=options.get("transit_view_line_ids"))


_PRESENT_ONLY_SOURCES = {"builtArea", "satellite", "transit", "stations", "traffic", "districts", "zones", "proceduralObjects"}


def preview_source_signatures(style, options):
    """只把几何依赖计入数据身份，绘制和可见性变化不重新编译数据。"""
    data = getattr(style, "data", style)
    from .built_area import DEFAULT_EXCLUDE_SERVICES
    from .satellite_filter import image_key
    transit_selection = _preview_transit_selection(style, options)
    built_cfg = data.get("built_area", {})
    if (str(built_cfg.get("backend", "surface")).lower() == "legacy"
            or bool(built_cfg.get("include_parks", False))):
        built = {k: v for k, v in built_cfg.items()
                 if k not in {"color", "opacity", "enabled"}}
        built["webglChaikinMax"] = _BUILT_PREVIEW_CHAIKIN_MAX
    else:
        built = {
            "surfaceSchema": "surface-v1",
            "cellMeters": float(
                built_cfg.get("surface_cell_meters", 8.0) or 8.0),
            "excludeServices": tuple(
                built_cfg.get("exclude_services") or DEFAULT_EXCLUDE_SERVICES),
        }
    from dataclasses import replace
    params, transit_params = _preview_poi_params(data, options)
    cfg = data.get("poi_icons", {})
    poi_resources = {key: cfg.get(key) for key in ("icons_dir", "appearance", "sprite")}
    poi_density = {key: cfg.get(key) for key in (
        "visual_merge_enabled", "grid_size", "max_per_cell",
        "visual_merge_distance", "merge_distance")}
    # 目录、密度和图集依赖数据；文字样式、显示尺寸和显隐由 Viewer 即时应用。
    def density_signature(params):
        profile = params.active_profile
        return [profile.get(key) for key in ("view", "density_enabled", "density_tier")]

    poi = {
        "catalog": params.fingerprint, "profileDensity": density_signature(params),
        **poi_resources, **poi_density,
        **{key: cfg.get(key) for key in (
            "use_game_names", "hidden_categories", "facility_selection",
            "facility_hierarchy",
        )},
    }
    road_geometry = {'pixelGeometryVersion': 1, 'orderVersion': ROAD_ORDER_VERSION,
                     'accurateIntersections': bool(data.get('roads', {}).get('accurate_intersections', True)),
                     'footprintFactors': sorted((f'{level}:{mode}', factor) for (level, mode), factor
                         in pixel_sizes.footprint_factors(data['roads']).items())}
    water_geometry = {"version": _WATER_PREVIEW_VERSION,
                      "upscale": _WATER_PREVIEW_UPSCALE,
                      "maxGridEdge": _WATER_PREVIEW_MAX_GRID_EDGE,
                      "rdp": _WATER_PREVIEW_RDP,
                      "chaikin": _WATER_PREVIEW_CHAIKIN,
                      "minArea": _WATER_PREVIEW_MIN_AREA}
    station_cfg = (data.get("transports") or {}).get("station", {}) or {}
    dependencies = {
        "satellite": [options.get("satelliteReady", False),
                      image_key(data)
                      if options.get("satelliteReady", False) else None],
        "terrain": [data.get("terrain", {}), options.get("terrain", {}), options.get("bounds")],
        "roads": road_geometry,
        "builtArea": built,
        "pois": ["line-membership-v3", "search-category-v1", poi,
                 transit_selection.to_dict(),
                 options.get("poi_transit_types"), options.get("poi_transit_line_ids"),
                 options.get("poi_hidden_categories"),
                 data.get("_poi_mapping_override"),
                 options.get("poi_mapping_revision", 0)],
        # 公共交通视图的图标只来自线路站点；普通地图的 POI 设置不能裁剪或使其失效。
        "transitViewPois": [
            # 只来自线路站点，不受普通地图装饰筛选影响。
            replace(transit_params, show_decorative_pois=True).fingerprint, density_signature(transit_params),
            cfg.get("use_game_names", False),
            cfg.get("facility_selection", {}),
            cfg.get("facility_hierarchy", {}),
            "line-stop-icons-v4", "search-category-v1",
            data.get("_poi_mapping_override"),
            options.get("poi_mapping_revision", 0),
            poi_resources,
        ],
        "transit": ["bus-corridors-v3", transit_selection.to_dict(), options.get("transit_color_mode"),
                    (data.get("transports") or {}).get("abstract", False),
                    ((data.get("transports") or {}).get("transit_view") or {}).get("composite_corridors", True),
                    {key: cfg.get("color") for key, cfg in data.get("transports", {}).get("types", {}).items()},
                    (data.get("transports") or {}).get("grouping", {})],
        "stations": [transit_selection.to_dict(), _preview_station_merge(station_cfg, options)],
        "districts": [
            "navigation-anchor-v1",
            "district-palette-index-v1",
            "facility-union-v1",
            sorted(options.get("district_ids") or []),
            sorted(options.get("park_ids") or []),
            options.get("district_ids") is None,
            options.get("park_ids") is None,
            {key: data.get("district", {}).get(key)
             for key in ("smooth_blur", "smooth_iters", "contour_upscale")},
            {key: data.get("zone", {}).get(key)
             for key in ("smooth_blur", "smooth_iters", "contour_upscale")},
        ],
    }
    dependencies["zones"] = dependencies["districts"]
    poi_icon_colors = {
        key: data.get("poi_icons", {}).get(key)
        for key in ("icons_dir", "appearance", "sprite", "icon_overrides")
        if key in data.get("poi_icons", {})
    }
    poi_icon_colors["mappingOverride"] = data.get("_poi_mapping_override")
    dependencies["buildings"] = ["navigation-anchor-v1", "building-categories-v1", poi_icon_colors, options.get("poi_mapping_revision", 0),
                                 data.get("poi_icons", {}).get("use_game_names", False)]
    dependencies["traffic"] = "edge-bands-v3"
    dependencies["railway"] = "physical-track-road-tram-v2"
    for key in ("forest", "proceduralObjects"):
        dependencies[key] = 1
    # labels.geojson 始终携带完整的道路 / 区划 / 区域文字。显示开关由
    # preview_theme 的轻量展示状态控制，不能让开关文字触发场景重编译。
    dependencies["labels"] = {"schema": "native-street-lines-v5-owned-names"}
    dependencies["labelFonts"] = _preview_font_inputs(data)
    dependencies["water"] = [water_geometry, options.get("bounds")]
    stage = options.get("growthStage", 100)
    if stage < 100:
        for key in ("roads", "buildings", "railway", "labels", "pois", "transitViewPois"):
            dependencies[key] = [dependencies[key], stage]
        for key in _PRESENT_ONLY_SOURCES:
            dependencies[key] = "city-growth-hidden"
    return {key: hashlib.sha256(_json_bytes(value)).hexdigest() for key, value in dependencies.items()}


def _preview_font_inputs(style):
    from .fonts import _custom_font_candidates

    data = getattr(style, "data", style) or {}
    labels = data.get("labels", data.get("label", {}))
    result = {}
    for kind in ("road", "district", "park"):
        cfg = labels.get(kind, {})
        family = str(cfg.get("font") or "").strip()
        bold = bool(cfg.get("bold", False))
        candidates = _custom_font_candidates(family, bold) if family else []
        if candidates:
            path = candidates[0]
            info = path.stat()
            result[kind] = {"path": str(path), "bold": bold,
                            "mtime": info.st_mtime_ns, "size": info.st_size}
    return result


def _preview_font_assets(root, inputs):
    # 浏览器字体需要单个 SFNT 字体面，用户提供 TTC 集合时也要提取。
    assets = {}
    files = {}
    for kind, entry in inputs.items():
        path = Path(entry["path"])
        if path not in files:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()[:24]
            filename = f"label-font-{digest}.{'otf' if path.suffix.lower() == '.otf' else 'ttf'}"
            target = root / filename
            if path.suffix.lower() in {".ttc", ".otc"}:
                from fontTools.ttLib import TTFont

                with TTFont(str(path), fontNumber=0) as font:
                    font.save(target)
            else:
                shutil.copyfile(path, target)
            files[path] = (filename, digest)
        filename, digest = files[path]
        weight = "Bold" if entry["bold"] else "Regular"
        assets[kind] = {"family": f"CSLPreview-{digest}-{weight}", "url": filename}
    return assets


@dataclass
class PreviewSceneBundle:
    root: Path
    scene_id: str
    revision: int
    manifest: dict
    _lock: Any = field(default_factory=threading.Lock, repr=False)
    _readers: int = field(default=0, init=False, repr=False)
    _retired: bool = field(default=False, init=False, repr=False)
    navigation_session: Any = field(default=None, repr=False)
    _navigation_lock: Any = field(default_factory=threading.Lock, repr=False)
    _traffic_lock: Any = field(default_factory=threading.Lock, repr=False)
    _preview3d_lock: Any = field(default_factory=threading.Lock, repr=False)
    _preview3d: bytes | None = field(default=None, init=False, repr=False)

    def traffic_path(self) -> Path:
        path = self.root / "traffic.geojson"
        with self._traffic_lock:
            if not path.exists():
                if self.navigation_session is None:
                    raise RuntimeError("Traffic source requires a document session")
                body = _json_bytes(_traffic_collection(self.navigation_session))
                temporary = path.with_suffix(".tmp")
                temporary.write_bytes(body)
                temporary.replace(path)
        return path

    def navigation_payload(self) -> dict | None:
        if self.navigation_session is None:
            return None
        with self._navigation_lock:
            return self.navigation_session.navigation()

    def preview3d_payload(self) -> bytes | None:
        session = self.navigation_session
        if session is None or "preview3d" not in self.manifest:
            return None
        with self._preview3d_lock:
            if self._preview3d is None:
                from .preview_terrain import preview_3d_grid
                self._preview3d = _json_bytes({
                    "terrain": preview_3d_grid(session.document.terrain, self.manifest["world"]["bounds"]),
                    "bridges": _preview_3d_bridges(session.road_scene()),
                })
            return self._preview3d

    def retain(self) -> None:
        with self._lock:
            if self._retired:
                raise RuntimeError("Preview snapshot has already been released")
            self._readers += 1

    def release(self) -> None:
        with self._lock:
            self._readers -= 1
            remove = self._retired and self._readers == 0
        if remove:
            shutil.rmtree(self.root, ignore_errors=True)

    def close(self) -> None:
        with self._lock:
            self._retired = True
            remove = self._readers == 0
        if remove:
            shutil.rmtree(self.root, ignore_errors=True)


class PreviewSceneCompiler:
    """编译不可变且完整的中央预览场景资源包。"""

    @classmethod
    def compile_roads(
        cls, session, style: Any, revision: int,
        *, visible: bool = True, visibility: dict[str, bool] | None = None,
        options: dict[str, Any] | None = None, previous: PreviewSceneBundle | None = None,
    ) -> PreviewSceneBundle:
        """将道路几何和局部上下顺序编译为预览图层数据。"""
        started = time.perf_counter()
        options = {**(options or {}), "style": getattr(style, "data", style)}
        phase = options.get("phase", "full")
        if phase == "base":
            from copy import deepcopy
            options["style"] = deepcopy(options["style"])
            options["style"].setdefault("roads", {})["accurate_intersections"] = False
        performance = options.get("performance")
        report = options.get("progress", lambda _pct, _message: None)
        check_cancel = options.get("check_cancel", lambda: None)
        check_cancel()
        stage = validate_stage(options.get("growthStage", 100))
        index = GrowthIndex.for_session(session)
        growth = index if index.available else None
        if stage < 100:
            if not growth:
                raise ValueError("This document has no CS1 construction order")
            visibility = stage_visibility(visibility or {}, stage)
        document = session.document
        if (visibility or {}).get("satellite", False):
            from .satellite_image import ensure_satellite
            ensure_satellite(document)
        options["satelliteReady"] = stage == 100 and bool((visibility or {}).get("satellite", False)
                                         or (previous and previous.manifest["sources"].get("satellite")))
        # 这些字符串会原样出现在状态栏里 —— 只写用户看得懂的动作，
        # 不带 WebGL / 场景 / 编译 / 版本号这类内部词。
        report(3, tr("gui.progress.scene.roads"))
        with perf_span(performance, "preview.road_scene"):
            scene = session.road_scene()
        report(12, tr("gui.progress.scene.data"))
        with perf_span(performance, "preview.identity"):
            fingerprint = session.service_cache.get_or_compute("preview_identity", {}, lambda: _document_fingerprint(session.document))
        check_cancel()
        scene_id = f"{fingerprint}-{id(session):x}"
        root = Path(tempfile.mkdtemp(prefix="csl-preview-scene-"))
        try:
            signatures = preview_source_signatures(options["style"], options)
            if phase == "base":
                signatures = {key: value for key, value in signatures.items() if key in {"roads", "buildings"}}
            previous_manifest = previous.manifest if previous else {}
            old_signatures = previous_manifest.get("sourceSignatures", {})
            changed = ({key for key, value in signatures.items()
                        if old_signatures.get(key) != value}
                       if not options.get("force") else set(signatures))
            if performance is not None:
                signature_changes = sum(
                    old_signatures.get(key) != value
                    for key, value in signatures.items())
                performance.set_counter("preview.signature_changed_sources",
                                        signature_changes)
                performance.set_counter("preview.rebuilt_sources", len(changed))
                performance.update_metadata(
                    preview_force_rebuild=bool(options.get("force")))
            sources = dict(previous_manifest.get("sources", {}))
            surface_fields = dict(previous_manifest.get("surfaceFields", {}))
            if previous:
                # 不可变文件可链接进下一快照，避免重新复制 GeoJSON。
                for path in previous.root.iterdir():
                    if path.name not in {"manifest.json", "traffic.tmp"}:
                        try:
                            os.link(path, root / path.name)
                        except OSError:
                            shutil.copy2(path, root / path.name)
            # 路口由道路描边的圆形端点组合，渐进链接时也必须移除旧版点圆源。
            sources.pop("roadJunctions", None)
            (root / "road-junctions.geojson").unlink(missing_ok=True)
            # 新快照的土地利用直接读取建筑，不能继承旧快照的重复几何。
            sources.pop("landUse", None)
            (root / "landUse.geojson").unlink(missing_ok=True)
            options["changed"] = changed
            options["terrainCorners"] = previous_manifest.get("terrainCorners")
            options["surfaceFields"] = surface_fields
            for key in changed:
                filename = sources.get(key, "").split("?")[0]
                if filename and (root / filename).exists():
                    (root / filename).unlink()
            if {"pois", "transitViewPois"} & changed:
                for name in ("poi-sprite.png", "poi-sprite.json"):
                    (root / name).unlink(missing_ok=True)
            if "builtArea" in changed:
                (root / "built-area-surface.png").unlink(missing_ok=True)
            if stage < 100:
                for key in _PRESENT_ONLY_SOURCES:
                    sources.pop(key, None)
                surface_fields.pop("builtArea", None)
                options["changed"] = changed - _PRESENT_ONLY_SOURCES
            if "roads" in changed:
                report(16, tr("gui.progress.scene.draw_roads"))
                with perf_span(performance, "preview.sources.roads"):
                    accurate = bool(options["style"].get("roads", {}).get("accurate_intersections", True))
                    line_features, road_order = _ordered_road_features(
                        scene, session.road_order(accurate=accurate),
                        footprint_factors=pixel_sizes.footprint_factors(options['style']['roads']), growth=growth)
                check_cancel()
                options["roadOrder"] = road_order

                if stage < 100:
                    line_features = _visible_growth_features(line_features, stage)
                _write_geojson(root, "roads", line_features, revision, sources)
            report(26, tr("gui.progress.scene.layers"))
            with perf_span(performance, "preview.sources.domains"), ExitStack() as domain_scope:
                terrain_corners = cls._compile_domain_sources(
                    document, session, root, int(revision), sources, options or {},
                    domain_scope=domain_scope)
            check_cancel()

            fonts = previous_manifest.get("fonts", {})
            if "labelFonts" in changed:
                for path in root.glob("label-font-*"):
                    path.unlink()
                fonts = _preview_font_assets(root, _preview_font_inputs(options["style"]))
            report(91, tr("gui.progress.scene.write"))
            from .export_region import document_bounds
            wx0, wz0, wx1, wz1 = options.get("bounds") or document_bounds(document)
            manifest = {
                "schemaVersion": SCHEMA_VERSION,
                "performanceDiagnostics": bool(performance and performance.enabled),
                "sceneId": scene_id,
                "growthStage": stage,
                **({"growthLayers": sorted(GROWTH_LAYERS)} if stage < 100 else {}),
                "revision": int(revision),
                "phase": phase,
                "completion": "base" if phase == "base" else "complete",
                "compileSeconds": time.perf_counter()-started,
                "documentFingerprint": fingerprint,
                "world": {
                    "bounds": [wx0, wz0, wx1, wz1],
                    "geoBounds": [[-wz1 / METERS_PER_DEGREE, wx0 / METERS_PER_DEGREE],
                                  [-wz0 / METERS_PER_DEGREE, wx1 / METERS_PER_DEGREE]],
                    "projection": "csl-local-v1",
                    "orientation": "screen-right=-z;screen-up=+x",
                    "worldToGeo": {"lng": "-z/111195", "lat": "x/111195"},
                    "geoToWorld": {"x": "lat*111195", "z": "-lng*111195"},
                },
                "sources": sources,
                "roadOrder": options.get("roadOrder", previous_manifest.get("roadOrder", {})),
                "busCorridors": options.get("busCorridors", previous_manifest.get("busCorridors", {})),
                "sourceSignatures": signatures,
                "sourceRevisions": {key: (int(revision) * 2 + (phase == "full") if "phase" in options else int(revision)) if key in changed else
                    previous_manifest.get("sourceRevisions", {}).get(key, int(revision)) for key in signatures},
                "terrainCorners": terrain_corners,
                "satelliteAvailable": document._satellite_info is not None,
                "satelliteSize": options.get("satelliteSize", previous_manifest.get("satelliteSize")),
                "satelliteCorners": options.get("satelliteCorners", previous_manifest.get("satelliteCorners")),
                "surfaceFields": surface_fields,
                "areaSurfaces": True,
                "poiAtlas": {"image": "poi-sprite.png", "index": "poi-sprite.json"},
                "poiIconDiagnostics": options.get("poiIconDiagnostics", {}),
                "layers": {"satellite": False, **{key: True for key in (
                    "terrain", "built_area", "poi_area", "land_use", "water",
                    "building", "road", "railway", "traffic",
                    "procedural_objects", "transit", "district", "zone", "poi",
                    "label", "watermark")}, **(visibility or {}), "road": bool(visible)},
                # 此顺序与 PNG 渲染器的标准绘制顺序一致；预览器可拆分图层，但必须保留分组顺序。
                "renderStack": list(_preview_render_stack()),
                "theme": preview_theme(style, options),
                "fonts": fonts,
                "navigation": {"schemaVersion": 1, "url": "navigation.json"},
            }
            terrain = document.terrain
            if (stage == 100 and terrain.height.values is not None and terrain.cell > 0
                    and min(terrain.rows, terrain.cols) >= 2):
                manifest["preview3d"] = {"url": "preview3d.json"}
            with perf_span(performance, "preview.manifest"):
                if not (root / "poi-sprite.png").exists():
                    Image.new("RGBA", (1, 1)).save(root / "poi-sprite.png")
                    (root / "poi-sprite.json").write_text("{}", encoding="utf-8")
                (root / "manifest.json").write_bytes(_json_bytes(manifest))
            report(94, tr("gui.progress.scene.ready"))
            return PreviewSceneBundle(root, scene_id, int(revision), manifest,
                                      navigation_session=session)
        except Exception:
            shutil.rmtree(root, ignore_errors=True)
            raise

    @classmethod
    def compile_full(cls, session, style: Any, revision: int,
                     *, visibility: dict[str, bool] | None = None,
                     options: dict[str, Any] | None = None, previous: PreviewSceneBundle | None = None,
                     ) -> PreviewSceneBundle:
        """完整场景的公开入口，以道路几何作为基础。"""
        layer_state = dict(visibility or {})
        return cls.compile_roads(
            session, style, revision,
            visible=layer_state.get("road", True), visibility=layer_state,
            options=options, previous=previous)

    @staticmethod
    def _compile_domain_sources(document, session, root: Path, revision: int,
                                sources: dict, options: dict[str, Any],
                                *, domain_scope: ExitStack) -> list[list[float]] | None:
        terrain_corners = options.get("terrainCorners")
        from .preview_terrain import raster_session_for_bounds
        raster_session = raster_session_for_bounds(session, options.get("bounds"))
        from .building_names import BuildingNames
        building_names = BuildingNames(document.buildings, options["style"].get(
            "poi_icons", {}).get("use_game_names", False))
        report = options.get("progress", lambda _pct, _message: None)
        performance = options.get("performance")
        domain_order = [
            ("terrain", "地形纹理"), ("buildings", "建筑与用地"),
            ("builtArea", "建成区"), ("forest", "森林"),
            ("water", "平滑水域"), ("railway", "铁路"),
            ("transit", "公共交通"), ("stations", "站点"),
            ("traffic", "交通状态"), ("districts", "区划"),
            ("pois", "兴趣点"),
            ("labels", "文字标注"),
            ("proceduralObjects", "程序化物体"),
        ]
        active_domains = [(key, label) for key, label in domain_order
                          if key in options["changed"]]
        domain_index = {key: index for index, (key, _label)
                        in enumerate(active_domains)}

        def facility_catalog_for_style():
            """返回预览各领域共享的单一语义目录。"""
            cached = options.get("_facility_catalog")
            if cached is not None:
                return cached
            with perf_span(performance, "preview.facilities.catalog"):
                cached = session.facility_catalog()
            options["_facility_catalog"] = cached
            return cached

        def building_semantics(building, catalog):
            group = (catalog.group_for_building(int(building.id))
                     if catalog else None)
            if group is None:
                return ("BUILDING", "", "",
                        None if catalog is None else catalog.building_zone_id.get(
                            int(building.id)), 0, 0)
            level = _enum_text(group.semantic_level)
            parent = (group.id if level == "FACILITY"
                      else group.parent_group_id)
            return (level, str(group.id), str(parent or ""),
                    group.source_zone_id, len(group.member_building_ids),
                    len(group.root_building_ids))

        def start_domain(key: str, label: str) -> None:
            options.get("check_cancel", lambda: None)()
            domain_scope.close()
            index = domain_index.get(key, 0)
            total = max(len(active_domains), 1)
            report(28 + 64 * index / total, tr("gui.progress.scene.draw_layer", label=label))
            domain_scope.enter_context(perf_span(performance, f"preview.sources.{key}"))

        if "satellite" in options["changed"] and options.get("satelliteReady"):
            from .satellite_image import compile_satellite
            options["satelliteCorners"] = compile_satellite(
                document, root, options["style"],
                progress=lambda pct, message: report(28 + pct*.3, message))
            with Image.open(root / "satellite.png") as image:
                options["satelliteSize"] = list(image.size)
            sources["satellite"] = f"satellite.png?revision={revision}"
        if "terrain" in options["changed"]:
            start_domain("terrain", "地形纹理")
            from .preview_terrain import PreviewTerrainCompiler
            terrain_corners = PreviewTerrainCompiler.compile(
                raster_session, options["style"], options.get("terrain", {}), root,
                bounds=options.get("bounds"))
            if terrain_corners:
                sources["terrain"] = f"terrain.png?revision={revision}"
        if "buildings" in options["changed"]:
            start_domain("buildings", "建筑与用地")
            facility_catalog = facility_catalog_for_style()
            from .services.poi import facility_container_building_ids
            facility_container_ids = facility_container_building_ids(document)
            from .poi_color import POIColorResolver
            color_resolver = POIColorResolver(
                {**(options["style"].get("poi_icons", {}) or {}),
                 "_poi_mapping_override": options["style"].get("_poi_mapping_override")})
            buildings = []
            categories = building_categories(document)
            for item in document.buildings:
                if int(item.id) in facility_container_ids:
                    continue
                geometry = _polygon_geometry(item.footprint.points)
                if geometry is None:
                    continue
                category = _building_category(item)
                selected_name = building_names.building(item)
                name = selected_name.text
                (semantic_level, group_id, parent_poi_id, area_id,
                 group_member_count, group_root_count) = (
                    building_semantics(item, facility_catalog))
                resolved_color = (color_resolver.building_color(item, document.metadata.origin.game.lower())
                                  if color_resolver is not None else None)
                poi_color = ("#%02X%02X%02X" % tuple(resolved_color[1])
                             if resolved_color is not None else None)
                buildings.append(_feature(
                    f"building:{item.id}", geometry, buildingId=int(item.id),
                    category=category, role=_enum_text(item.role), name=name,
                    nameSource=selected_name.source, categoryId=item.category_id,
                    categoryName=item.category_name, categoryLocale=item.category_locale,
                    colorCategory=categories[item.id],
                    height_m=item.height_m, base_elevation_m=item.base_elevation_m,
                    height_source=item.height_source,
                    poiColor=poi_color,
                    stationId=item.station_id, semanticLevel=semantic_level,
                    groupId=group_id, parentPoiId=parent_poi_id,
                    areaId=area_id, groupMemberCount=group_member_count,
                    groupRootCount=group_root_count,
                    geometryRole="building"))
            index = GrowthIndex.for_session(session)
            if index.available:
                for feature in buildings:
                    feature["growthStart"] = index.buildings.get(feature["properties"]["buildingId"], 100)
            if options.get("growthStage", 100) < 100:
                buildings = _visible_growth_features(buildings, options["growthStage"])
            _write_geojson(root, "buildings", buildings, revision, sources)

        if "builtArea" in options["changed"]:
            start_domain("builtArea", "建成区")
            cfg = options["style"].get("built_area", {})
            use_surface = (
                str(cfg.get("backend", "surface")).lower() != "legacy"
                and not bool(cfg.get("include_parks", False))
            )
            if use_surface:
                from .built_area import DEFAULT_EXCLUDE_SERVICES
                model = session.surface_model({
                    "include_water": False,
                    "include_districts": False,
                    "cell_meters": float(
                        cfg.get("surface_cell_meters", 8.0) or 8.0),
                    "exclude_services": tuple(
                        cfg.get("exclude_services") or DEFAULT_EXCLUDE_SERVICES),
                })
                if model.built_area_distance is not None:
                    descriptor = _write_distance_texture(
                        root, model.built_area_distance, revision)
                    descriptor.update({
                        "cacheKey": model.cache_key,
                        "schemaVersion": model.schema_version,
                        "worldBounds": list(model.world_transform.bounds),
                    })
                    options["surfaceFields"]["builtArea"] = descriptor
                    sources.pop("builtArea", None)
                else:
                    options["surfaceFields"].pop("builtArea", None)
                    _write_geojson(root, "builtArea", [], revision, sources)
            else:
                from .built_area import _poly_area, compute_built_area_rings
                from .layers.built_area_layer import _chaikin
                _regions, rings = compute_built_area_rings(
                    document, **{key: cfg[key] for key in (
                        "cell_meters", "buffer_meters", "exclude_services",
                        "include_parks", "contour_upscale", "smooth_blur")
                        if key in cfg})
                smooth_iters = min(
                    _BUILT_PREVIEW_CHAIKIN_MAX,
                    max(0, int(cfg.get("smooth_iters", 4) or 0)))
                rings = [smooth for ring in rings
                         for smooth in (_chaikin(ring, smooth_iters),)
                         if len(smooth) >= 3 and _poly_area(smooth) > 1e-6]
                built = [_feature(
                    f"built:{i}", geometry, geometryRole="built-area")
                    for i, geometry in enumerate(_ring_geometries(rings))]
                _write_geojson(root, "builtArea", built, revision, sources)
                options["surfaceFields"].pop("builtArea", None)

        if "forest" in options["changed"]:
            start_domain("forest", "森林")
            forest_cells: set[tuple[int, int]] = set()
            for forest in document.forests:
                values = forest.data
                for index in range(0, len(values) - 1, 2):
                    forest_cells.add((int(values[index] // 64),
                                      int(values[index + 1] // 64)))
            _write_geojson(root, "forest", [_feature(
                f"forest:{gx}:{gz}", {"type": "Point",
                    "coordinates": world_to_geo(gx * 64 + 32, gz * 64 + 32)},
                geometryRole="forest") for gx, gz in sorted(forest_cells)],
                revision, sources)

        if "water" in options["changed"]:
            start_domain("water", "平滑水域")
            water_features = []
            from .built_area import _poly_area
            from .layers.water_layer import prepare_water_ring
            from .shoreline import smooth_shoreline
            water_upscale = _preview_water_upscale(document)
            # 简化距离与面积跟随采样倍数换算，保持原世界单位阈值。
            grid_scale = water_upscale / _WATER_PREVIEW_UPSCALE
            water = raster_session.water_geometry({
                "upscale": water_upscale,
                "min_area": _WATER_PREVIEW_MIN_AREA * grid_scale ** 2,
            })
            if water is None:
                rings = [[(p.x, p.z) for p in body.polygon.points]
                         for body in getattr(document.derived, "water_bodies", ())]
            else:
                rings = []
                for index in range(len(water.polygons)):
                    points, pinned = prepare_water_ring(water, index, _WATER_PREVIEW_RDP * grid_scale)
                    smooth = smooth_shoreline(points, pinned, _WATER_PREVIEW_CHAIKIN)
                    if len(smooth) < 3 or _poly_area(smooth) <= 1e-6:
                        continue
                    rings.append([
                        (water.origin_x
                         + (float(x) + .5) / water.upscale * water.cell,
                         water.origin_z
                         + (float(z) + .5) / water.upscale * water.cell)
                        for x, z in smooth
                    ])
            for index, geometry in enumerate(_ring_geometries(rings)):
                shore = sum(hypot(b[0] - a[0], b[1] - a[1])
                            for ring in geometry['coordinates'] for a, b in zip(ring, ring[1:]))
                water_features.append(_feature(
                    f"water:{index}", geometry, geometryRole="water",
                    areaSquareMeters=_preview_area_square_meters(geometry),
                    shorelineMeters=round(shore * METERS_PER_DEGREE)))
            _write_geojson(root, "water", water_features, revision, sources)

        if "railway" in options["changed"]:
            start_domain("railway", "铁路")
            if options.get("growthStage", 100) < 100:
                stages = GrowthIndex.for_session(session).segments
                tracks = _visible_growth_features(_rail_features(document, stages), options["growthStage"])
            else:
                tracks = list(_rail_features(document))
            _write_geojson(root, "railway", tracks, revision, sources)

        if "transit" in options["changed"]:
            start_domain("transit", "公共交通")
            from .services.transit.geometry import resolve_route_geometry
            from .transit import type_def

            mapdata = session._legacy_view()
            from .services.transit.color import display_color, view_line_colors
            view_colors = view_line_colors(session.document.transit_lines, options.get("transit_color_mode", "game"))
            transit = []
            geometry_cache = {}
            model = _preview_transit_model(
                mapdata, options["style"], options, session=session)
            transport_cfg = options["style"].get("transports", {})
            bus_geometry = {}
            options["busCorridors"] = {}
            if (not transport_cfg.get("abstract", False)
                    and (transport_cfg.get("transit_view") or {}).get("composite_corridors", True)):
                from .carrier import build_bus_corridors
                layout = build_bus_corridors(session.document, model)
                bus_geometry = layout.line_geometries()
                options["busCorridors"] = layout.recovery_report()
            raw_by_id = model.source_lines
            stops_by_line = {}
            for route in model.routes:
                stops_by_line[route.line_id] = max(
                    stops_by_line.get(route.line_id, 0), len(route.stop_ids))
            for line in model.lines:
                source_line = raw_by_id.get(int(line.id))
                if source_line is None:
                    continue
                kind = line.kind
                resolved = resolve_route_geometry(
                    mapdata, source_line, kind, cache=geometry_cache)
                parts = [part for part in resolved.parts or (resolved.points,) if len(part) >= 2]
                display_parts = bus_geometry[line.id].parts if line.id in bus_geometry else parts
                coordinates = [[world_to_geo(point.x, point.z) for point in part] for part in display_parts]
                if not coordinates:
                    continue
                line_id = int(line.id)
                td = type_def(source_line.type)
                type_cfg = options["style"].get("transports", {}).get("types", {}).get(td.key, {})
                color = display_color(line, model, type_cfg, td.style, view_colors)
                route_length = sum(
                    ((float(a.x) - float(b.x)) ** 2
                     + (float(a.z) - float(b.z)) ** 2) ** .5
                    for part in parts for a, b in zip(part, part[1:]))
                transit.append(_feature(
                    f"route:{line_id}",
                    ({"type": "LineString", "coordinates": coordinates[0]} if len(coordinates) == 1
                     else {"type": "MultiLineString", "coordinates": coordinates}),
                    routeId=line_id, lineId=line_id,
                    groupId=(model.group_of.get(line_id).id
                             if model.group_of.get(line_id) is not None else None),
                    name=str(line.name or ""),
                    kind=_enum_text(kind).lower(), pathKind=_enum_text(resolved.kind),
                    color=color,
                    stopCount=stops_by_line.get(line_id, 0),
                    lengthMeters=route_length,
                    geometryRole="transit-line"))
            _write_geojson(root, "transit", transit, revision, sources)

        if "stations" in options["changed"]:
            start_domain("stations", "站点")
            stations = []
            mapdata = session._legacy_view()
            model = _preview_transit_model(
                mapdata, options["style"], options, session=session)
            for item in model.stations:
                serving = {int(value) for value in getattr(
                    item, "serving_line_ids", ())}
                position = item.position
                if position is None:
                    continue
                name_obj = getattr(item, "name", "")
                name = str(getattr(name_obj, "text", name_obj) or "").strip()
                stations.append(_feature(
                    f"station:{item.id}", {"type": "Point",
                        "coordinates": world_to_geo(position.x, position.z)},
                    stationId=str(item.id), name=name, poiId=f"station:{item.id}",
                    memberStopIds=list(item.member_stop_ids), symbolKind="station", drawName=bool(name),
                    kind=_enum_text(getattr(item, "kind", "station")).lower(),
                    servingLineIds=sorted(serving),
                    servingGroupIds=sorted(int(value) for value in getattr(
                        item, "serving_group_ids", ())),
                    servingLineCount=len(serving),
                    nameSource=str(getattr(name_obj, "source", "") or ""),
                    priority=len(serving),
                    geometryRole="station"))
            _write_geojson(root, "stations", stations, revision, sources)

        if "traffic" in options["changed"]:
            sources["traffic"] = f"traffic.geojson?revision={revision}"

        if "districts" in options["changed"]:
            start_domain("districts", "区划")
            district_features, zone_features = [], []
            district_ids = options.get("district_ids")
            park_ids = options.get("park_ids")
            from .layers.district_layer import (
                DistrictLayer, renderable_administrative_districts,
            )
            from .layers.zone_layer import ZoneLayer

            administrative = renderable_administrative_districts(document, district_ids)
            functional = [
                item for item in document.districts
                if item.kind == "PARK_ZONE"
                and str(getattr(item, "type_label", "") or "").strip().lower()
                not in ("", "none", "0")
                and (park_ids is None or int(item.id) in park_ids)
            ]
            style = options["style"]
            district_contours = _grid_contour_geometries(
                administrative,
                float(getattr(document, "district_cell", 0.0) or 0.0),
                DistrictLayer(), style.get("district", {}), layer_grid_bounds(document))
            zone_contours = _grid_contour_geometries(
                functional,
                float(getattr(document, "park_cell", 0.0) or 0.0),
                ZoneLayer(), style.get("zone", {}), layer_grid_bounds(document))
            from .zone_geometry import functional_zone_geometries
            for item, polygons, source_ids in functional_zone_geometries(functional):
                coordinates = [[
                    [world_to_geo(x, z) for x, z in ring] for ring in rings
                ] for rings in polygons]
                geometry = ({"type": "Polygon", "coordinates": coordinates[0]}
                            if len(coordinates) == 1 else
                            {"type": "MultiPolygon", "coordinates": coordinates})
                zone_features.append(_feature(
                    f"area:{item.id}", geometry, areaId=int(item.id),
                    sourceAreaIds=source_ids, name=item.name.text, kind=item.kind,
                    zoneKind=_enum_text(item.zone_kind), geometryRole="area",
                    areaSquareMeters=_preview_area_square_meters(geometry)))
            for palette_index, item in enumerate((*administrative, *(item for item in functional if item.grid_points))):
                target = zone_features if item.kind == "PARK_ZONE" else district_features
                contours = zone_contours if item.kind == "PARK_ZONE" else district_contours
                geometries = list(contours.get(int(item.id), ()))
                # DistrictGrid 和 ParkGrid 是正式渲染器使用的权威几何；只有无法生成有效网格时才使用旧边界。
                if not geometries and item.boundary:
                    geometry = _polygon_geometry(item.boundary.points)
                    if geometry:
                        geometries.append(geometry["coordinates"])
                if geometries:
                    geometry = ({"type": "Polygon", "coordinates": geometries[0]}
                                if len(geometries) == 1 else
                                {"type": "MultiPolygon", "coordinates": geometries})
                    target.append(_feature(
                        f"area:{item.id}", geometry, areaId=int(item.id),
                        name=item.name.text, kind=item.kind,
                        zoneKind=_enum_text(item.zone_kind), geometryRole="area",
                        areaSquareMeters=_preview_area_square_meters(geometry),
                        **({"paletteIndex": palette_index} if item.kind != "PARK_ZONE" else {})))
            _write_geojson(root, "districts", district_features, revision, sources)
            _write_geojson(root, "zones", zone_features, revision, sources)

        if {"pois", "transitViewPois"} & options["changed"]:
            start_domain("pois", "兴趣点")
            rebuild_pois = "pois" in options["changed"]
            rebuild_transit = "transitViewPois" in options["changed"]
            from dataclasses import asdict
            cfg = options["style"].get("poi_icons", {})
            from .building_names import BuildingNames
            names = BuildingNames(document.buildings, cfg.get("use_game_names", False))
            visibility_snapshot = cfg.get("visibility_snapshot")
            has_visibility_snapshot = isinstance(visibility_snapshot, dict)
            active_profile = cfg.get("active_profile", {})
            modern_profile = isinstance(active_profile, dict) and bool(active_profile)
            hidden_categories = {
                str(value) for value in cfg.get("hidden_categories", ())
            }
            params, transit_view_params = _preview_poi_params(options["style"], options)
            # 名字完整进入 POI 数据，建筑 / 交通文字开关由 Viewer 即时控制。
            # 两个细分筛选（玩家命名设施 / 重要公共设施）仍只作用于导出 PNG。
            poi_catalog = session.poi_catalog(
                asdict(params),
                override_path=options["style"].get("_poi_mapping_override"),
            ) if rebuild_pois else None
            transit_view_catalog = session.poi_catalog(
                asdict(transit_view_params),
                override_path=options["style"].get("_poi_mapping_override"),
            ) if rebuild_transit else None
            from .services.poi.visibility import visible_pois, icon_visibility_dependencies
            from .services.poi.ownership import poi_group_for, poi_visibility_group_for, sublayer_for
            poi_items = visible_pois(
                poi_catalog, cfg, visibility_snapshot=visibility_snapshot,
                include_hidden_icons=True) if rebuild_pois else ()
            normal_visibility_dependencies = icon_visibility_dependencies(poi_catalog) if rebuild_pois else {}
            transit_visibility_dependencies = icon_visibility_dependencies(transit_view_catalog) if rebuild_transit else {}
            catalog_kinds = set(getattr(poi_catalog, "kinds", ()))
            group_by_id = {
                str(group.id): group
                for group in getattr(poi_catalog, "facility_groups", ())
            }
            # 两源共享图集；未变源保留原文件，但其图标仍须进入新图集。
            pois = [] if rebuild_pois else json.loads(
                (root / sources["pois"].split("?")[0]).read_bytes())["features"]
            transit_view_pois = [] if rebuild_transit or "transitViewPois" not in sources else json.loads(
                (root / sources["transitViewPois"].split("?")[0]).read_bytes())["features"]
            icon_diagnostics = {"hidden": [], "missing": [], "orphan": []}
            for item in poi_items:
                if not modern_profile and item.priority < params.min_priority:
                    continue
                group_name = poi_group_for(item)
                owner = sublayer_for(item)
                if not (has_visibility_snapshot or modern_profile) and params.categories and item.category not in params.categories:
                    continue
                if not has_visibility_snapshot and item.category in hidden_categories:
                    continue
                selected_name = names.poi(item, group_by_id)
                display_name = selected_name.text
                group = group_by_id.get(str(getattr(item, "group_id", "") or ""))
                pois.append(_feature(
                    f"poi:{item.id}", {"type": "Point", "coordinates": world_to_geo(item.anchor.x, item.anchor.z)},
                    poiId=str(item.id), sourceId=item.source.id, sourceKind=item.source.kind,
                    category=item.category, kind=item.kind,
                    servingLineIds=list(item.serving_line_ids), lineRelated=item.source.kind == "stop" or bool(item.serving_line_ids),
                    poiGroup=group_name, visibilityGroup=poi_visibility_group_for(item),
                    visibilityGroups=normal_visibility_dependencies[str(item.id)],
                    iconKey=item.icon_key, name=display_name,
                    semanticLevel=str(getattr(item, "semantic_level", "BUILDING")),
                    groupId=str(getattr(item, "group_id", "") or ""),
                    parentPoiId=str(getattr(item, "parent_poi_id", "") or ""),
                    areaId=(getattr(item, "area_id", None)
                            if getattr(item, "area_id", None) is not None
                            else (None if group is None else group.source_zone_id)),
                    groupMemberCount=(0 if group is None
                                      else len(group.member_building_ids)),
                    groupRootCount=(0 if group is None
                                    else len(group.root_building_ids)),
                    # 地图类型自己的 no_names（红绿灯、出入口）仍不能画名字；
                    # 建筑 / 交通总开关由 Viewer 处理。
                    drawName=bool(item.draw_name or selected_name.source == "category"),
                    priority=int(item.priority),
                    # 独立交通设施保持可见，子对象沿用所属设施的细节阈值。
                    minZoom=(0. if owner == "transit" and not item.parent_poi_id else max(
                        8., log2(max(float(item.min_zoom), 1e-6)
                                 * 4096 / 17280 * 156543.03392804097))),
                    owner=owner,
                    nameSource=selected_name.source,
                    iconStatus=("orphan" if item.kind not in catalog_kinds
                                else "pending"),
                    geometryRole="poi", **_poi_stop_members(item)))
            # 交通视图标注沿用普通地图 POI 的名称和 drawName 协议，可见性由预览器单独控制。
            transit_view_kinds = set(getattr(transit_view_catalog, "kinds", ()))
            transit_visibility_cfg = {
                "facility_hierarchy": cfg.get("facility_hierarchy", {}),
                "facility_selection": cfg.get("facility_selection", {}),
                "active_profile": cfg.get("transit_profile", active_profile),
            }
            transit_group_by_id = {
                str(value.id): value
                for value in getattr(transit_view_catalog, "facility_groups", ())
            }
            for item in (visible_pois(
                    transit_view_catalog, transit_visibility_cfg,
                    visibility_snapshot=visibility_snapshot, include_hidden_icons=True) if rebuild_transit else ()):
                selected_name = names.poi(item, transit_group_by_id)
                display_name = selected_name.text
                group_name = poi_group_for(item)
                # 源保留完整交通目录；各设施的展示距离由预览器按缩放应用，避免全城视图过密。
                transit_min_zoom = max(
                    8., log2(max(float(item.min_zoom), 1e-6)
                             * 4096 / 17280 * 156543.03392804097))
                group = transit_group_by_id.get(str(getattr(item, "group_id", "") or ""))
                transit_view_pois.append(_feature(
                    f"transit-view-poi:{item.id}",
                    {"type": "Point", "coordinates": world_to_geo(
                        item.anchor.x, item.anchor.z)},
                    poiId=str(item.id), sourceId=item.source.id, sourceKind=item.source.kind,
                    category=item.category, kind=item.kind,
                    servingLineIds=list(item.serving_line_ids), lineRelated=item.source.kind == "stop" or bool(item.serving_line_ids),
                    poiGroup=group_name, visibilityGroup=poi_visibility_group_for(item),
                    visibilityGroups=transit_visibility_dependencies[str(item.id)],
                    iconKey=item.icon_key, name=display_name,
                    semanticLevel=str(getattr(item, "semantic_level", "BUILDING")),
                    groupId=str(getattr(item, "group_id", "") or ""),
                    parentPoiId=str(getattr(item, "parent_poi_id", "") or ""),
                    areaId=(getattr(item, "area_id", None)
                            if getattr(item, "area_id", None) is not None
                            else (None if group is None else group.source_zone_id)),
                    groupMemberCount=(0 if group is None
                                      else len(group.member_building_ids)),
                    groupRootCount=(0 if group is None
                                    else len(group.root_building_ids)),
                    drawName=bool(item.draw_name or selected_name.source == "category"),
                    priority=max(1000, int(item.priority)),
                    transitPriority=int(item.priority),
                    minZoom=transit_min_zoom,
                    owner="transit", nameSource=selected_name.source,
                    iconStatus=("orphan" if item.kind not in transit_view_kinds
                                else "pending"),
                    geometryRole="poi", **_poi_stop_members(item)))
            icon_colors, hidden_icon_keys = _compile_poi_atlas(
                root, {**cfg, "_poi_mapping_override": options["style"].get("_poi_mapping_override")}, {p["properties"]["iconKey"] for p in (
                    pois + transit_view_pois)},
                diagnostics=icon_diagnostics,
            )
            suppressed = set(icon_diagnostics["hidden"])
            pois = [p for p in pois if p["properties"]["iconKey"] not in suppressed]
            transit_view_pois = [p for p in transit_view_pois if p["properties"]["iconKey"] not in suppressed]
            station_buildings = {building.id for building in session.document.buildings
                                 if str(building.role) == "TRANSIT_STATION"}
            for feature in pois + transit_view_pois:
                props = feature["properties"]
                # POI 独立携带游戏译名，离线裁剪或关闭建筑图层后仍可搜索分类。
                if props["sourceKind"] == "building":
                    building_id = int(props["sourceId"])
                    building = building_names.buildings[building_id]
                    props.update(categoryId=building.category_id,
                                 categoryName=building.category_name,
                                 categoryLocale=building.category_locale)
                    if building_id in station_buildings:
                        props["stationBuilding"] = True
                if props.get("iconStatus") == "orphan":
                    icon_diagnostics["orphan"].append(props["poiId"])
                else:
                    props["iconStatus"] = (
                        "empty" if props["iconKey"] in icon_diagnostics["empty"] else
                        "missing" if props["iconKey"] in icon_diagnostics["missing"]
                        else ("hidden" if props["iconKey"] in hidden_icon_keys else "visible")
                    )
            for key in icon_diagnostics:
                icon_diagnostics[key] = sorted(
                    set(str(value) for value in icon_diagnostics[key]))
            options["poiIconDiagnostics"] = icon_diagnostics
            if rebuild_pois:
                _apply_poi_density(pois, cfg)
            if rebuild_transit:
                _apply_poi_density(transit_view_pois, {
                    "active_profile": transit_view_params.active_profile,
                    "merge_overrides": cfg.get("merge_overrides", {}),
                })
            for feature in pois + transit_view_pois:
                if feature["properties"].get("owner") == "transit":
                    feature["properties"]["priority"] = max(
                        1000, int(feature["properties"].get("priority", 0)))
                feature["properties"]["labelColor"] = icon_colors.get(
                    feature["properties"]["iconKey"], "#505564")
            if rebuild_pois:
                index = GrowthIndex.for_session(session)
                if index.available:
                    for feature in pois:
                        p = feature["properties"]
                        feature["growthStart"] = index.poi_stage(p["sourceKind"], p["sourceId"])
                if options.get("growthStage", 100) < 100:
                    pois = _visible_growth_features(pois, options["growthStage"])
                _write_geojson(root, "pois", pois, revision, sources)
            if rebuild_transit:
                _write_geojson(
                    root, "transitViewPois", transit_view_pois, revision, sources)

        if "labels" in options["changed"]:
            start_domain("labels", "文字标注")
            # 通用标注只保留道路和行政区，功能区名称由 POI 负责。
            generic_label_types = {"DISTRICT_NAME"}
            background_labels = {("DISTRICT_NAME", item.id)
                                 for item in document.districts if item.is_background}
            labels = []
            label_keys: set[tuple[str, str]] = set()
            for item in getattr(document.derived, "labels", ()):
                if item.position.kind != "POINT" or item.position.x is None:
                    continue
                label_type = _enum_text(item.type).upper()
                if (label_type, item.ref_id) in background_labels:
                    continue
                source_type = _enum_text(item.source).upper()
                if label_type not in generic_label_types:
                    continue
                scope = "district"
                labels.append(_feature(
                    f"label:{item.id}", {"type": "Point", "coordinates": world_to_geo(
                        item.position.x, item.position.z)}, text=item.text,
                    labelType="district", priority=int(item.priority),
                    labelScope=scope, nameSource=source_type.lower(),
                    geometryRole="label"))
                label_keys.add((scope, item.text))
            for item in document.districts:
                if item.is_background:
                    continue
                point = item.position
                if point is None or not item.name.text:
                    continue
                if str(item.kind) == "PARK_ZONE":
                    continue
                scope = "district"
                key = (scope, item.name.text)
                if key not in label_keys:
                    labels.append(_feature(
                        f"label:district:{item.id}", {"type": "Point",
                        "coordinates": world_to_geo(point.x, point.z)},
                        text=item.name.text, labelType="district", priority=90,
                        labelScope=scope,
                        geometryRole="label"))
                    label_keys.add(key)
            from .labeling.road_paths import street_chains
            road_ids = {item.id for item in document.networks if item.is_road}
            if options.get("growthStage", 100) < 100:
                labels = _visible_growth_features(_growth_street_features(session), options["growthStage"])
            else:
                labels.extend(_street_label_features(street_chains(session._legacy_view(), road_ids=road_ids)))
            _write_geojson(root, "labels", labels, revision, sources)

        if "proceduralObjects" in options["changed"]:
            start_domain("proceduralObjects", "程序化物体")
            objects = []
            for item in document.procedural_objects:
                angle = float(item.rotation_y)
                cx, cz = item.center_x, item.center_z
                ex, ez = item.extent_x, item.extent_z
                ring = []
                for dx, dz in ((-ex, -ez), (ex, -ez), (ex, ez), (-ex, ez), (-ex, -ez)):
                    x = cx + dx*cos(angle) + dz*sin(angle)
                    z = cz - dx*sin(angle) + dz*cos(angle)
                    ring.append(world_to_geo(x, z))
                objects.append(_feature(
                    f"po:{item.id}", {"type": "Polygon", "coordinates": [ring]},
                    objectId=int(item.id), name=item.prefab_name,
                    geometryRole="procedural-object"))
            _write_geojson(root, "proceduralObjects", objects, revision, sources)
        return terrain_corners


class _PreviewHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    # 重建画布会同时请求多个场景资源；默认的 5 个待接受连接会在 Windows 上拒绝突发请求。
    request_queue_size = 64

    def __init__(self, address, owner):
        self.owner = owner
        super().__init__(address, _PreviewRequestHandler)


class _PreviewRequestHandler(BaseHTTPRequestHandler):
    server_version = "CSLPreview/1"

    def do_GET(self) -> None:  # noqa: N802
        """仅在本地资源服务中返回当前场景及预览器资源。"""
        owner = self.server.owner
        parts = [unquote(item) for item in urlsplit(self.path).path.split("/")
                 if item]
        if not parts or parts[0] != owner.token:
            self.send_error(404)
            return
        if len(parts) == 1:
            parts.extend(("viewer", "index.html"))
        if len(parts) == 3 and parts[1] == "growth":
            asset = owner.growth_replay.asset(parts[2])
            if asset is None:
                self.send_error(404)
                return
            body, mime, encoding = asset
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if encoding:
                self.send_header("Content-Encoding", encoding)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            return
        if parts[1] == "viewer":
            relative = parts[2:] or ["index.html"]
            root = owner.viewer_dir
        elif parts[1] == "scene":
            relative = parts[3:] or ["manifest.json"]
            with owner._lock:
                bundle = owner._bundles.get(parts[2]) if len(parts) > 2 else None
                root = bundle.root if bundle is not None else None
                if bundle is not None and relative in (["traffic.geojson"], ["preview3d.json"]):
                    bundle.retain()
        else:
            root = None
            relative = []
        if root is None:
            self.send_error(404)
            return
        if parts[1] == "scene" and relative == ["traffic.geojson"]:
            try:
                body = bundle.traffic_path().read_bytes()
            except Exception:
                LOGGER.exception("生成交通状态图层失败")
                self.send_error(500, "Traffic source generation failed")
                return
            finally:
                bundle.release()
            self.send_response(200)
            self.send_header("Content-Type", "application/geo+json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if parts[1] == "scene" and relative in (["navigation.json"], ["preview3d.json"]):
            if relative == ["preview3d.json"]:
                try:
                    body = bundle.preview3d_payload()
                except ValueError:
                    LOGGER.exception("生成三维预览资源失败")
                    return self.send_error(500, "3D preview generation failed")
                finally:
                    bundle.release()
                if body is None:
                    return self.send_error(404)
            else:
                payload = bundle.navigation_payload()
                if payload is None:
                    self.send_error(404)
                    return
                body = _json_bytes(payload)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:
                pass  # 切换文档时 Viewer 会取消未完成的请求。
            return
        try:
            target = (Path(root) / Path(*relative)).resolve()
            target.relative_to(Path(root).resolve())
        except (OSError, ValueError):
            self.send_error(404)
            return
        if not target.is_file():
            self.send_error(404)
            return
        digest = hashlib.sha256()
        with target.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        etag = '"' + digest.hexdigest()[:24] + '"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.end_headers()
            return
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix in (".json", ".geojson"):
            mime = "application/geo+json; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(target.stat().st_size))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-store" if target.name == "manifest.json"
                         else "private, max-age=31536000, immutable")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            with target.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # 换图后客户端可能取消尚未完成的资源请求。
            return

    def log_message(self, _format: str, *_args) -> None:
        return


class PreviewSceneServer:
    """在本地回环地址提供预览器资源和当前不可变场景包。"""

    def __init__(self, viewer_dir: str | os.PathLike[str]):
        from .growth_replay import GrowthReplay
        self.growth_replay = GrowthReplay()
        self.viewer_dir = Path(viewer_dir).resolve()
        self.token = secrets.token_urlsafe(24)
        self._bundle: PreviewSceneBundle | None = None
        self._server: _PreviewHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._bundles: dict[str, PreviewSceneBundle] = {}

    @property
    def base_url(self) -> str:
        if self._server is None:
            raise RuntimeError("preview scene server is not running")
        return f"http://127.0.0.1:{self._server.server_address[1]}/{self.token}"

    @property
    def viewer_url(self) -> str:
        return self.base_url + "/viewer/index.html"

    @property
    def manifest_url(self) -> str:
        with self._lock:
            if self._bundle is None:
                raise RuntimeError("No preview scene")
            return self.base_url + "/scene/" + self._bundle.root.name + "/manifest.json"

    def start(self) -> str:
        if not (self.viewer_dir / "index.html").is_file():
            raise FileNotFoundError(
                f"Viewer 构建产物不存在：{self.viewer_dir}；请先运行 "
                "python tools/renderer/build_preview_viewer.py")
        if self._server is None:
            self._server = _PreviewHTTPServer(("127.0.0.1", 0), self)
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                name="preview-scene-http", daemon=True,
            )
            self._thread.start()
        return self.viewer_url

    def replace_bundle(self, bundle: PreviewSceneBundle) -> None:
        with self._lock:
            self._bundle = bundle
            # 当前预览器确认展示后才清理旧版本。
            self._bundles[bundle.root.name] = bundle

    def acknowledge_bundle(self, name: str) -> bool:
        with self._lock:
            if self._bundle is None or name != self._bundle.root.name:
                return False
            retired = [bundle for key, bundle in self._bundles.items() if key != name]
            self._bundles = {name: self._bundle}
        for bundle in retired:
            bundle.close()
        return True


    def clear_bundles(self) -> None:
        self.growth_replay.reset()
        with self._lock:
            self._bundle = None
            retired = list(self._bundles.values())
            self._bundles.clear()
        for bundle in retired:
            bundle.close()

    def close(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.shutdown()
            server.server_close()
        self.clear_bundles()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
