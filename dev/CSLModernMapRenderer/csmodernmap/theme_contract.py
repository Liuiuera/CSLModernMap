"""Theme editing validates pixel-v2. Historical data stays untouched until Update Theme."""
from __future__ import annotations
import copy
import json
from functools import lru_cache

@lru_cache(maxsize=1)
def _defaults():
    from ._paths import resource_dir
    return json.loads((resource_dir('resources')/'theme-pixel-defaults.json').read_text(encoding='utf-8'))

def field_default(path):
    value = _defaults()
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return copy.deepcopy(value)

def area_coverage(buildings: dict) -> str:
    from .ribbon_schema import FIELDS
    field = FIELDS["building.area_coverage"]
    value = buildings.get("area_coverage", field.default)
    if value not in field.choices:
        raise ValueError(f"Invalid buildings.area_coverage: {value!r}")
    return value


def area_lighten(buildings: dict) -> float:
    return buildings.get("area_lighten", _defaults()["buildings"]["area_lighten"])


def building_inner_lighten(buildings: dict) -> float:
    """旧主题也可通过 load_style 直接渲染，缺省时沿用主题规格。"""
    if "inner_lighten" in buildings:
        return buildings["inner_lighten"]
    return _defaults()["buildings"]["inner_lighten"]

_POI_ICON_PROCESSING_KEYS = {
    "show_decorative_pois",
    "enabled", "merge_enabled", "merge_distance", "facility_hierarchy",
    "max_per_cell", "min_priority", "categories",
    "hidden_categories", "show_name", "name_filters", "visual_merge_enabled",
    "visual_merge_distance", "active_profile", "visibility_snapshot", "png_export",
    "target", "use_game_names",
}

def strip_retired_layer_fields(data: dict) -> None:
    data.pop("land_use", None)
    data.pop("procedural_objects", None)
    for key in ("district", "zone"):
        section = data.get(key)
        if isinstance(section, dict) and "enabled" in section:
            data[key] = {field: value for field, value in section.items() if field != "enabled"}


def sanitize_theme_data(raw: object) -> dict:
    """只保留主题外观设置，移除临时状态。"""
    if not isinstance(raw, dict):
        raise ValueError("theme data must be an object")
    from .ribbon_schema import FIELDS
    data = copy.deepcopy(raw)
    forest = data.setdefault("forest", {})
    if not isinstance(forest, dict):
        raise ValueError("forest: expected an object")
    forest.setdefault("coverage", FIELDS["forest.coverage"].default)
    buildings = data.setdefault("buildings", {})
    if isinstance(buildings, dict):
        for key in ("residential", "commercial", "industrial", "office",
                    "publictransport", "beautification", "public"):
            buildings.pop(key, None)
        buildings.setdefault("color_mode", "poi")
        buildings["inner_lighten"] = building_inner_lighten(buildings)
        buildings["area_coverage"] = area_coverage(buildings)
        buildings["area_lighten"] = area_lighten(buildings)
        buildings.setdefault("default", FIELDS["building.default"].default)
        tint = buildings.setdefault("poi_tint", {})
        if isinstance(tint, dict):
            for key in ("enabled", "mix_white", "categories"):
                tint.pop(key, None)
            tint.setdefault("contrast", 0.30)
    strip_retired_layer_fields(data)
    data.pop("poi_area", None)
    icons = data.setdefault("poi_icons", {})
    if isinstance(icons, dict):
        for key in _POI_ICON_PROCESSING_KEYS:
            icons.pop(key, None)
        icons.setdefault("appearance", "light")
        icons.setdefault("font", "SimHei")
        for owner in ('building', 'transit'):
            if isinstance(icons.get(owner), dict):
                for key in _POI_ICON_PROCESSING_KEYS:
                    icons[owner].pop(key, None)
    return data

def migrate_terrain_colors(terrain: dict) -> dict:
    """将旧版仅含地表设置的主题复制到统一高程配置；显式高程渐变优先，旧数据保持原样。"""
    out = copy.deepcopy(terrain)
    ground = terrain.get("ground")
    if "elevation_colors" not in terrain and isinstance(ground, dict) and ground.get("enabled"):
        from .ground_model import effective_elevation_colors, parse_ground_cfg
        parsed = parse_ground_cfg(ground)
        if parsed is not None:
            by_height = {node["threshold"]: node for node in effective_elevation_colors(parsed)}
            out["elevation_colors"] = sorted(by_height.values(), key=lambda node: node["threshold"])
            out.setdefault("elevation_mode", "continuous")
    return out

def validate_theme_values(data: dict) -> None:
    """在编辑边界拒绝格式错误的数值、尺寸或渐变输入。"""
    from .pixel_sizes import validate
    validate(data)
    validate_theme_appearance(data)


def validate_forest(config: dict) -> None:
    from .services.forest import coverage
    coverage(config)


def validate_theme_appearance(data: dict) -> None:
    """像素尺寸校验已拒绝非有限值。这里检查配色、透明度和渐变结构。"""
    from .building_categories import validate_category_colors
    from .satellite_filter import image_key
    image_key(data)
    icons = data.get("poi_icons", {})
    if isinstance(icons, dict) and icons.get("appearance", "light") not in ("light", "dark", "line"):
        raise ValueError("poi_icons.appearance: expected light, dark, or line")
    validate_forest(data.get("forest", {}))
    buildings = data.get("buildings")
    if isinstance(buildings, dict):
        area_coverage(buildings)
        validate_category_colors(buildings)
    roads = data.get("roads", {})
    if "opacity" in roads:
        opacity = roads["opacity"]
        if type(opacity) not in (int, float) or not 0 <= opacity <= 1:
            raise ValueError("roads.opacity: expected an opacity between 0 and 1")
    terrain = data.get("terrain")
    if not isinstance(terrain, dict):
        return
    for key in ("elevation_colors", "mountain_colors"):
        stops = terrain.get(key)
        if not isinstance(stops, list):
            continue
        for index, stop in enumerate(stops):
            if not isinstance(stop, dict) or not {"threshold", "color"} <= stop.keys():
                raise ValueError(f"terrain.{key}.{index}: expected height and color")
            if type(stop["threshold"]) not in (int, float):
                raise ValueError(f"terrain.{key}.{index}.threshold: expected a finite height")
