"""预览编译、制图和网页导出使用相同的外观及数据源选项。"""
from copy import deepcopy

from ..map_extent import document_city_bounds
from ..preview_scene import preview_theme, prepare_source_signatures
from ..terrain import terrain_ui_state
from ..transit import TYPE_REGISTRY


def theme(backend, style, options, map_symbols):
    result = preview_theme(style, options)
    use_map = backend._preview_map_transport if map_symbols is None else map_symbols
    if use_map:
        text_only = backend.apply_map_symbol_visibility(result["poiVisibility"])
        if backend.split_map_symbols:
            result["poiVisibility"]["textOnly"] = text_only
            result["label"]["visibility"]["zone"] = backend.map_symbol_visibility()["poi_text"]
    if text := backend.watermark_text.strip():
        result["watermark"]["text"] = text
    return result


def style(backend, style_data=None, *, profiles=None, visibility=None):
    data = deepcopy(style_data or backend.current_style_data())
    data.setdefault("roads", {}).update(accurate_intersections=backend.accurate_intersections,
                                         use_game_names=backend.road_game_names)
    icons = data.setdefault("poi_icons", {})
    for view, key, target in (("normal", "active_profile", "preview"),
                              ("transit", "transit_profile", "transit_preview")):
        profile = profiles[view] if profiles else backend.get_poi_profile(target)
        icons[key] = {**deepcopy(profile), "view": view, "target": "preview"}
    icons.update(facility_selection=deepcopy(backend.facility_poi_overrides),
                 visibility_snapshot=backend.poi_visibility_snapshot() if visibility is None else deepcopy(visibility),
                 use_game_names=backend.poi_game_names, hidden_categories=sorted(backend.poi_hidden_categories),
                 show_decorative_pois=backend.show_decorative_pois, show_name=True,
                 name_filters={"player": True, "important": True})
    # 名称和所有交通方式保留在同一场景，Viewer 直接切换可见性。
    for owner in ("building", "transit"):
        icons.setdefault(owner, {}).update(enabled=True, show_name=True)
    for obsolete in ("visual_merge_enabled", "visual_merge_distance", "grid_size", "max_per_cell"):
        icons.pop(obsolete, None)
    data.setdefault("transports", {})["enabled"] = list(TYPE_REGISTRY)
    data["_poi_mapping_override"] = str(backend.poi_mapping_override)
    built = data.setdefault("built_area", {})
    built.setdefault("contour_upscale", 4)
    built.setdefault("smooth_iters", 6)
    built.setdefault("smooth_blur", 2.0)
    return data


def display_options(backend, data):
    return {
        "terrain": terrain_ui_state(data.get("terrain", {})),
        "road_names": backend.road_names,
        "district_names": backend.district_names,
        "road_player_names": backend.road_player_names,
    }


def source_options(backend, style_data=None, *, transit_options=None, bounds=None, current=None):
    live_map = transit_options is None and backend._preview_map_transport
    if transit_options is None:
        if current is None:
            current = backend.current_style_data()
        transit_options = backend.map_transit_options(style=current) if live_map else backend.transit_options(style=current)
    if style_data is None:
        style_data = current if current is not None else backend.current_style_data()
    kinds = list(TYPE_REGISTRY) if live_map else deepcopy(transit_options.get("types"))
    lines = deepcopy(transit_options.get("line_ids"))
    bundle = backend._preview_bundle
    has_satellite = backend.layer_visibility.get("satellite")
    if not has_satellite and bundle is not None and backend._preview_bundle_session is backend.session:
        has_satellite = bundle.manifest["sources"].get("satellite")
    if not bounds:
        bounds = backend.world_rect() if backend.preview_outside_terrain else document_city_bounds(backend.document)
    return {
        "bounds": bounds,
        "satelliteReady": bool(has_satellite),
        "poi_transit_types": kinds if live_map else list(backend.transit_types),
        "poi_transit_line_ids": deepcopy(backend._map_line_ids),
        "transit_types": kinds,
        "transit_line_ids": lines,
        "transit_view_types": kinds,
        "transit_view_line_ids": deepcopy(lines),
        "transit_color_mode": transit_options["line_color_mode"],
        **display_options(backend, style_data),
        "poi_hidden_categories": sorted(backend.poi_hidden_categories),
        "station_merge_enabled": bool(transit_options["merge_enabled"]),
        "station_merge_range": float(transit_options["merge_range"]),
        "district_ids": None if backend.district_ids is None else sorted(backend.district_ids),
        "park_ids": None if backend.park_ids is None else sorted(backend.park_ids),
    }


def prepare(backend, style_data=None):
    """一次取出当前设置，供重建决策、场景编译和即时回复共用。"""
    current = backend.current_style_data()
    data = current if style_data is None else style_data
    style = backend._preview_style(data)
    options = backend._preview_source_options(data, current=current)
    prepare_source_signatures(style, options)
    return style, options
