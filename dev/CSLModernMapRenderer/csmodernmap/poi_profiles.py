"""管理各视图的地图配置。"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import math
from typing import Any

from .services.poi.ownership import POI_GROUPS

PROFILE_SETTING_KEY = "poi_profiles"
PROFILE_SCHEMA_VERSION = 4
PROFILE_VIEWS = ("normal", "transit")
DENSITY_TIERS = ("extremely_sparse", "very_sparse", "sparse", "standard",
                 "dense", "very_dense", "extremely_dense")
_TARGET_ALIASES = {
    "preview": "normal", "normal_png": "normal", "normal": "normal",
    "map": "normal", "selection": "normal", "random": "normal",
    "random_spot": "normal", "spot": "normal", "transit_png": "transit",
    "transit": "transit", "public_transit": "transit", "transit_preview": "transit", "metro": "metro",
}


class PoiProfileValidationError(ValueError):
    """表示设置边界上的无效显式修改。"""


class PoiProfileVersionError(ValueError):
    """A newer settings schema must remain intact when used by an older app."""


def canonical_profile_target(target: str) -> str:
    try:
        return _TARGET_ALIASES[str(target).strip().casefold()]
    except KeyError as exc:
        raise ValueError(f"未知成图设置视图：{target!r}") from exc


def profile_side(target: str) -> str:
    if canonical_profile_target(target) == "metro":
        raise ValueError("Metro uses separate diagram settings")
    return "preview" if str(target).strip().casefold() in ("preview", "transit_preview") else "png"


def policy_target(side: str, view: str) -> str:
    if side not in ("preview", "png") or view not in PROFILE_VIEWS:
        raise ValueError(f"Unknown POI policy: {side!r}, {view!r}")
    if side == "preview":
        return "preview" if view == "normal" else "transit_preview"
    return view + "_png"


def default_poi_profile(target: str) -> dict[str, Any]:
    profile = {
        "merge_enabled": True,
        "groups": {
            "transit": {"merge_enabled": True, "distance_m": 80.0},
            "facility": {"merge_enabled": True},
            "ordinary": {"merge_enabled": True, "distance_m": 24.0},
            "area": {"merge_enabled": True, "distance_m": 100.0},
        },
        "allow_different_station_names": False,
        "density_enabled": True,
        "density_tier": "standard",
        "overlap_avoidance": True,
    }
    if profile_side(target) == "preview":
        profile["children_min_zoom"] = 1.0
    else:
        profile["png_internal_buildings"] = False
        profile["distance_filters"] = {
            group: {"distance_filter_enabled": False, "distance_m": 150.0}
            for group in ("transit", "ordinary", "facility")
        }
    return profile


def default_poi_profiles() -> dict[str, Any]:
    return {"schema_version": PROFILE_SCHEMA_VERSION,
            **{side: {view: default_poi_profile(policy_target(side, view))
                      for view in PROFILE_VIEWS} for side in ("preview", "png")}}


def _valid_number(value, *, low, high):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and low <= number <= high else None


def _field_value(key, value, default):
    if isinstance(default, bool):
        return value if isinstance(value, bool) else None
    if key == "density_tier":
        return value if value in DENSITY_TIERS else None
    return _valid_number(value, low=0, high=2 if key == "children_min_zoom" else 500)


def patch_poi_profile(profile, changes):
    """只在独立的编辑副本上处理提交的叶字段。"""
    if not isinstance(changes, dict):
        raise PoiProfileValidationError("Expected POI changes")
    for path, value in changes.items():
        *parents, key = path.split(".")
        node = profile
        for part in parents:
            node = node.get(part)
            if not isinstance(node, dict):
                raise PoiProfileValidationError(f"Unknown POI field: {path}")
        if key not in node or isinstance(node[key], dict):
            raise PoiProfileValidationError(f"Unknown POI field: {path}")
        result = _field_value(key, value, node[key])
        if result is None:
            raise PoiProfileValidationError(f"Invalid POI field: {path}")
        node[key] = result
    return profile


def normalize_poi_profile(profile: Mapping[str, Any] | None, target: str, *,
                          recovered=None, path="") -> dict[str, Any]:
    """载入时填充缺失字段，并将异常值留在恢复记录中。"""
    def fill(source, result, prefix):
        if not isinstance(source, Mapping):
            if recovered is not None:
                recovered[prefix] = deepcopy(source)
            return
        for key, default in result.items():
            if key not in source:
                continue
            if isinstance(default, dict):
                fill(source[key], default, f"{prefix}.{key}")
                continue
            value = _field_value(key, source[key], default)
            if value is not None:
                result[key] = value
            elif recovered is not None:
                recovered[f"{prefix}.{key}"] = deepcopy(source[key])

    result = default_poi_profile(target)
    fill(profile, result, path)
    return result


def overlay_profile(base, overrides):
    result = dict(base)
    if isinstance(overrides, Mapping):
        for key, value in overrides.items():
            if isinstance(result.get(key), dict) and isinstance(value, Mapping):
                result[key] = overlay_profile(result[key], value)
            else:
                result[key] = deepcopy(value)
    return result


def _flat_profile(values):
    groups = {}
    for group, prefix in (("transit", "transit"), ("ordinary", "building")):
        groups[group] = {"merge_enabled": values.get(prefix + "_merge_var"),
                         "distance_m": values.get(prefix + "_merge_dist_var")}
    groups["facility"] = {"merge_enabled": values.get("facility_hierarchy_enabled_var",
                                                      values.get("same_facility_merge_var"))}
    tier = values.get("guir_poi_density")
    if isinstance(tier, str):
        tier = tier.strip().casefold()
    profile = {"groups": {group: {key: value for key, value in data.items() if value is not None}
                          for group, data in groups.items()},
               "density_tier": {"auto": "standard", "full": "dense"}.get(str(tier), tier),
               "children_min_zoom": values.get("facility_child_min_zoom_var")}
    return {key: value for key, value in profile.items() if value is not None}


def normalize_poi_profiles(settings_values: Mapping[str, Any] | None, *,
                           recovered: dict[str, Any] | None = None, runtime=None) -> dict[str, Any]:
    """加载四份配置。扩展字段留在存档，编辑和渲染只使用已知字段。"""
    recovered = {} if recovered is None else recovered
    values = dict(settings_values or {})

    def recover(source, side, view):
        clean = normalize_poi_profile(source, policy_target(side, view),
            recovered=recovered, path=f"{PROFILE_SETTING_KEY}.{side}.{view}")
        if runtime is not None:
            runtime[side][view] = clean
        if not isinstance(source, Mapping) or source == clean:
            return clean
        saved = overlay_profile(source, clean)
        return clean if saved == clean else saved

    raw = values.get(PROFILE_SETTING_KEY, {})
    if not isinstance(raw, Mapping):
        recovered[PROFILE_SETTING_KEY] = deepcopy(raw)
        raw = {"schema_version": PROFILE_SCHEMA_VERSION}
    version = raw.get("schema_version", 1)
    if type(version) is not int or version < 1:
        recovered[PROFILE_SETTING_KEY + ".schema_version"] = deepcopy(version)
        version = PROFILE_SCHEMA_VERSION
    if version > PROFILE_SCHEMA_VERSION:
        raise PoiProfileVersionError(f"POI profile schema version {version} is newer than supported version {PROFILE_SCHEMA_VERSION}")
    if version == PROFILE_SCHEMA_VERSION:
        result = dict(raw)
        result["schema_version"] = PROFILE_SCHEMA_VERSION
        for side in ("preview", "png"):
            entries = raw.get(side, {})
            if not isinstance(entries, Mapping):
                recovered[f"{PROFILE_SETTING_KEY}.{side}"] = deepcopy(entries)
                entries = {}
            result[side] = dict(entries)
            for view in PROFILE_VIEWS:
                result[side][view] = recover(entries.get(view, {}), side, view)
    else:
        result = {"schema_version": PROFILE_SCHEMA_VERSION, "preview": {}, "png": {}}
        retired = {"schema_version", "preview", "normal", "transit", "metro", "normal_png", "transit_png", "migration"}
        result.update({key: deepcopy(value) for key, value in raw.items() if key not in retired and key not in result})
        legacy = raw
        if version >= 2:
            migration = raw.get("migration", {})
            backup = migration.get("backup", {}) if isinstance(migration, Mapping) else {}
            legacy = backup.get("poi_profiles") if isinstance(backup, Mapping) else None
            if not isinstance(legacy, Mapping):
                legacy = {}
        seed = _flat_profile(values)
        for side in ("preview", "png"):
            for view in PROFILE_VIEWS:
                legacy_target = "preview" if side == "preview" else policy_target(side, view)
                historical = legacy.get(legacy_target, {})
                if not isinstance(historical, Mapping):
                    recovered[f"{PROFILE_SETTING_KEY}.legacy.{policy_target(side, view)}"] = deepcopy(historical)
                    historical = {}
                source = overlay_profile(seed, historical)
                if version >= 2:
                    source = overlay_profile(source, raw.get(view))
                if side == "png":
                    if "png_internal_buildings" not in source and "facility_children_enabled" in source:
                        source["png_internal_buildings"] = source["facility_children_enabled"]
                    source["distance_filters"] = historical.get("groups", {})
                result[side][view] = recover(source, side, view)
        flat = {k: deepcopy(v) for k, v in values.items() if k == "guir_poi_density"
                or k.endswith("_var") and ("merge" in k or "facility" in k)}
        if raw or flat:
            result["migration"] = {"from_schema": version, "backup": {
                "poi_profiles": deepcopy(raw), "flat_values": flat}}
    values[PROFILE_SETTING_KEY] = result
    if recovered:
        previous = values.get("poi_profiles_recovery", {})
        values["poi_profiles_recovery"] = {
            **(previous if isinstance(previous, Mapping) else {}), **deepcopy(recovered)}
    return values


def validate_poi_profile(profile: Mapping[str, Any], target: str) -> dict[str, Any]:
    """旧编辑器提交整份配置时，一次读取同时完成字段转换。"""
    invalid = {}
    result = normalize_poi_profile(profile, target, recovered=invalid)
    if invalid:
        field = next(iter(invalid))
        if field.endswith(".distance_m"):
            raise PoiProfileValidationError("合并距离必须为 0–500 米")
        raise PoiProfileValidationError(f"Invalid POI profile field: {field.lstrip('.')}")
    return result


def default_poi_visibility() -> dict[str, dict[str, bool]]:
    return {
        "icons": {group: True for group in POI_GROUPS},
        "names": {group: group in {"transit", "area"} for group in POI_GROUPS},
    }


def normalize_poi_visibility_snapshot(
    raw: Mapping[str, Any],
) -> dict[str, dict[str, bool]]:
    """校验共享的只读图标与名称可见性快照，不将其写入各输出目标配置。"""
    if not isinstance(raw, Mapping):
        raise ValueError("地点可见性快照必须是对象")
    result = default_poi_visibility()
    for channel, groups in result.items():
        supplied = raw.get(channel, {})
        if not isinstance(supplied, Mapping):
            raise ValueError(f"地点可见性快照缺少 {channel} 对象")
        for group in groups.keys() & supplied.keys():
            if not isinstance(supplied[group], bool):
                raise ValueError(f"地点可见性快照 {channel}.{group} 必须是布尔值")
            groups[group] = supplied[group]
    return result
