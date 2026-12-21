"""把主题和视图选项转换为 Viewer 绘制参数。"""
from __future__ import annotations

import base64
import hashlib
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any

from . import pixel_sizes
from .building_categories import category_palette
from .road_hierarchy import RoadLevel, road_style_config
from .style import Style, style_scalar


def road_theme(style: Any) -> dict:
    data = getattr(style, 'data', style)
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


@lru_cache(maxsize=1)
def _interchange_icon() -> str:
    from .transit_station_symbols import interchange_master
    output = BytesIO()
    interchange_master().save(output, format='PNG')
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def _transit_label_style(data: dict) -> dict:
    """公共交通标签与导出共用主题中已解析的像素尺寸。"""
    transport = data.get("transports") or data.get("transport") or {}
    # ``transit_view`` 与 ``label`` 都是 transports 段的子键（导出侧 cfg 即该段）；
    # 兼容主题把 ``transit_view`` 放在顶层的写法。
    view = transport.get("transit_view") or data.get("transit_view") or {}
    label = transport.get("label") or {}

    size = style_scalar(view.get("label_size"), 15.0)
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


def _label_stroke(section: Any) -> dict:
    if not isinstance(section, dict) or not section.get("stroke"):
        return {"color": "#FFFFFF", "width": 0.0, "blur": 0.0}
    return {
        "color": str(section.get("stroke")),
        "width": style_scalar(section.get("stroke_width"), 1.0),
        "blur": max(0.0, style_scalar(section.get("stroke_blur"), 0.0)),
    }


def preview_theme(style: Any, options: dict[str, Any] | None = None) -> dict:
    """返回中央预览器使用的全部轻量绘制参数。"""
    data = Style(getattr(style, "data", style) or {}).data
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
    labels = labels if isinstance(labels, dict) else {}
    label_default = labels.get("road", labels)
    label_sections = {key: labels.get(key, {}) for key in ("district", "road", "building", "stop")}
    strokes = {key: _label_stroke(section) for key, section in label_sections.items()}
    railway = data.get("railway", {})
    poi = data.get("poi_icons", data.get("poi", {}))
    snapshot = poi.get("visibility_snapshot") if isinstance(poi, dict) else None
    if snapshot and isinstance(snapshot, dict) and poi.get("active_profile"):
        # 地图符号开关会替换整个通道，保留任务快照不变。
        poi_visibility = snapshot.copy()
    else:
        from .poi_profiles import default_poi_visibility
        poi_visibility = default_poi_visibility()
        if isinstance(snapshot, dict):
            for channel, groups in poi_visibility.items():
                groups.update(snapshot.get(channel, {}))
    po = data.get("procedural_objects", {})
    elevation_colors = data.get("terrain", {}).get("elevation_colors") or []
    built_area = data.get("built_area", {})
    from .poi_color import poi_contrast, poi_tint_base
    from .theme_contract import building_inner_lighten
    station = transport["station"]
    line_label = transport.get("label", {})
    watermark = data.get("watermark", {})
    water = data.get("water", {})
    poi_width = float(poi.get("name_stroke_width", 0))
    label_sizes = {key: section.get("size", 12.0) for key, section in label_sections.items()}
    label_sizes["poi"] = poi.get("name_size", 12)
    from .layers.traffic_layer import resolve_traffic_style
    from .layers.railway_layer import resolve_railway_style
    traffic = resolve_traffic_style(data.get("traffic", {}))
    return {
        "road": road_theme(data),
        "terrain": {
            "darkOverlays": data.get("canvas", {}).get("dark_overlays", False),
            "color": (elevation_colors[0].get("color") if elevation_colors else
                      data.get("canvas", {}).get("background", "#F6F7F9")),
            "opacity": 1.0,
            "forest": data.get("forest", {}).get("color", "#B8DCA0"),
        },
        "water": {"fill": water.get("color", "#80D4FE"),
                  "border": water.get("border", "#60C0E8"),
                  "width": style_scalar(
                      water.get("border_width"), 1.0)},
        "building": {
            "fill": buildings.get("default", "#D8D2C6"),
            "border": buildings.get("border", "#B9B2A5"),
            "width": style_scalar(buildings.get("border_width"), 1.0),
            "colorMode": str(buildings.get("color_mode", "poi")),
            "poiTintMix": 1 - poi_contrast(buildings),
            "poiTintBase": poi_tint_base(data),
            "innerLighten": building_inner_lighten(buildings),
            "categoryColors": category_palette(buildings),
        },
        "poiVisibility": poi_visibility,
        "built_area": {
            "fill": built_area.get("color", "#F1F0EB"),
            "opacity": float(built_area.get("opacity", 1)),
            "includeParks": bool(built_area.get("include_parks")),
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
                    "width": style_scalar(transport.get("width"), 3.0),
                    "typeWidths": {str(kind).lower(): style_scalar(
                        cfg.get("width", transport.get("width")), 3.0)
                        for kind, cfg in transport.get("types", {}).items()
                        if isinstance(cfg, dict)},
                    "sizeContract": pixel_sizes.CONTRACT,
                    "stationSize": station["diameter"],
                    "stationBorder": station["border_width"],
                    "stationFill": station.get("fill", "#FFFFFF"),
                    "stationOutline": station.get("outline", "#3A3F4A"),
                    "label": {
                        "enabled": bool(line_label.get("enabled", True)),
                        "size": style_scalar(line_label.get("size"), 12.0),
                        "repeatInterval": style_scalar(line_label.get("repeat_interval"), 600.0),
                        "maxPerLine": int(line_label.get("max_per_line", 4) or 4),
                        "background": str(line_label.get("bg") or "#FFFFFF"),
                        "border": str(line_label.get("border") or "#D4D9E0"),
                    },
                    "labelStyle": _transit_label_style(data)},
        "district": {"border": district.get("border", "#A6A6AD"),
                     "width": style_scalar(district.get("border_width"), 1.0),
                     "fill": district_colors[0],
                     "fillColors": district_colors,
                     "opacity": float(district.get("fill_alpha", 90)) / 255.0},
        "zone": {"border": zone.get("border", "#A89880"),
                 "width": style_scalar(zone.get("border_width"), 1.0),
                 "fill": zone.get("fill",
                     zone.get("colors", {}).get("default", "#C8C8C8")),
                 "opacity": float(zone.get("fill_alpha", 90)) / 255.0},
        "poi": {"size": style_scalar(poi.get("icon_size", poi.get("size")), 18.0),
                "overlapAvoidance": (poi.get("active_profile") or {}).get("overlap_avoidance", True),
                "transitOverlapAvoidance": (poi.get("transit_profile") or poi.get("active_profile") or {}).get("overlap_avoidance", True)},
        "baseText": data.get("labels", {}),
        "label": {"color": label_default.get("color", "#39424C"),
                  "size": style_scalar(label_default.get("size"), 12.0),
                  "metrics": {
                      "sizes": label_sizes,
                      "strokeWidths": {key: section.get("stroke_width", 0)
                                       for key, section in label_sections.items()},
                      "strokeBlurs": {key: section.get("stroke_blur", 0)
                                      for key, section in label_sections.items()},
                      "poiStrokeWidth": poi_width,
                      "station": (station.get("names") or {}),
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
                  "sizes": {k: style_scalar(v, 12.0) for k, v in label_sizes.items()},
                  "fonts": {**{
                      key: str(section.get("font") or "").strip()
                      for key, section in label_sections.items()
                  }, "poi": str(poi.get("font") or "").strip()},
                  "colors": {**{
                      key: section.get("color", label_default.get(
                          "color", "#39424C"))
                      for key, section in label_sections.items()
                  }, **({"poi": poi["name_color"]} if "name_color" in poi else {})},
                  "halo": bool(label_default.get("stroke", True)),
                  "halos": {**{key: stroke["width"] > 0 for key, stroke in strokes.items()},
                            "poi": bool(poi.get("name_stroke", "#FFFFFF")) and poi_width > 0},
                  "strokes": {**strokes, "poi": {
                      "color": str(poi.get("name_stroke", "#FFFFFF") or "#FFFFFF"),
                      "width": poi_width,
                  }}},
        "procedural_objects": {
            "fill": po.get("color", po.get("colors", {}).get("unknown", "#D8D2C6")),
            "border": po.get("border", "#8E877C")},
        "watermark": {
            "color": watermark.get("city_color"),
            "text": watermark.get(
                "text", watermark.get("mod_name", "CSLModernMap")),
            "position": ("bl" if watermark.get(
                "position", "right_bottom") in ("bl", "left_bottom") else "br"),
            "opacity": float(watermark.get("opacity", .4)),
        },
    }


def _preview_font_inputs(style):
    from .fonts import custom_font_path

    data = getattr(style, "data", style) or {}
    labels = data.get("labels", data.get("label", {}))
    result = {}
    for kind in ("road", "district"):
        cfg = labels.get(kind, {})
        family = str(cfg.get("font") or "").strip()
        bold = bool(cfg.get("bold", False))
        path = custom_font_path(family, bold) if family else None
        if path:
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
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()[:24]
            filename = f"label-font-{digest}.{'otf' if path.suffix.lower() == '.otf' else 'ttf'}"
            target = root / filename
            if path.suffix.lower() in {".ttc", ".otc"}:
                from fontTools.ttLib import TTFont

                with TTFont(BytesIO(raw), fontNumber=0) as font:
                    font.save(target)
            else:
                target.write_bytes(raw)
            files[path] = (filename, digest)
        filename, digest = files[path]
        weight = "Bold" if entry["bold"] else "Regular"
        assets[kind] = {"family": f"CSLPreview-{digest}-{weight}", "url": filename}
    return assets
