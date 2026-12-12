"""功能区外观字段的路径、控件单位和视图开关。"""
from copy import deepcopy

from ..layers.poi_density import POI_DENSITY_PRESETS, poi_density_params
from ..road_hierarchy import RoadLevel, STYLE_ATTRIBUTES, road_style_owner
from ..terrain import resolve_terrain_config
from ..view_settings import station_merge_options


_MAP_STATION_FIELDS = {"transport.merge": "merge_enabled", "transport.distance": "merge_range"}
_LABEL_KINDS = ("road", "district", "building", "park", "stop")

# 主题编辑器也按这些路径反查字段。旧的无类别标签字段指向道路文字。
STYLE_FIELD_PATHS = {
    "terrain.mode": ("terrain", "mode"),
    "terrain.shade": ("terrain", "hillshade", "intensity"),
    "terrain.sun": ("terrain", "hillshade", "azimuth"),
    "satellite.quality": ("satellite", "quality"),
    "satellite.preset": ("satellite", "preset"),
    "satellite.intensity": ("satellite", "intensity"),
    "terrain.color": ("terrain", "elevation_colors", "0", "color"),
    "terrain.forest": ("forest", "color"),
    "water.color": ("water", "color"),
    "water.border": ("water", "border"),
    "water.width": ("water", "border_width"),
    "road.tunnel": ("roads", "tunnel", "enabled"),
    "road.bridge": ("roads", "bridge", "enabled"),
    "building.color_mode": ("buildings", "color_mode"),
    "building.default": ("buildings", "default"),
    "building.poi_tint.contrast": ("buildings", "poi_tint", "contrast"),
    "building.border": ("buildings", "border"),
    "building.shadow": ("buildings", "shadow", "enabled"),
    "built_area.color": ("built_area", "color"),
    "built_area.smooth": ("built_area", "smooth_blur"),
    "railway.color": ("railway", "line"),
    "railway.width": ("railway", "width"),
    "railway.sleepers": ("railway", "sleepers"),
    "traffic.free": ("traffic", "free"),
    "traffic.slow": ("traffic", "slow"),
    "traffic.busy": ("traffic", "busy"),
    "transport.width": ("transports", "width"),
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
    "poi.merge": ("poi_icons", "merge_enabled"),
    "poi.distance": ("poi_icons", "merge_distance"),
    "label.font": ("labels", "road", "font"),
    **{f"label.font.{kind}": ("labels", kind, "font") for kind in _LABEL_KINDS},
    "label.size": ("labels", "road", "size"),
    "label.color": ("labels", "road", "color"),
    "label.outline": ("labels", "road", "stroke"),
    **{f"label.{attr}.{kind}": ("labels", kind, path)
       for kind in _LABEL_KINDS
       for attr, path in (("size", "size"), ("color", "color"), ("outline", "stroke"))},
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
       for kind in _LABEL_KINDS
       for attr, path in (("stroke_width", "stroke_width"), ("stroke_color", "stroke"))},
}

_ROAD_LEVEL_ENUM = {level.value: level for level in RoadLevel}
_ROAD_FIELDS = {f"road.level.{level}.{attr}": (level, attr)
                for level in _ROAD_LEVEL_ENUM for attr in STYLE_ATTRIBUTES}
_WATERMARK_POS = {"br": "right_bottom", "bl": "left_bottom"}
_ALPHA255_STYLE_FIELDS = {"district.opacity", "zone.opacity", "land_use.opacity"}
_PERCENT_STYLE_FIELDS = _ALPHA255_STYLE_FIELDS | {"terrain.shade", "building.poi_tint.contrast", "watermark.opacity"}
_TERRAIN_OPTIONS = {"terrain.mode", "terrain.shade", "terrain.sun"}


def road_level_style_key(roads: dict, level_key: str, attr=None) -> str:
    return road_style_owner(roads, _ROAD_LEVEL_ENUM[level_key], "ground", attr)


def road_level_read(roads: dict, level_key: str, attr: str, default=None):
    return roads.get(road_level_style_key(roads, level_key, attr), {}).get(attr, default)


def _road_level_handler(level, attr):
    def write(backend, data, value):
        if attr in ("line_width", "footprint_scale", "border_width"):
            from ..pixel_sizes import number
            value = number(value, f"roads.{level}.{attr}", positive=attr != "border_width")
        roads = data.setdefault("roads", {})
        section = road_level_style_key(roads, level, attr)
        roads.setdefault(section, {})[attr] = value
    return write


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
    if key == "procedural_objects.border":
        return _width_enabled(data.get("procedural_objects", {}).get("border_width", 0))
    if key == "label.outline" or key.startswith("label.outline."):
        kind = "road" if key == "label.outline" else key.rsplit(".", 1)[-1]
        return _width_enabled(data.get("labels", {}).get(kind, {}).get("stroke_width", 0))
    if key == "poi.set":
        return "modern-dark" if data.get("poi_icons", {}).get("appearance") == "dark" else "modern"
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
    if field_key in _MAP_STATION_FIELDS:
        options = station_merge_options(backend._saved_map_transit_options())
        return options[_MAP_STATION_FIELDS[field_key]]
    if field_key in _VIEW_ATTRIBUTES:
        return getattr(backend, _VIEW_ATTRIBUTES[field_key])
    if field_key == "poi.density":
        return backend.poi_density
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
    return key in VIEW_FIELD_HANDLERS or key in _MAP_STATION_FIELDS


def apply_view_field(backend, key, value):
    if backend.field_value(key) == value:
        return
    if key in _MAP_STATION_FIELDS:
        from ..transit_ui_schema import validate_option
        option = _MAP_STATION_FIELDS[key]
        backend.set_map_transit_option(option, validate_option(station_merge_options({}), option, value))
        return
    VIEW_FIELD_HANDLERS[key](backend, value)
    backend._schedule_settings_save()


def edit_style_field(backend, data: dict, field_key: str, value) -> None:
    """按控件单位更新未提交的主题副本。"""
    key = str(field_key or "").strip()
    if not key:
        return
    if key in {"satellite.quality", "satellite.preset", "satellite.intensity"}:
        from ..satellite_filter import image_key
        image_key({"satellite": {**data.get("satellite", {}), key.split(".")[1]: value}})
    current = backend.field_value(key, style_data=data)
    if current == value:
        return
    if isinstance(current, str) and isinstance(value, str) and current.startswith("#") and value.startswith("#"):
        from ..style import hex_to_rgba
        if hex_to_rgba(current) == hex_to_rgba(value):
            return
    if handler := STYLE_FIELD_HANDLERS.get(key):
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
            section, _, name = key.partition(".")
            path = (section, name)
        _write_value(data, key, path, value)


_VIEW_ATTRIBUTES = {
    "road.names": "road_names",
    "road.accurate_intersections": "accurate_intersections",
    "label.roads": "road_names",
    "label.districts": "district_names",
    "poi.names": "poi_names",
    "poi.game_names": "poi_game_names",
    "road.game_names": "road_game_names",
    "poi.merge": "merge_enabled",
    "poi.distance": "merge_distance",
    "watermark.text": "watermark_text",
    "transport.names": "transport_names",
}


def _switch(attr):
    def write(backend, value):
        setattr(backend, attr, bool(value))
    return write


def _accurate_intersections(backend, value):
    if type(value) is not bool:
        raise ValueError("accurate intersections must be a boolean")
    backend.accurate_intersections = value
    backend.invalidate_preview_compile()


def _poi_distance(backend, value):
    try:
        backend.merge_distance = float(value)
    except (TypeError, ValueError):
        return


def _watermark_text(backend, value):
    backend.watermark_text = str(value)


VIEW_FIELD_HANDLERS = {
    **{key: _switch(attr) for key, attr in _VIEW_ATTRIBUTES.items()},
    "road.accurate_intersections": _accurate_intersections,
    "poi.distance": _poi_distance,
    "watermark.text": _watermark_text,
}


def label_kind_outline(backend, data, kind, value):
    # 文字描边以宽度表示，开启时保留已有宽度。
    section = data.setdefault("labels", {}).setdefault(str(kind), {})
    section["stroke_width"] = (section.get("stroke_width") or 2) if value else 0


def _outline(kind):
    def write(backend, data, value):
        label_kind_outline(backend, data, kind, value)
    return write


def _procedural_border(backend, data, value):
    section = data.setdefault("procedural_objects", {})
    if not value:
        section["border_width"] = 0
    elif not _width_enabled(section.get("border_width", 0)):
        width = backend.theme_reset_defaults().get("procedural_objects", {}).get("border_width", 0.2)
        section["border_width"] = deepcopy(width) if _width_enabled(width) else 0.2


def _poi_density(backend, data, value):
    value = str(value)
    backend.poi_density = value if value in POI_DENSITY_PRESETS else "auto"
    grid, count = poi_density_params(backend.poi_density)
    data.setdefault("poi_icons", {}).update(grid_size=grid, max_per_cell=count)


def _poi_set(backend, data, value):
    appearance = "dark" if value == "modern-dark" else "light"
    data.setdefault("poi_icons", {}).update(icons_dir="cn_icons", appearance=appearance)


def _watermark_position(backend, data, value):
    data.setdefault("watermark", {})["position"] = _WATERMARK_POS.get(str(value), str(value))


def _watermark_opacity(backend, data, value):
    _write_value(data, "watermark.opacity", ("watermark", "opacity"), value)


def _transport_stations(backend, data, value):
    data.setdefault("transports", {}).setdefault("station", {})["enabled"] = bool(value)


def _transport_width(backend, data, value):
    from ..pixel_sizes import number
    data.setdefault("transports", {})["width"] = number(value, "transports.width")


STYLE_FIELD_HANDLERS = {
    **{key: _road_level_handler(*item) for key, item in _ROAD_FIELDS.items()},
    "label.outline": _outline("road"),
    "procedural_objects.border": _procedural_border,
    **{f"label.outline.{kind}": _outline(kind) for kind in _LABEL_KINDS},
    "poi.set": _poi_set,
    "poi.density": _poi_density,
    "watermark.position": _watermark_position,
    "watermark.opacity": _watermark_opacity,
    "transport.stations": _transport_stations,
    "transport.width": _transport_width,
}
