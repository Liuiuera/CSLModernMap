"""桌面端偏好的载入、目录切换与保存。磁盘格式由 settings_store 和 view_settings 负责。"""
from __future__ import annotations

import copy
import os
from pathlib import Path
import sys

from .selection import RANGE_ANCHORS, RANGE_N_MAX, RANGE_N_MIN, range_from_legacy
from .. import settings_store, theme_library, view_settings
from .._paths import poi_mapping_override_path
from ..i18n import AVAILABLE_LANGS
from ..layers.registry import gui_layer_registry
from ..output_profiles import OUTPUT_PROFILE_SETTING_KEY, normalize_output_profiles
from ..ribbon_schema import normalize_terrain_mode
from ..terrain import resolve_terrain_config
from ..transit import TYPE_REGISTRY

RECENT_MAX = 6
_FLAGS = {
    "poi_names": ("poi_names_var", False),
    "poi_game_names": ("poi_game_names_var", False),
    "transport_names": ("transport_names_var", True),
    "poi_player_names": ("poi_player_names_var", True),
    "poi_important_names": ("poi_important_names_var", True),
    "poi_building": ("poi_building_var", True),
    "poi_transit": ("poi_transit_var", True),
    "show_decorative_pois": ("show_decorative_pois", True),
    "road_names": ("road_names_var", False),
    "accurate_intersections": ("accurate_intersections", True),
    "road_player_names": ("road_player_names_var", True),
    "district_names": ("district_names_var", False),
    "merge_enabled": ("merge_enabled_var", True),
    "building_merge_enabled": ("building_merge_var", True),
    "transit_merge_enabled": ("transit_merge_var", True),
}
_NUMBERS = {
    "merge_distance": ("merge_distance_var", 48.0),
    "facility_child_min_zoom": ("facility_child_min_zoom_var", 1.0),
    "block_gap_m": ("building_merge_dist_var", 24.0),
    "hub_core_m": ("transit_merge_dist_var", 80.0),
}
_RETIRED = {
    "layer_poi", "district_specialization_var", "detail_var", "water_smooth_var",
    "built_smooth_var", "range_var", "font_tier_var", "contrast_level_var",
    "guir_style_overrides", "theme_library_version", "theme_update_notice",
    "terrain_mode_var", "terrain_intensity_var", "terrain_azimuth_var",
}


def locations(explicit, user_dir, support_dir):
    directory = user_dir() if explicit is None else Path(explicit).resolve()
    native_mac = sys.platform == "darwin" and bool(os.environ.get("CSLMM_NATIVE_DATA_DIR"))
    fixed = explicit is not None or sys.platform == "win32" or native_mac
    shared = explicit is None and native_mac and directory.resolve() == support_dir().resolve()
    return directory, fixed, shared


def directory_for(path, current, fixed, shared, support_dir):
    if fixed and not shared:
        return current
    folder = Path(path).resolve().parent
    if shared and not any((folder / name).is_file() for name in ("settings.json", "views.json")):
        return support_dir()
    return folder


def switch_settings_dir_for_city(backend, path, support_dir):
    target = directory_for(path, backend._settings_dir, backend._settings_dir_explicit,
                           backend._macos_shared_settings, support_dir)
    if target == backend._settings_dir:
        return
    backend.flush_settings()
    # 即使旧目录不可写，也不能让新城市沿用上一份城市的配置。
    backend._pending_save.dirty = False
    backend.artwork_preferences_warning = ""
    backend._settings_dir = target
    backend.poi_mapping_override = poi_mapping_override_path(target)
    backend._output_dir = str(target)
    backend.style_overrides.clear()
    backend._style_dirty.clear()
    backend.theme_load_error = ""
    backend.theme_migration_issues.clear()
    load_persisted_state(backend)
    backend._transit_line_catalog_cache = None
    backend._map_line_ids = backend._transit_line_ids = None


def read(values, key, default):
    value = values.get(key)
    if type(default) in (int, float):
        return value if type(value) in (int, float) else default
    if isinstance(default, (bool, list, dict)):
        return value if isinstance(value, type(default)) else default
    return value if isinstance(value, str) and value else default


def saved_float(values, key, default):
    try:
        return float(read(values, key, str(default)))
    except ValueError:
        return float(default)


def recents(values):
    paths = (read(values, f"recent_{i}", "").strip() for i in range(RECENT_MAX))
    return list(dict.fromkeys(path for path in paths if path))


def record_recent(backend, path: str) -> None:
    if backend._recent_files and backend._recent_files[0] == path:
        return
    recent = [path, *(item for item in backend._recent_files if item != path)]
    backend._recent_files = recent[:RECENT_MAX]
    backend._schedule_settings_save()


def remove_recent(backend, path: str) -> bool:
    path = str(path)
    if path not in backend._recent_files:
        return False
    backend._recent_files.remove(path)
    backend.save_settings_now()
    return True


def setting(backend, name: str, default):
    return read(backend._settings["values"], name, default)


def _migrate_terrain(backend):
    original = backend.terrain
    state = original.copy()
    values = backend._settings["values"]
    if "terrain_mode_var" in values:
        state["mode"] = normalize_terrain_mode(values["terrain_mode_var"])
    if "terrain_intensity_var" in values:
        state["shade"] = saved_float(values, "terrain_intensity_var", state["shade"])
        if 0 < state["shade"] <= 1:
            state["shade"] *= 100
    if "terrain_azimuth_var" in values:
        state["sun"] = saved_float(values, "terrain_azimuth_var", state["sun"])
    if state != original:
        data = backend._style_data_mut()
        data["terrain"] = resolve_terrain_config(data.get("terrain", {}), state)
        backend._pending_save.dirty = True


def decode(values):
    state = {field: read(values, key, default) for field, (key, default) in _FLAGS.items()}
    state.update({field: saved_float(values, key, default) for field, (key, default) in _NUMBERS.items()})
    # 早期版本共用游戏名称开关和同设施合并开关。
    state["road_game_names"] = read(values, "road_game_names_var", state["poi_game_names"])
    state["road_asset_names"] = False
    hierarchy = read(values, "facility_hierarchy_enabled_var", read(values, "same_facility_merge_var", True))
    state["same_facility_merge"] = state["facility_hierarchy_enabled"] = hierarchy
    state["poi_density"] = read(values, "guir_poi_density", "auto")
    hidden = read(values, "poi_hidden_categories", [])
    state["poi_hidden_categories"] = {str(v).strip() for v in hidden if str(v).strip()}
    overrides = {}
    for category, item in read(values, "poi_merge_overrides_var", {}).items():
        if not isinstance(item, dict) or not item.get("enabled", True):
            continue
        try:
            distance = float(item.get("distance", item.get("merge_distance", state["merge_distance"])))
        except (ValueError, TypeError):
            distance = state["merge_distance"]
        enabled = item.get("merge_enabled", item.get("enabled", state["merge_enabled"]))
        overrides[str(category)] = {"enabled": bool(enabled), "distance": distance}
    state["merge_overrides"] = overrides
    return state


def encode(previous, fields, transit_types):
    values = {k: v for k, v in previous.items() if k not in _RETIRED and not k.startswith("recent_")}
    values.update({key: bool(fields[name]) for name, (key, _) in _FLAGS.items()})
    values.update({key: f"{fields[name]:g}" for name, (key, _) in _NUMBERS.items()})
    for name in ("same_facility_merge", "facility_hierarchy_enabled", "road_game_names", "road_asset_names"):
        values[name + "_var"] = bool(fields[name])
    values.update(
        style_var=fields["theme_stem"], size_var=str(fields["size"]),
        range_n=int(fields["range_n"]), range_anchor=str(fields["range_anchor"]),
        tile_ranges=copy.deepcopy(fields["tile_ranges"]), rotation_var=f"{fields['rotation']}°",
        performance_diagnostics_var=bool(fields["performance_diagnostics_enabled"]),
        guir_poi_density=fields["poi_density"], poi_hidden_categories=sorted(fields["poi_hidden_categories"]),
        poi_merge_overrides_var={
            key: {"enabled": True, "merge_enabled": bool(item.get("enabled", True)),
                  "merge_distance": f"{float(item.get('distance', fields['merge_distance'])):g}"}
            for key, item in fields["merge_overrides"].items()
        },
    )
    values.update({"layer_" + key: bool(on) for key, on in fields["layer_visibility"].items()
                   if key not in {"poi", "satellite"}})
    selected = set(fields["transit_types"])
    values.update({"transit_normal_" + key: key in selected for key in transit_types})
    values.update({f"recent_{i}": path for i, path in enumerate(fields["_recent_files"])})
    return values


def _load_output(backend):
    get = backend._setting
    backend.set_size(get("size_var", "4K · 4096"), persist=False)
    # 新字段可以单独覆盖旧版范围预设中的大小或锚点。
    n, anchor = range_from_legacy(get("range_var", "full"))
    saved_n = get("range_n", 0)
    if type(saved_n) is int and saved_n > 0:
        n = max(RANGE_N_MIN, min(RANGE_N_MAX, saved_n))
    saved_anchor = get("range_anchor", "")
    backend.range_n = n
    backend.range_anchor = saved_anchor if saved_anchor in RANGE_ANCHORS else anchor
    backend.tile_ranges = copy.deepcopy(get("tile_ranges", {}))
    values = normalize_output_profiles(backend._settings["values"])
    backend._settings["values"] = values
    output = values[OUTPUT_PROFILE_SETTING_KEY]["normal_png"]
    backend.rotation = output["rotation"]
    backend.aa = output["aa"]
    backend.contrast = "standard"


def _load_layers(backend):
    values = backend._settings["values"]
    layers = backend.layer_visibility
    for key, _, default, _ in gui_layer_registry():
        layers[key] = bool(read(values, "layer_" + key, default))
    layers["satellite"] = False
    layers["poi"] = any(values["poi_visibility"]["icons"].values())
    layers["procedural_objects"] = read(values, "layer_procedural_objects", False)
    if backend.split_map_symbols and not layers["label"]:
        # 旧标签开关还隐藏了图标，迁移后用各独立开关保持同样的显示效果。
        layers["label"] = True
        backend._pending_save.dirty = True
        if "map_symbol_visibility" not in values:
            backend.road_names = backend.district_names = False
            values["map_symbol_visibility"] = {"poi_text": False, "poi": False}
    backend.transit_types = [key for key in TYPE_REGISTRY
                             if read(values, "transit_normal_" + key, key in backend.transit_types)]


def _read_preferences(backend):
    from ..theme_migration import recover, migrate

    directory = backend._settings_dir
    backend._settings = {"values": {}, "version": settings_store.SETTINGS_VERSION}
    backend._view_settings = view_settings.default_view_settings()
    backend.user_themes = {}
    backend._theme_file_imports = {}
    backend._theme_migration_aborted = False
    if directory is None:
        return
    try:
        # 先恢复中断的迁移。视图可单独读取，即使主设置损坏也保留它。
        try:
            recover(directory)
            backend._settings = settings_store.read_settings(directory)
        finally:
            reload_view_settings(backend)
        backend.user_themes, backend._theme_file_imports = theme_library.read_records(backend._settings["values"])
        migrate(backend)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        backend._theme_migration_aborted = True
        backend._theme_migration_issue(directory, error)


def load_persisted_state(backend) -> None:
    _read_preferences(backend)
    backend._load_poi_settings()
    if backend._profiles.recovered:
        backend._pending_save.dirty = True
    backend._recent_files = recents(backend._settings["values"])
    if backend._settings_dir is not None:
        theme = backend._setting("style_var", "modern").split("·", 1)[0].strip()
        backend.set_theme(theme, persist=False)
        if backend._theme_migration_aborted:
            backend.theme_load_error = "\n".join(backend.theme_migration_issues)
    _load_output(backend)
    backend.performance_diagnostics_enabled = backend._setting(
        "performance_diagnostics_var", backend.performance_diagnostics_enabled)
    vars(backend).update(decode(backend._settings["values"]))
    if backend._settings_dir is not None and not backend.theme_load_error:
        _migrate_terrain(backend)
    _load_layers(backend)


def reload_view_settings(backend) -> None:
    folder = backend._settings_dir
    if view_settings.views_path(folder).is_file():
        backend._view_settings = view_settings.load_view_settings(folder)
    else:
        backend._view_settings = view_settings.migrate_legacy_settings(backend._settings)


def save_view_settings(backend) -> None:
    if backend._settings_dir is not None:
        view_settings.save_view_settings(backend._view_settings, backend._settings_dir)


def view_section(backend, metro: bool) -> dict:
    return backend._view_settings["metro" if metro else "transit"]


def collect_settings_values(backend) -> dict:
    previous = backend._settings["values"]
    if backend._theme_migration_aborted and backend.theme_load_error:
        return copy.deepcopy(previous)
    values = encode(previous, vars(backend), TYPE_REGISTRY)
    values["user_themes"] = backend._saved_theme_records()
    values["theme_file_imports"] = backend._theme_file_imports.copy()
    return values


def schedule_settings_save(backend) -> None:
    if backend._settings_dir is not None:
        backend._pending_save.schedule(backend.save_settings_now)


def flush_settings(backend) -> None:
    if backend._pending_save.dirty or backend.artwork_preferences_warning:
        backend.save_settings_now()


def save_settings_now(backend) -> None:
    backend._pending_save.cancel()
    if backend._settings_dir is None or backend._theme_migration_aborted:
        return
    # 定时器结束不代表已落盘，失败后仍需在关闭或切换目录时重试。
    backend._pending_save.dirty = True
    values = backend._collect_settings_values()
    try:
        saved = backend._write_settings(values)
    except OSError:
        return
    if saved:
        backend._pending_save.committed()
        backend._settings["values"] = values
        backend.artwork_preferences_warning = ""


def set_setting(backend, name: str, value) -> None:
    values = backend._settings["values"]
    name = str(name)
    if name in values and type(values[name]) is type(value) and values[name] == value:
        return
    backend._settings["values"] = {**values, name: value}
    backend._schedule_settings_save()


def set_language(backend, language, application_dir, load, save):
    if language not in AVAILABLE_LANGS:
        return False
    # 语言跨城市共用。先写应用偏好，成功后再同步当前设置。
    directory = application_dir()
    preferences = {**load(directory)["values"], "language": language}
    if not save(preferences, directory):
        return False
    backend._settings["values"] = {**(backend._settings.get("values") or {}), "language": language}
    return True


class PendingSave:
    def __init__(self, scheduler):
        self.scheduler = scheduler
        self.token = None
        self.dirty = False

    def schedule(self, save):
        self.cancel()
        self.dirty = True
        self.token = self.scheduler.call_later(800, save)

    def committed(self):
        self.cancel()
        self.dirty = False

    def cancel(self):
        if self.token is not None:
            self.scheduler.cancel(self.token)
            self.token = None
