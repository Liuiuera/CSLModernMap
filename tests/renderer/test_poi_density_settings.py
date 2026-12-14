"""Density edits share per-view profiles and preserve unrelated settings."""
import io
from types import SimpleNamespace

import pytest

from csmodernmap.guir_backend import GuirBackend
from csmodernmap.poi_profiles import DENSITY_TIERS, normalize_poi_profiles
from csmodernmap.winui_engine import EngineServer


@pytest.fixture
def density_server(tmp_path):
    scheduler = SimpleNamespace(call_soon=lambda *_: 1, call_later=lambda *_: 1,
                                cancel=lambda *_: None)
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    backend.document = object()
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    server._document_epoch = 7
    try:
        yield server
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_merge_policy_can_restore_group_defaults(density_server):
    server = density_server
    target = {"documentEpoch": 7, "side": "png", "view": "normal"}
    defaults = server.dispatch("getPoiPolicy", target)["defaults"]["groups"]["ordinary"]
    for values in ({"merge_enabled": False, "distance_m": 75}, defaults):
        changes = {f"groups.ordinary.{key}": value for key, value in values.items()}
        server.dispatch("setPoiPolicy", {**target, "changes": changes})
        profile = server.dispatch("getPoiPolicy", target)["profile"]
        assert profile["groups"]["ordinary"] == values


@pytest.mark.parametrize("target", ["normal_png", "transit_png"])
def test_density_edit_preserves_other_fields_and_the_other_view(density_server, target):
    server = density_server
    backend = server.backend
    original = backend.get_poi_profile(target)
    original["groups"]["ordinary"]["distance_m"] = 73
    backend.set_poi_profile(target, original)
    view = target.removesuffix("_png")
    other = "transit" if target == "normal_png" else "normal"
    other_before = backend.get_poi_profile(other)
    for tier in DENSITY_TIERS:
        result = server.dispatch("setPoiPolicy", {
            "side": "png", "view": view, "changes": {"density_tier": tier}, "documentEpoch": 7})
        assert result["profile"] == {**original, "density_tier": tier}
        assert backend.get_poi_profile(other) == other_before
        saved = normalize_poi_profiles(backend._collect_settings_values())
        assert saved["poi_profiles"]["png"][other] == other_before
        assert backend.get_poi_profile(target)["density_tier"] == tier
    result = server.dispatch("setPoiPolicy", {
        "side": "png", "view": view, "changes": {"density_enabled": False}, "documentEpoch": 7})
    assert not result["profile"]["density_enabled"]
    assert result["profile"]["density_tier"] == DENSITY_TIERS[-1]


@pytest.mark.parametrize("key,value,epoch,busy", [
    ("density_tier", "unknown", 7, False),
    ("density_enabled", "false", 7, False),
    ("children_min_zoom", False, 7, False),
    ("density_tier", "very_sparse", 6, False),
])
def test_rejected_density_edit_does_not_change_profile(density_server, key, value, epoch, busy):
    server = density_server
    before = server.backend.get_poi_profile("normal")
    server._external_busy = busy
    with pytest.raises((ValueError, RuntimeError)):
        server.dispatch("setPoiPolicy", {
            "side": "png", "view": "normal", "changes": {key: value}, "documentEpoch": epoch})
    assert server.backend.get_poi_profile("normal") == before
