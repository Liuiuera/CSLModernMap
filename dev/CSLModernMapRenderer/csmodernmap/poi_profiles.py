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


def normalize_poi_profile(profile: Mapping[str, Any] | None,
                          target: str) -> dict[str, Any]:
    result = default_poi_profile(target)
    raw = profile if isinstance(profile, Mapping) else {}
    for key, default in result.items():
        value = raw.get(key)
        if isinstance(default, bool):
            if isinstance(value, bool):
                result[key] = value
        elif key == "density_tier" and value in DENSITY_TIERS:
            result[key] = value
        elif key == "children_min_zoom":
            number = _valid_number(value, low=0, high=2)
            if number is not None:
                result[key] = number
    for section in ("groups", "distance_filters"):
        groups = raw.get(section)
        if not isinstance(groups, Mapping) or section not in result:
            continue
        for group, defaults in result[section].items():
            data = groups.get(group)
            if not isinstance(data, Mapping):
                continue
            for key in defaults:
                value = data.get(key)
                if key == "distance_m":
                    number = _valid_number(value, low=0, high=500)
                    if number is not None:
                        defaults[key] = number
                elif isinstance(value, bool):
                    defaults[key] = value
    return result


def overlay_profile(base, overrides):
    result = deepcopy(base)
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


def _recover_profile(raw, target, path, recovered):
    result = normalize_poi_profile(raw, target)
    if not isinstance(raw, Mapping):
        recovered[path] = deepcopy(raw)
        return result

    def inspect(source, defaults, prefix):
        for key, default in defaults.items():
            if key not in source:
                continue
            value, field = source[key], prefix + "." + key
            if isinstance(default, Mapping):
                if isinstance(value, Mapping):
                    inspect(value, default, field)
                else:
                    recovered[field] = deepcopy(value)
            elif isinstance(default, bool):
                if not isinstance(value, bool):
                    recovered[field] = deepcopy(value)
            elif isinstance(default, (int, float)):
                if _valid_number(value, low=0, high=2 if key == "children_min_zoom" else 500) is None:
                    recovered[field] = deepcopy(value)
            elif key == "density_tier" and value not in DENSITY_TIERS:
                recovered[field] = deepcopy(value)

    inspect(raw, result, path)
    return overlay_profile(raw, result)


def normalize_poi_profiles(settings_values: Mapping[str, Any] | None, *,
                           recovered: dict[str, Any] | None = None) -> dict[str, Any]:
    recovered = {} if recovered is None else recovered
    values = deepcopy(dict(settings_values or {}))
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
        result = overlay_profile(default_poi_profiles(), raw)
        result["schema_version"] = PROFILE_SCHEMA_VERSION
        for side in ("preview", "png"):
            if not isinstance(result[side], Mapping):
                recovered[f"{PROFILE_SETTING_KEY}.{side}"] = deepcopy(result[side])
                result[side] = default_poi_profiles()[side]
            for view in PROFILE_VIEWS:
                entry = result[side][view]
                result[side][view] = _recover_profile(entry, policy_target(side, view),
                    f"{PROFILE_SETTING_KEY}.{side}.{view}", recovered)
    else:
        result = default_poi_profiles()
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
                target = policy_target(side, view)
                historical = legacy.get("preview" if side == "preview" else target, {})
                if not isinstance(historical, Mapping):
                    recovered[f"{PROFILE_SETTING_KEY}.legacy.{target}"] = deepcopy(historical)
                    historical = {}
                source = overlay_profile(seed, historical)
                if version >= 2:
                    source = overlay_profile(source, raw.get(view))
                if side == "png":
                    if "png_internal_buildings" not in source and "facility_children_enabled" in source:
                        source["png_internal_buildings"] = source["facility_children_enabled"]
                    source["distance_filters"] = historical.get("groups", {})
                migrated = _recover_profile(source, target, f"{PROFILE_SETTING_KEY}.{side}.{view}", recovered)
                result[side][view] = overlay_profile(result[side][view], migrated)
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
    if not isinstance(profile, Mapping):
        raise PoiProfileValidationError("成图设置必须是对象")
    defaults = default_poi_profile(target)
    for key, default in defaults.items():
        if isinstance(default, bool) and key in profile and not isinstance(profile[key], bool):
            raise PoiProfileValidationError(f"{key} 必须是布尔值")
    groups = profile.get("groups", {})
    if not isinstance(groups, Mapping):
        raise PoiProfileValidationError("成图设置的 groups 必须是对象")
    for group in POI_GROUPS:
        raw = groups.get(group, {})
        if not isinstance(raw, Mapping):
            raise PoiProfileValidationError(f"{group} 设置必须是对象")
        if "merge_enabled" in raw and not isinstance(raw["merge_enabled"], bool):
            raise PoiProfileValidationError(f"{group}.merge_enabled 必须是布尔值")
        if "distance_m" in raw and _valid_number(raw["distance_m"], low=0, high=500) is None:
            raise PoiProfileValidationError("合并距离必须为 0–500 米")
    if "distance_filters" in profile:
        filters = profile["distance_filters"]
        if not isinstance(filters, Mapping) or not set(filters) <= set(defaults.get("distance_filters", {})):
            raise PoiProfileValidationError("Invalid PNG distance filters")
        for group in filters.values():
            if (not isinstance(group, Mapping)
                    or not isinstance(group.get("distance_filter_enabled", False), bool)
                    or _valid_number(group.get("distance_m", 150), low=0, high=500) is None):
                raise PoiProfileValidationError("Invalid PNG distance filter")
    if "children_min_zoom" in profile and _valid_number(profile["children_min_zoom"], low=0, high=2) is None:
        raise PoiProfileValidationError("设施子项最小缩放必须为 0–2")
    if "density_tier" in profile and profile["density_tier"] not in DENSITY_TIERS:
        raise PoiProfileValidationError("未知的密度档位")
    return normalize_poi_profile(profile, target)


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
    defaults = default_poi_visibility()
    result: dict[str, dict[str, bool]] = {}
    for channel in ("icons", "names"):
        channel_values = raw.get(channel, defaults[channel])
        if not isinstance(channel_values, Mapping):
            raise ValueError(f"地点可见性快照缺少 {channel} 对象")
        result[channel] = {}
        for group in POI_GROUPS:
            value = channel_values.get(group, defaults[channel][group])
            if not isinstance(value, bool):
                raise ValueError(
                    f"地点可见性快照 {channel}.{group} 必须是布尔值")
            result[channel][group] = value
    return result
