"""功能区外观字段的路径、控件单位和视图开关。"""
from copy import deepcopy

from ..ribbon_schema import FIELDS, LABEL_KINDS
from ..road_hierarchy import RoadLevel, STYLE_ATTRIBUTES, road_style_owner
from ..terrain import resolve_terrain_config
from ..view_settings import station_merge_options


_MAP_STATION_FIELDS = {"transport.merge": "merge_enabled", "transport.distance": "merge_range"}
POI_STYLE_APPEARANCES = {"modern": "light", "modern-dark": "dark", "line": "line"}
_POI_STYLE_BY_APPEARANCE = {appearance: style for style, appearance in POI_STYLE_APPEARANCES.items()}

# 主题编辑器也按这些路径反查字段。
STYLE_FIELD_PATHS = {
    "terrain.mode": ("terrain", "mode"),
    "terrain.shade": ("terrain", "hillshade", "intensity"),
    "terrain.sun": ("terrain", "hillshade", "azimuth"),
    "satellite.quality": ("satellite", "quality"),
    "satellite.preset": ("satellite", "preset"),
    "satellite.intensity": ("satellite", "intensity"),
    "terrain.color": ("terrain", "elevation_colors", "0", "color"),
    "terrain.forest": ("forest", "color"),
    "forest.coverage": ("forest", "coverage"),
    "water.color": ("water", "color"),
    "water.border": ("water", "border"),
    "water.width": ("water", "border_width"),
    "road.tunnel": ("roads", "tunnel", "enabled"),
    "road.bridge": ("roads", "bridge", "enabled"),
    "building.color_mode": ("buildings", "color_mode"),
    "building.default": ("buildings", "default"),
    "building.poi_tint.contrast": ("buildings", "poi_tint", "contrast"),
    "building.border": ("buildings", "border"),
    "built_area.color": ("built_area", "color"),
    "built_area.smooth": ("built_area", "smooth_blur"),
    "railway.color": ("railway", "line"),
    "railway.width": ("railway", "width"),
    "railway.sleepers": ("railway", "sleepers"),
    "traffic.free": ("traffic", "free"),
    "traffic.slow": ("traffic", "slow"),
    "traffic.busy": ("traffic", "busy"),
    "transport.width": ("transports", "width"),
    "transport.stations": ("transports", "station", "enabled"),
    "transport.diameter": ("transports", "station", "diameter"),
    "transport.station_name_size": ("transports", "station", "names", "size"),
    "transport.station_names": ("transports", "station", "names", "enabled"),
    "transport.mask": ("transports", "transit_view", "mask_intensity"),
    "transport.label.enabled": ("transports", "label", "enabled"),
    "transport.label.size": ("transports", "label", "size"),
    "transport.label.interval": ("transports", "label", "repeat_interval"),
    # 普通地图与公共交通图的线路标签字号分别保存。
    "transit_view.label_size": ("transports", "transit_view", "label_size"),
    "poi.size": ("poi_icons", "icon_size"),
    "poi.font": ("poi_icons", "font"),
    "poi.name_size": ("poi_icons", "name_size"),
    "poi.name_stroke": ("poi_icons", "name_stroke"),
    "poi.name_stroke_width": ("poi_icons", "name_stroke_width"),
    **{f"label.font.{kind}": ("labels", kind, "font") for kind in LABEL_KINDS},
    **{f"label.{attr}.{kind}": ("labels", kind, path)
       for kind in LABEL_KINDS
       for attr, path in (("size", "size"), ("color", "color"), ("outline", "stroke"))},
    "watermark.opacity": ("watermark", "opacity"),
    "district.color": ("district", "border"),
    "district.width": ("district", "border_width"),
    "district.opacity": ("district", "fill_alpha"),
    "zone.color": ("zone", "border"),
    "zone.opacity": ("zone", "fill_alpha"),
    "land_use.opacity": ("land_use", "alpha"),
    "land_use.grid": ("land_use", "enabled"),
    "procedural_objects.color": ("procedural_objects", "border"),
    "procedural_objects.border": ("procedural_objects", "border_width"),
    **{f"label.{attr}.{kind}": ("labels", kind, path)
       for kind in LABEL_KINDS
       for attr, path in (("stroke_width", "stroke_width"), ("stroke_color", "stroke"))},
}

_ROAD_LEVEL_ENUM = {level.value: level for level in RoadLevel}
_ROAD_FIELDS = {f"road.level.{level}.{attr}": (level, attr)
                for level in _ROAD_LEVEL_ENUM for attr in STYLE_ATTRIBUTES}
_WATERMARK_POS = {"br": "right_bottom", "bl": "left_bottom"}
_WATERMARK_KEYS = {value: key for key, value in _WATERMARK_POS.items()}
_ALPHA255_STYLE_FIELDS = {"district.opacity", "zone.opacity", "land_use.opacity"}
_PERCENT_STYLE_FIELDS = _ALPHA255_STYLE_FIELDS | {"terrain.shade", "building.poi_tint.contrast", "watermark.opacity"}
_TERRAIN_OPTIONS = {"terrain.mode", "terrain.shade", "terrain.sun"}


def road_level_style_key(roads: dict, level_key: str, attr=None) -> str:
    return road_style_owner(roads, _ROAD_LEVEL_ENUM[level_key], "ground", attr)


def road_level_read(roads: dict, level_key: str, attr: str, default=None):
    return roads.get(road_level_style_key(roads, level_key, attr), {}).get(attr, default)


def _write_road_level(data, level, attr, value):
    if attr in ("line_width", "footprint_scale", "border_width"):
        from ..pixel_sizes import number
        value = number(value, f"roads.{level}.{attr}", positive=attr != "border_width")
    roads = data.setdefault("roads", {})
    section = road_level_style_key(roads, level, attr)
    roads.setdefault(section, {})[attr] = value


def _write_value(data, key, path, value):
    node = data
    for step in path[:-1]:
        node = node.setdefault(step, {})
    if key in _PERCENT_STYLE_FIELDS:
        try:
            value = max(0.0, min(100.0, float(value))) / 100.0
        except (TypeError, ValueError):
            return
        if key in _ALPHA255_STYLE_FIELDS:
            value = round(value * 255.0)
    node[path[-1]] = value


def _read_value(data, key, default):
    path = STYLE_FIELD_PATHS.get(key)
    if path is None:
        return default
    node = data
    for step in path:
        if not isinstance(node, dict) or step not in node:
            return default
        node = node[step]
    if key in _PERCENT_STYLE_FIELDS:
        try:
            value = float(node)
        except (TypeError, ValueError):
            return default
        if key in _ALPHA255_STYLE_FIELDS:
            value /= 255.0
        return value * 100.0
    return deepcopy(node)


def _width_enabled(value):
    return float(value) > 0


def _style_value(data, key, default):
    if key in _TERRAIN_OPTIONS or key == "terrain.color":
        terrain = data.get("terrain", {})
        if key == "terrain.mode":
            return resolve_terrain_config(terrain)["mode"]
        if key == "terrain.shade":
            return float(terrain.get("hillshade", {}).get("intensity", .3)) * 100
        if key == "terrain.sun":
            return float(terrain.get("hillshade", {}).get("azimuth", 315))
        colors = terrain.get("elevation_colors", [])
        return min(colors, key=lambda stop: stop["threshold"])["color"] if colors else default
    if key == "watermark.position":
        return _WATERMARK_KEYS.get(data.get("watermark", {}).get("position"), default)
    if key == "procedural_objects.border":
        return _width_enabled(data.get("procedural_objects", {}).get("border_width", 0))
    if key.startswith("label.outline."):
        kind = key.rsplit(".", 1)[-1]
        return _width_enabled(data.get("labels", {}).get(kind, {}).get("stroke_width", 0))
    if key == "poi.set":
        return _POI_STYLE_BY_APPEARANCE.get(data.get("poi_icons", {}).get("appearance"), "modern")
    if key in _ROAD_FIELDS:
        level, attr = _ROAD_FIELDS[key]
        return road_level_read(data.get("roads") or {}, level, attr, default)
    return _read_value(data, key, default)


def transport_width_value(backend, default=3, style_data=None) -> float:
    data = backend.current_style_data() if style_data is None else style_data
    try:
        return float(data.get("transports", {}).get("width", default))
    except (TypeError, ValueError):
        return float(default)


def field_value(backend, field_key: str, default=None, *, style_data=None):
    if field_key == "transport.stations":
        saved = backend._saved_map_transit_options()
        if "stations" in saved:
            return saved["stations"]
        default = FIELDS[field_key].default
    if field_key in _MAP_STATION_FIELDS:
        options = station_merge_options(backend._saved_map_transit_options())
        return options[_MAP_STATION_FIELDS[field_key]]
    if field_key in _VIEW_ATTRIBUTES:
        return getattr(backend, _VIEW_ATTRIBUTES[field_key])
    data = backend.current_style_data() if style_data is None else style_data
    if field_key == "transport.width":
        return transport_width_value(backend, default, data)
    return _style_value(data, field_key, default)


def theme_default_field_value(backend, field_key: str, default=None, *, style_data=None):
    if field_key in _MAP_STATION_FIELDS:
        return station_merge_options({})[_MAP_STATION_FIELDS[field_key]]
    data = backend.theme_reset_defaults() if style_data is None else style_data
    if field_key in _TERRAIN_OPTIONS or field_key in ("terrain.color", "poi.set"):
        return backend.field_value(field_key, default, style_data=data)
    if field_key == "transport.width":
        return data.get("transports", {}).get("width", default)
    if field_key.startswith("road.level.") and field_key not in _ROAD_FIELDS:
        _, _, level, attr = field_key.split(".", 3)
        return road_level_read(data.get("roads") or {}, level, attr, default)
    return _style_value(data, field_key, default)


def apply_style_override(backend, field_key: str, value) -> None:
    if backend.is_view_field(field_key):
        backend.apply_view_field(field_key, value)
        return
    data = backend.current_style_data()
    backend.edit_style_field(data, field_key, value)
    backend.commit_current_theme(data)


def is_view_field(backend, key):
    # 线路设置已有普通地图覆盖时，侧栏和文字图标窗口也编辑该覆盖。
    if key == "transport.stations":
        return "stations" in backend._saved_map_transit_options()
    return key in _VIEW_ATTRIBUTES or key in _MAP_STATION_FIELDS


def apply_view_field(backend, key, value):
    current = backend.field_value(key)
    if current == value:
        return
    if key == "transport.stations" or key in _MAP_STATION_FIELDS:
        from ..transit_ui_schema import validate_option
        option = _MAP_STATION_FIELDS.get(key, "stations")
        backend.set_map_transit_option(option, validate_option({option: current}, option, value))
        return
    if key == "road.accurate_intersections":
        if type(value) is not bool:
            raise ValueError("accurate intersections must be a boolean")
        backend.accurate_intersections = value
        backend.invalidate_preview_compile()
    else:
        setattr(backend, _VIEW_ATTRIBUTES[key], str(value) if key == "watermark.text" else bool(value))
    backend._schedule_settings_save()


def edit_style_field(backend, data: dict, field_key: str, value, *, default=None) -> None:
    """按控件单位更新未提交的主题副本。"""
    key = str(field_key or "").strip()
    if not key:
        return
    if key == "forest.coverage":
        from ..theme_contract import validate_forest
        validate_forest({"coverage": value})
    if key in {"satellite.quality", "satellite.preset", "satellite.intensity"}:
        from ..satellite_filter import image_key
        image_key({"satellite": {**data.get("satellite", {}), key.split(".")[1]: value}})
    if key in STYLE_FIELD_PATHS and STYLE_FIELD_PATHS[key][-1] == "font":
        from ..fonts import FontPicker
        value = FontPicker().select(value)
    current = backend.field_value(key, default, style_data=data)
    if current == value:
        return
    if isinstance(current, str) and isinstance(value, str) and current.startswith("#") and value.startswith("#"):
        from ..style import hex_to_rgba
        if hex_to_rgba(current) == hex_to_rgba(value):
            return
    if key in _ROAD_FIELDS:
        _write_road_level(data, *_ROAD_FIELDS[key], value)
    elif key.startswith("label.outline.") and key in STYLE_FIELD_PATHS:
        # 文字描边以宽度表示，开启时保留已有宽度。
        kind = STYLE_FIELD_PATHS[key][1]
        section = data.setdefault("labels", {}).setdefault(kind, {})
        section["stroke_width"] = (section.get("stroke_width") or 2) if value else 0
    elif handler := STYLE_FIELD_HANDLERS.get(key):
        handler(backend, data, value)
    elif key in _TERRAIN_OPTIONS:
        data["terrain"] = resolve_terrain_config(data.get("terrain", {}), {key.split(".")[1]: value})
    elif key == "terrain.color":
        terrain = data.setdefault("terrain", {})
        colors = terrain.setdefault("elevation_colors", [{"threshold": 0, "color": value}])
        if colors:
            min(colors, key=lambda stop: stop["threshold"])["color"] = value
    else:
        path = STYLE_FIELD_PATHS.get(key)
        if path is None:
            raise ValueError(f"Unknown style field: {key}")
        _write_value(data, key, path, value)


_VIEW_ATTRIBUTES = {
    "road.names": "road_names",
    "road.accurate_intersections": "accurate_intersections",
    "label.roads": "road_names",
    "label.districts": "district_names",
    "poi.game_names": "poi_game_names",
    "road.game_names": "road_game_names",
    "watermark.text": "watermark_text",
    "transport.names": "transport_names",
}


def _procedural_border(backend, data, value):
    section = data.setdefault("procedural_objects", {})
    if not value:
        section["border_width"] = 0
    elif not _width_enabled(section.get("border_width", 0)):
        width = backend.theme_reset_defaults().get("procedural_objects", {}).get("border_width", 0.2)
        section["border_width"] = deepcopy(width) if _width_enabled(width) else 0.2


def _poi_set(backend, data, value):
    data.setdefault("poi_icons", {}).update(icons_dir="cn_icons", appearance=POI_STYLE_APPEARANCES[value])


def _watermark_position(backend, data, value):
    data.setdefault("watermark", {})["position"] = _WATERMARK_POS.get(str(value), str(value))


def _transport_width(backend, data, value):
    from ..pixel_sizes import number
    data.setdefault("transports", {})["width"] = number(value, "transports.width")


STYLE_FIELD_HANDLERS = {
    "procedural_objects.border": _procedural_border,
    "poi.set": _poi_set,
    "watermark.position": _watermark_position,
    "transport.width": _transport_width,
}
