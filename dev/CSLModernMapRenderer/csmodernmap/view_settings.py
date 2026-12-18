"""持久化按视图区分的界面设置并处理版本迁移。

应用通用设置保存在 settings.json，交通和地铁视图选项保存在 views.json。首次读取时复制旧版视图键，但不删除旧文件中的数据。"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from .settings_store import settings_path
from .transit import TYPE_REGISTRY, resolve_enabled
from .transit_label_styles import DEFAULT_PRESET
from ._paths import user_data_dir


VIEWS_FILE = "views.json"
VIEWS_VERSION = 3
DEFAULT_STATION_MERGE_ENABLED = True
DEFAULT_STATION_MERGE_RANGE = 48.0

DEFAULT_TRANSIT_TYPES = tuple(TYPE_REGISTRY)
DEFAULT_METRO_TYPES = ("Metro", "Train", "Monorail")


def station_merge_options(options: Mapping[str, Any]) -> dict:
    return {
        "merge_enabled": bool(options.get("merge_enabled", DEFAULT_STATION_MERGE_ENABLED)),
        "merge_range": float(options.get("merge_range", DEFAULT_STATION_MERGE_RANGE)),
    }


def _default_transit() -> dict[str, Any]:
    return {
        "mask": 0.6,
        "base_layers": {"water": True, "road": True, "district": True},
        "layers": {"lines": True},
        "types": list(DEFAULT_TRANSIT_TYPES),
        "line_color_mode": "game",
        "station_name_placement": "icon",
        "line_label": {"enabled": True, "style": DEFAULT_PRESET},
        "stations": {
            "enabled": True,
            "merge": DEFAULT_STATION_MERGE_ENABLED,
            "merge_range": DEFAULT_STATION_MERGE_RANGE,
        },
        "station_names": {},
        "facilities": {
            "enabled": True,
        },
        "ordinary_pois": "hidden",
    }


def _default_metro() -> dict[str, Any]:
    return {
        "types": list(DEFAULT_METRO_TYPES), "line_ids": None,
        "stations": {"merge": DEFAULT_STATION_MERGE_ENABLED, "merge_range": DEFAULT_STATION_MERGE_RANGE},
        "diagram": {"adaptive_scale": True, "adaptive_strength": .85, "spacing": 281},
        "schematic_water": True, "water_smoothing": 8.0,
        "facilities": {"enabled": True},
    }


def default_view_settings() -> dict[str, Any]:
    """返回包含全部受支持默认值的新当前版本文档。"""
    return {
        "version": VIEWS_VERSION,
        "migrated": False,
        "display_contract": 2,
        "schematic_contract": 2,
        "transit": _default_transit(),
        "metro": _default_metro(),
    }


# 默认值快照按约定只读，需要修改时须调用 default_view_settings 获取独立副本。
DEFAULT_VIEW_SETTINGS = default_view_settings()

# 持久化字段到 UI / 作业选项的单向投影；线路筛选的会话语义由调用方管理。
TRANSIT_OPTION_PATHS = {
    "types": "types", "stations": "stations.enabled",
    "merge_enabled": "stations.merge",
    "merge_range": "stations.merge_range",
    "station_name_placement": "station_name_placement", "line_color_mode": "line_color_mode",
    "layers": "layers", "transit_mask": "mask",
    "base_water": "base_layers.water", "base_road": "base_layers.road",
    "base_district": "base_layers.district", "line_label_enabled": "line_label.enabled",
    "line_label_style": "line_label.style",
    "facilities_enabled": "facilities.enabled",
    "ordinary_pois": "ordinary_pois",
}
METRO_OPTION_PATHS = {
    "types": "types", "line_ids": "line_ids",
    "merge_enabled": "stations.merge", "merge_range": "stations.merge_range",
    "spacing": "diagram.spacing", "schematic_water": "schematic_water",
    "water_smoothing": "water_smoothing", "facilities_enabled": "facilities.enabled",
}


def view_options(section: Mapping[str, Any], metro: bool) -> dict:
    """从已迁移的视图设置创建独立快照，不读取旧扁平状态。"""
    result = {}
    for option, path in (METRO_OPTION_PATHS if metro else TRANSIT_OPTION_PATHS).items():
        value = section
        for key in path.split("."):
            value = value[key]
        result[option] = deepcopy(value)
    if metro:
        if result["line_ids"] is None:
            del result["line_ids"]
        result.update(metro_edits=deepcopy(section.get("metro_edits")),
                      schematic_options={key: section["diagram"][key] for key in
                          ("adaptive_scale", "adaptive_strength")})
    return result


def apply_view_options(section: Mapping[str, Any], options: Mapping[str, Any], metro: bool) -> dict:
    result = deepcopy(dict(section))
    for option, path in (METRO_OPTION_PATHS if metro else TRANSIT_OPTION_PATHS).items():
        if option not in options:
            continue
        target = result
        keys = path.split(".")
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = deepcopy(options[option])
    if metro:
        result["diagram"].update(options.get("schematic_options", {}))
        for key in ("metro_edits",):
            if key in options:
                result[key] = deepcopy(options[key])
    else:
        result.pop("line_ids", None)
        result.pop("station_line_ids", None)
    return result


def views_path(directory: str | Path | None = None) -> Path:
    """返回设置目录下 views.json 的绝对路径。"""
    base = user_data_dir() if directory is None else Path(directory)
    return base.resolve() / VIEWS_FILE


def _json_copy(value: Any) -> Any:
    """复制为 JSON 兼容值，同时保留未来版本的未知字段。"""
    if isinstance(value, Mapping):
        return {str(key): _json_copy(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_copy(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return _json_copy(value.to_dict())
    return value


def _deep_merge(base: Mapping[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(dict(base))
    for key, value in overlay.items():
        key = str(key)
        if (isinstance(result.get(key), Mapping)
                and isinstance(value, Mapping)):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = _json_copy(value)
    return result


def _version(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _migrate_line_label_aliases(section: dict) -> None:
    labels = section.get("line_label", {})
    for option, key in (("line_label_enabled", "enabled"),
                        ("line_label_size", "size"),
                        ("line_label_interval", "interval")):
        if option in labels:
            labels.setdefault(key, labels.pop(option))


def _line_ids(values):
    # 旧版以浮点或字符串保存编号。直接解析整数，避免大编号丢失精度。
    ids = []
    for value in values if isinstance(values, list) else ():
        try:
            ids.append(int(str(value)))
        except ValueError:
            try:
                number = float(str(value))
            except ValueError:
                continue
            if number.is_integer():
                ids.append(int(number))
    return ids


def _normalize_document(value: Mapping[str, Any]) -> dict[str, Any]:
    """填充当前版本缺失字段，不丢弃未知扩展字段。"""
    if not isinstance(value, Mapping):
        raise TypeError("view settings must be a mapping")

    raw: Mapping[str, Any] = value
    # 迁移工具可接受 settings.json 的同类包装，但磁盘上的 views.json 保持顶层交通和地铁结构。
    wrapped = value.get("values")
    if (isinstance(wrapped, Mapping)
            and "transit" not in value and "metro" not in value):
        raw = wrapped

    version = _version(raw.get("version", VIEWS_VERSION))
    if version not in (1, 2, VIEWS_VERSION):
        raise ValueError(f"unsupported views.json version: {version!r}")

    raw = deepcopy(dict(raw))
    _migrate_line_label_aliases(raw.get("transit", {}))
    result = _deep_merge(DEFAULT_VIEW_SETTINGS, raw)
    for name in ("transit", "metro"):
        types = result[name]["types"]
        if not isinstance(types, list):
            types = DEFAULT_VIEW_SETTINGS[name]["types"]
        result[name]["types"] = resolve_enabled(item for item in types if isinstance(item, str))
    if result["metro"]["line_ids"] is not None:
        result["metro"]["line_ids"] = _line_ids(result["metro"]["line_ids"])
    # 交通图的线路选择只属于本次打开的城市。
    result["transit"].pop("line_ids", None)
    result["transit"].pop("station_line_ids", None)
    if result["transit"]["line_label"]["style"] == "classic":
        result["transit"]["line_label"]["style"] = DEFAULT_PRESET
    if raw.get("display_contract") != 2:
        transit = result["transit"]
        gates = transit["layers"]
        archived = {key: gates.pop(key) for key in (
            "stations", "facilities", "facility_names", "station_names") if key in gates}
        for gate, section, field in (("stations", "stations", "enabled"),
                                     ("facilities", "facilities", "enabled"),
                                     ("facility_names", "facilities", "names_enabled"),
                                     ("station_names", "facilities", "names_enabled")):
            if archived.get(gate) is False:
                transit[section][field] = False
        result.setdefault("migration", {})["display_gates"] = archived
    result["display_contract"] = 2
    # 旧 PNG 展示参数不再进入工程生成状态；只保留生成输入和编辑覆盖。
    metro = result["metro"]
    defaults = DEFAULT_VIEW_SETTINGS["metro"]
    result["metro"] = {key: ({child: metro[key][child] for child in default}
                              if isinstance(default, dict) else metro[key])
                       for key, default in defaults.items()}
    if "metro_edits" in metro:
        result["metro"]["metro_edits"] = metro["metro_edits"]
    result["schematic_contract"] = 2
    transit = result["transit"]
    old = raw.get("transit", {})
    presentation = transit.get("presentation", {})
    if "line_color_mode" not in old:
        index = presentation.get("palette_index", 0)
        transit["line_color_mode"] = ("soft" if index == 2 else "classic"
            if index > 0 or transit.get("auto_color", False) else "game")
    if "station_name_placement" not in old:
        transit["station_name_placement"] = (
            "icon" if transit["facilities"].get("names_enabled", True) else
            "station" if transit["station_names"].get("enabled", False) else "hidden")
    # 旧图层门槛只在迁移时折叠，运行时每个控制项只有一个权威值。
    gates = transit["layers"]
    for gate, section, field in (("line_labels", "line_label", "enabled"),
                                 ("base_water", "base_layers", "water"),
                                 ("base_road", "base_layers", "road"),
                                 ("base_district", "base_layers", "district"),
                                 ("stations", "stations", "enabled"),
                                 ("facilities", "facilities", "enabled")):
        if gates.pop(gate, True) is False:
            transit[section][field] = False
    gates.pop("facility_names", None)
    gates.pop("station_names", None)
    for key in ("auto_color", "palette"):
        transit.pop(key, None)
    presentation.pop("palette_index", None)
    transit["station_names"].pop("enabled", None)
    for key in ("names_enabled", "density", "min_zoom"):
        transit["facilities"].pop(key, None)
    for key in tuple(result):
        if key == "legacy" or key.startswith(("transit_view_", "metro_view_")):
            result.pop(key)
    result["version"] = VIEWS_VERSION
    result["migrated"] = bool(raw.get("migrated", False))
    pending = result.setdefault('migration', {}).setdefault('theme_sizes', {})
    if version < 3:
        pending['legacyDefaults'] = True
    for path in ('line_width', 'stations.size', 'station_names.size', 'facilities.icon_size',
                 'line_label.size', 'line_label.interval', 'presentation'):
        keys = path.split('.')
        parent = result['transit']
        for key in keys[:-1]:
            parent = parent.get(key, {})
        if keys[-1] in parent:
            pending[path] = parent.pop(keys[-1])
    if not pending:
        result['migration'].pop('theme_sizes', None)
    return _json_copy(result)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return dict(raw) if isinstance(raw, Mapping) else None


# 每行按优先级列出旧字段。只在读取历史设置时使用。
_FLAT_OPTIONS = {
    "transit": {
        "mask": ("mask_strength",),
        "base_layers.water": ("base_water",),
        "base_layers.road": ("base_road",),
        "base_layers.district": ("base_district",),
        "types": ("types",),
        "stations.enabled": ("stations",),
        "stations.size": ("station_size",),
        "stations.merge": ("station_merge", "station_merge_enabled"),
        "stations.merge_range": ("station_merge_range",),
        "facilities.names_enabled": ("facility_names_enabled", "station_names_enabled"),
        "line_label.enabled": ("line_label_enabled", "line_names_enabled"),
        "line_label.size": ("line_label_size",),
        "line_label.interval": ("line_label_interval",),
        "line_width": ("line_width",),
        "auto_color": ("auto_color",),
        "facilities.enabled": ("facilities_enabled",),
        "facilities.icon_size": ("facility_icon_size",),
        "ordinary_pois": ("ordinary_pois",),
        **{f"presentation.{key}": (key,) for key in
           ("label_scale", "icon_scale", "palette_index", "title_scale")},
    },
    "metro": {
        "types": ("types",),
        "line_ids": ("line_ids",),
        "schematic_water": ("water",),
        "water_smoothing": ("water_smoothing",),
        "facilities.enabled": ("facilities_enabled",),
        **{f"diagram.{key}": (key,) for key in ("adaptive_scale", "adaptive_strength", "spacing")},
    },
}


def _flat_values(settings):
    values = settings.get("values")
    if not isinstance(values, Mapping):
        values = settings
    return {key: value for key, value in values.items()
            if key.startswith(("transit_view_", "metro_view_"))}


def migrate_legacy_settings(settings: Mapping[str, Any], *, base=None) -> dict[str, Any]:
    """现代视图字段覆盖旧扁平设置，未迁移的用户设置留在原文件。"""
    values = _flat_values(settings)
    if not values and base is None:
        return default_view_settings()
    result = {"migrated": bool(values), "version": VIEWS_VERSION}
    for name, paths in _FLAT_OPTIONS.items():
        section = result[name] = {}
        for path, aliases in paths.items():
            for alias in aliases:
                key = f"{name}_view_{alias}"
                if key in values:
                    target = section
                    *parents, leaf = path.split(".")
                    for parent in parents:
                        target = target.setdefault(parent, {})
                    target[leaf] = values[key]
                    break
    if values:
        result["migration"] = {"theme_sizes": {"legacyDefaults": True}}
    if base is not None:
        base = deepcopy(dict(base))
        _migrate_line_label_aliases(base.get("transit", {}))
        result = _deep_merge(result, base)
    return _normalize_document(result)


def load_view_settings(directory: str | Path | None = None, *, settings=None) -> dict[str, Any]:
    """仅在没有当前视图文档时使用旧设置，读取不写盘。"""
    raw = _read_json(views_path(directory))
    try:
        if raw is not None and _version(raw.get("version", 1)) != 1:
            return _normalize_document(raw)
        if settings is None:
            settings = _read_json(settings_path(directory)) or {}
        if raw is None:
            return migrate_legacy_settings(settings)
        legacy = _flat_values(settings)
        legacy.update(raw.get("legacy", {}))
        legacy.update(_flat_values(raw))
        return migrate_legacy_settings(legacy, base=raw)
    except (TypeError, ValueError):
        # 损坏或较新版本的文件保留原状。
        return default_view_settings()


def save_view_settings(settings: Mapping[str, Any],
                       directory: str | Path | None = None) -> bool:
    """原子写入规范化的当前版本视图文档。"""
    if hasattr(settings, "to_dict") and callable(settings.to_dict):
        settings = settings.to_dict()
    normalized = _normalize_document(settings)
    path = views_path(directory)
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(
            json.dumps(normalized, ensure_ascii=False, indent=2,
                       sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
        return True
    except (OSError, TypeError, ValueError):
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return False


__all__ = [
    "DEFAULT_METRO_TYPES",
    "DEFAULT_TRANSIT_TYPES",
    "DEFAULT_VIEW_SETTINGS",
    "VIEWS_FILE",
    "VIEWS_VERSION",
    "default_view_settings",
    "load_view_settings",
    "migrate_legacy_settings",
    "save_view_settings",
    "views_path",
]
