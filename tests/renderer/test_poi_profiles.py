"""Per-view settings: conflicts, missing fields, backups and edit validation."""
from copy import deepcopy
import math
import pytest
from csmodernmap.poi_profiles import (
    PROFILE_SETTING_KEY, PROFILE_SCHEMA_VERSION, PoiProfileValidationError,
    canonical_profile_target, default_poi_profile, default_poi_profiles,
    normalize_poi_profiles,
    normalize_poi_visibility_snapshot, validate_poi_profile,
)


def test_view_defaults_do_not_share_mutable_state():
    store = default_poi_profiles()
    assert store["schema_version"] == 4
    assert set(store) == {"schema_version", "preview", "png"}
    store["preview"]["normal"]["groups"]["ordinary"]["distance_m"] = 300
    assert store["preview"]["transit"]["groups"]["ordinary"]["distance_m"] == 24
    assert store["png"]["normal"]["groups"]["ordinary"]["distance_m"] == 24
    assert "children_min_zoom" not in store["png"]["normal"]
    assert "png_internal_buildings" not in store["preview"]["normal"]


def test_v1_restores_independent_records_before_flat_defaults():
    raw = {"unrelated": {"kept": True}, "guir_poi_density": "full",
           "building_merge_var": False, "building_merge_dist_var": "31.5",
           "transit_merge_dist_var": "92", PROFILE_SETTING_KEY: {
               "schema_version": 1, "extension": 7,
               "preview": {"density_enabled": False, "groups": {"ordinary": {"distance_m": 42}}},
               "normal_png": {"facility_children_enabled": True, "groups": {"ordinary": {
                   "distance_m": 123, "distance_filter_enabled": True}}},
               "transit_png": {"groups": {"transit": {"distance_m": 350}}}}}
    original = deepcopy(raw)
    migrated = normalize_poi_profiles(raw)
    store = migrated[PROFILE_SETTING_KEY]
    for profile in store["preview"].values():
        assert not profile["density_enabled"]
        assert profile["groups"]["ordinary"] == {"merge_enabled": False, "distance_m": 42}
        assert profile["groups"]["transit"]["distance_m"] == 92
    normal, transit = store["png"]["normal"], store["png"]["transit"]
    assert normal["png_internal_buildings"]
    assert normal["distance_filters"]["ordinary"] == {"distance_filter_enabled": True, "distance_m": 123}
    assert transit["groups"]["ordinary"]["distance_m"] == 31.5
    assert transit["groups"]["transit"]["distance_m"] == 350
    assert not transit["distance_filters"]["transit"]["distance_filter_enabled"]
    assert transit["density_tier"] == "dense"
    assert store["migration"]["backup"]["poi_profiles"] == original[PROFILE_SETTING_KEY]
    assert migrated["unrelated"] == raw["unrelated"]
    assert raw == original
    assert normalize_poi_profiles(migrated) == migrated


@pytest.mark.parametrize("version", [2, 3])
def test_shared_views_split_with_independent_backups_and_defaults(version):
    raw = {"schema_version": version, "normal": {"density_tier": "dense", "extension": "keep"},
           "transit": {"merge_enabled": False}, "metro": {"legacy": 2},
           "migration": {"backup": {"poi_profiles": {"schema_version": 1, "normal_png": {
               "groups": {"ordinary": {"distance_filter_enabled": True, "distance_m": 74}}}}}}}
    store = normalize_poi_profiles({PROFILE_SETTING_KEY: raw})[PROFILE_SETTING_KEY]
    for side in ("preview", "png"):
        assert store[side]["normal"]["density_tier"] == "dense"
        assert not store[side]["transit"]["merge_enabled"]
    assert store["png"]["normal"]["distance_filters"]["ordinary"]["distance_m"] == 74
    assert store["migration"]["backup"]["poi_profiles"] == raw


def test_flat_migration_and_current_schema_preserve_extensions_and_ignore_stale_flat_keys():
    values = normalize_poi_profiles({"guir_poi_density": "full", "building_merge_dist_var": "31.5"})
    store = values[PROFILE_SETTING_KEY]
    assert store["png"]["normal"]["groups"]["ordinary"]["distance_m"] == 31.5
    assert store["preview"]["normal"]["density_tier"] == "dense"
    store["png"]["normal"]["extension"] = {"nested": 1}
    values["building_merge_dist_var"] = "400"
    assert normalize_poi_profiles(values) == values


@pytest.mark.parametrize("target", ["normal", "transit", "transit_preview", "preview", "normal_png", "transit_png"])
@pytest.mark.parametrize("distance", [-1, math.nan, math.inf, 500.01, True, "bad"])
def test_explicit_invalid_merge_distance_is_rejected(target, distance):
    profile = default_poi_profile(target)
    profile["groups"]["ordinary"]["distance_m"] = distance
    with pytest.raises(PoiProfileValidationError, match="0–500"):
        validate_poi_profile(profile, target)


@pytest.mark.parametrize("distance", [0, 0.1, 75, 500])
def test_valid_distance_is_preserved(distance):
    profile = default_poi_profile("normal")
    profile["groups"]["ordinary"]["distance_m"] = distance
    assert validate_poi_profile(profile, "normal_png")["groups"]["ordinary"]["distance_m"] == distance


def test_future_schema_rejected_without_mutating_input():
    values = {PROFILE_SETTING_KEY: {"schema_version": PROFILE_SCHEMA_VERSION + 1}}
    original = deepcopy(values)
    with pytest.raises(ValueError, match="newer than supported"):
        normalize_poi_profiles(values)
    assert values == original


def test_broken_policy_recovers_independently_and_preserves_original_values():
    profiles = default_poi_profiles()
    profiles["png"]["transit"] = False
    profiles["preview"]["normal"]["groups"]["ordinary"]["distance_m"] = "broken"
    profiles["preview"]["normal"]["density_tier"] = "dense"
    profiles["preview"]["normal"]["extension"] = {"keep": 1}
    values = {PROFILE_SETTING_KEY: profiles}
    original = deepcopy(values)
    recovered = {}

    normalized = normalize_poi_profiles(values, recovered=recovered)

    assert normalized[PROFILE_SETTING_KEY]["png"]["transit"] == default_poi_profile("transit_png")
    normal = normalized[PROFILE_SETTING_KEY]["preview"]["normal"]
    assert normal["groups"]["ordinary"]["distance_m"] == 24
    assert normal["density_tier"] == "dense" and normal["extension"] == {"keep": 1}
    assert recovered == {"poi_profiles.png.transit": False,
                         "poi_profiles.preview.normal.groups.ordinary.distance_m": "broken"}
    assert normalized["poi_profiles_recovery"] == recovered
    assert values == original
    assert normalize_poi_profiles(normalized) == normalized


@pytest.mark.parametrize("raw", [False, None, [], {"schema_version": "broken", "png": False}])
def test_malformed_store_recovers_with_a_backup(raw):
    recovered = {}
    normalized = normalize_poi_profiles({PROFILE_SETTING_KEY: raw}, recovered=recovered)
    assert normalized[PROFILE_SETTING_KEY] == default_poi_profiles()
    assert recovered and normalized["poi_profiles_recovery"] == recovered


def test_aliases_resolve_to_the_same_view():
    for alias in ("preview", "normal_png", "selection", "random_spot", "map"):
        assert canonical_profile_target(alias) == "normal"
    assert canonical_profile_target("transit_png") == "transit"
    assert canonical_profile_target("metro") == "metro"


def test_visibility_snapshot_is_separate_complete_and_read_only() -> None:
    raw = {
        "icons": {"transit": True, "facility": False, "ordinary": True},
        "names": {"transit": False, "facility": False, "ordinary": True},
    }
    original = deepcopy(raw)

    result = normalize_poi_visibility_snapshot(raw)

    assert result == {key: {**group, "area": True} for key, group in raw.items()}
    assert raw == original
    for invalid in (
        {"names": None},
        {"icons": []},
        {"icons": {**raw["icons"], "ordinary": 1}, "names": raw["names"]},
    ):
        with pytest.raises(ValueError):
            normalize_poi_visibility_snapshot(invalid)
