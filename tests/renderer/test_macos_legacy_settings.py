import json
import io
import plistlib
import subprocess
from types import SimpleNamespace

import pytest

from csmodernmap import _paths, guir_backend, i18n
from csmodernmap.guir_backend import GuirBackend


@pytest.mark.parametrize("languages, expected", [
    (["en-US"], "en"),
    (["zh-Hans-CN"], "zh-CN"),
    (["zh-Hant-HK"], "zh-TW"),
    (["ja-JP"], "ja"),
    (["nl-NL", "de-DE", "en-US"], "de"),
    (["pt-BR"], "pt-BR"),
])
def test_macos_first_launch_prefers_apple_languages(tmp_path, monkeypatch, languages, expected):
    monkeypatch.setattr(_paths.sys, "platform", "darwin")
    monkeypatch.setenv("CSLMM_NATIVE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("CSLMM_LANG", raising=False)
    monkeypatch.setattr(i18n.locale, "getlocale", lambda: (None, None))
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs:
                        plistlib.dumps({"AppleLanguages": languages, "AppleLocale": "zh_CN"}))
    assert i18n.detect_lang() == expected
    (tmp_path / "settings.json").write_text(json.dumps({"version": 3, "values": {"language": "fr"}}))
    assert i18n.detect_lang() == "fr"


def test_macos_system_language_fallback(monkeypatch):
    monkeypatch.setattr(_paths.sys, "platform", "darwin")
    monkeypatch.delattr("ctypes.windll", raising=False)
    monkeypatch.delenv("LANGUAGE", raising=False)
    monkeypatch.setattr(i18n.locale, "getlocale", lambda: ("en_US", "UTF-8"))

    def unavailable(*args, **kwargs):
        raise subprocess.TimeoutExpired("defaults", 3)

    monkeypatch.setattr(subprocess, "check_output", unavailable)
    assert i18n._system_locale_lang() == "en"


def test_macos_shared_directory_keeps_legacy_settings(tmp_path, monkeypatch):
    shared = tmp_path / "CSLModernMap"
    shared.mkdir()
    experimental = tmp_path / "CSLModernMap Native"
    experimental.mkdir()
    monkeypatch.setattr(_paths, "app_support_dir", lambda: shared)
    monkeypatch.setattr(guir_backend, "app_support_dir", lambda: shared)
    monkeypatch.setattr(_paths.sys, "platform", "darwin")
    monkeypatch.setenv("CSLMM_NATIVE_DATA_DIR", str(shared))
    monkeypatch.delenv("CSLMM_LANG", raising=False)

    def write(folder, values):
        raw = json.dumps({"version": 3, "values": values}).encode()
        (folder / "settings.json").write_bytes(raw)
        return raw

    original = write(shared, {"style_var": "modern", "language": "en",
                              "layer_railway": False, "unknown_user_key": 42})
    experimental_original = write(experimental, {"layer_railway": True})
    preferences = shared / "preferences"
    preferences.mkdir()
    write(preferences, {"language": "ja"})
    city = tmp_path / "old-city"
    city.mkdir()
    city_original = write(city, {"style_var": "modern", "layer_railway": True,
                                 "unknown_user_key": 23})
    new_city = tmp_path / "new-city"
    new_city.mkdir()
    assert _paths.user_data_dir() == shared
    assert _paths.application_settings_dir() == preferences
    assert i18n.detect_lang() == "ja"
    scheduler = SimpleNamespace(call_soon=lambda *_: 1, call_later=lambda *_: 1,
                                cancel=lambda *_: None)
    backend = GuirBackend(scheduler)
    try:
        assert backend._settings_dir == shared
        assert backend.layer_visibility["railway"] is False
        assert backend._settings["values"]["unknown_user_key"] == 42
        assert any(p.read_bytes() == original for p in
                   (shared / "theme-backups").glob("*/settings.json"))
        backend._switch_settings_dir_for_city(str(city / "map.cmm"))
        assert backend._settings_dir == city
        assert backend.layer_visibility["railway"] is True
        assert backend._settings["values"]["unknown_user_key"] == 23
        assert any(p.read_bytes() == city_original for p in
                   (city / "theme-backups").glob("*/settings.json"))
        backend._switch_settings_dir_for_city(str(new_city / "map.cmm"))
        assert backend._settings_dir == shared
        assert backend.layer_visibility["railway"] is False
        assert not (new_city / "settings.json").exists()
        assert (experimental / "settings.json").read_bytes() == experimental_original
    finally:
        backend.close()


def test_explicit_test_directory_stays_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(_paths.sys, "platform", "darwin")
    monkeypatch.setenv("CSLMM_NATIVE_DATA_DIR", str(tmp_path))
    assert _paths.application_settings_dir() == tmp_path
    assert _paths.user_data_dir() == tmp_path


def test_windows_ignores_macos_data_directory(tmp_path, monkeypatch):
    native = tmp_path / "macos"
    windows = tmp_path / "windows"
    monkeypatch.setattr(_paths.sys, "platform", "win32")
    monkeypatch.setenv("CSLMM_NATIVE_DATA_DIR", str(native))
    monkeypatch.setenv("CSLMM_USER_DATA_DIR", str(windows))
    assert _paths.application_settings_dir() == windows
    assert _paths.user_data_dir() == windows


def test_text_icon_contract_matches_host_and_view(tmp_path, monkeypatch):
    from csmodernmap.winui_engine import EngineServer, TEXT_ICON_FIELDS, EXTENDED_TEXT_ICON_FIELDS

    scheduler = SimpleNamespace(call_soon=lambda *_: 1, call_later=lambda *_: 1,
                                cancel=lambda *_: None)
    for enabled in (False, True):
        monkeypatch.setenv("CSLMM_SPLIT_MAP_SYMBOLS", "1" if enabled else "0")
        backend = GuirBackend(scheduler, settings_dir=tmp_path / str(enabled))
        server = EngineServer(io.StringIO(), io.StringIO(), backend)
        try:
            model = server.dispatch("getTextIconSettings", {"target": "normal"})
            expected = EXTENDED_TEXT_ICON_FIELDS if enabled else TEXT_ICON_FIELDS
            assert set(model["fields"]) == set(model["defaults"]) == set(expected)
            assert ("enabled" in model) is not enabled
            assert ("mapSymbolVisibility" in model) is enabled
            assert ("label.outline.park" in model["fields"]) is enabled
            assert not {"options", "optionDefaults", "optionSchema"} & model.keys()
            transit = server.dispatch("getTextIconSettings", {"target": "transit"})
            assert set(transit["fields"]) == set(transit["defaults"]) == {
                "poi.game_names", "poi.set", "poi.size", "poi.font", "poi.name_size",
                "poi.name_stroke", "poi.name_stroke_width"}
            assert not {"enabled", "mapSymbolVisibility"} & transit.keys()
            options = {"stations", "facilities_enabled", "station_name_placement", "station_name_size"}
            assert set(transit["options"]) == set(transit["optionDefaults"]) == options
            assert set(transit["optionSchema"]) == (options if enabled else {"station_name_size"})
            for form in (model, transit):
                assert ("profile" in form) is enabled
                assert ("profileDefaults" in form) is enabled
        finally:
            backend.close()
            server._preview_files.cleanup()


def test_split_map_display_retains_name_preferences_for_preview_and_png(tmp_path, monkeypatch):
    from csmodernmap.gui_render_worker import _build_normal_renderer
    from csmodernmap.winui_engine import EngineServer, LoopScheduler

    monkeypatch.setenv("CSLMM_SPLIT_MAP_SYMBOLS", "1")
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        saved = backend.poi_visibility_snapshot()
        saved["icons"]["facility"] = False
        saved["names"]["facility"] = True
        backend.set_poi_visibility_snapshot(saved)
        server.dispatch("setLabelChild", {"key": "poi", "enabled": False, "documentEpoch": 0})
        server.dispatch("setLabelChild", {"key": "poi_text", "enabled": True, "documentEpoch": 0})
        theme = backend.preview_theme(map_symbols=True)
        assert theme["poiVisibility"] == {**saved, "textOnly": True}
        assert not backend.map_layer_visibility()["poi"]
        assert backend.preview_theme(map_symbols=False)["poiVisibility"] == saved

        job = backend._build_job(2048)
        backend._attach_poi_render_config(job, "normal_png")
        renderer = _build_normal_renderer(job["ui"], job["style"], job["layers"], job["size"], "normal")
        cfg = renderer.style.data["poi_icons"]
        assert cfg["text_only"] is True
        assert cfg["visibility_snapshot"] == saved

        server.dispatch("setLabelChild", {"key": "poi_text", "enabled": False, "documentEpoch": 0})
        server.dispatch("setLabelChild", {"key": "poi", "enabled": True, "documentEpoch": 0})
        icons_only = backend.preview_theme(map_symbols=True)["poiVisibility"]
        assert icons_only["icons"] == saved["icons"]
        assert not any(icons_only["names"].values()) and not icons_only["textOnly"]
        assert backend.poi_visibility_snapshot() == saved
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_macos_sidebar_resets_only_requested_fields_with_current_revision(tmp_path):
    from csmodernmap.winui_engine import EngineServer, LoopScheduler

    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        state = server.dispatch("getSnapshot", {})
        initial = state["fields"]
        server.dispatch("resetFields", {"documentEpoch": 0, "settingsRevision": state["themeRevision"],
                        "keys": ["label.stroke_width.stop", "label.stroke_color.stop", "watermark.position",
                                 "watermark.text", "watermark.opacity", "transport.stations", "road.names"]})
        assert server.themes.revision() == state["themeRevision"]
        server.dispatch("setField", {"key": "road.names", "value": not initial["road.names"]})
        server.dispatch("setField", {"key": "road.tunnel", "value": not initial["road.tunnel"]})
        server.dispatch("setField", {"key": "label.color.road", "value": "#010203"})
        state = server.dispatch("getSnapshot", {})
        request = {"documentEpoch": state["documentEpoch"], "settingsRevision": state["themeRevision"],
                   "keys": ["road.names", "road.tunnel"]}
        with pytest.raises(RuntimeError):
            server.dispatch("resetFields", {**request, "documentEpoch": -1})
        server.dispatch("resetFields", request)
        after = server.dispatch("getSnapshot", {})
        assert after["fields"]["road.names"] == initial["road.names"]
        assert after["fields"]["road.tunnel"] == initial["road.tunnel"]
        assert after["fields"]["label.color.road"] == "#010203"
        with pytest.raises(RuntimeError):
            server.dispatch("resetFields", {**request, "keys": ["label.color.road"]})
        server.dispatch("resetFields", {**request, "settingsRevision": after["themeRevision"],
                                        "keys": ["label.color.road", "label.size.road"]})
        assert backend.field_value("label.color.road") == initial["label.color.road"]
        for key, value in (("transport.stations", False), ("watermark.position", "br"), ("watermark.opacity", 70)):
            server.dispatch("setField", {"key": key, "value": value})
            assert backend.field_value(key) == value
        server.dispatch("resetFields", {**request, "settingsRevision": server.themes.revision(),
                                        "keys": ["transport.stations", "watermark.position", "watermark.opacity"]})
        for key in ("transport.stations", "watermark.position", "watermark.opacity"):
            assert backend.field_value(key) == initial[key]
    finally:
        server.samples.close()
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.parametrize("split", [False, True])
def test_sidebar_excludes_unbound_shortcuts_and_preserves_hidden_theme_data(tmp_path, monkeypatch, split):
    from csmodernmap.winui_engine import EngineServer, LoopScheduler

    monkeypatch.setenv("CSLMM_SPLIT_MAP_SYMBOLS", "1" if split else "0")
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        retired = {
            "theme", "size", "range", "rotation", "quality", "transport.font",
            "metro.names", "metro.language", "metro.palette", "metro.title",
            "edit.filter", "edit.snap", "edit.connected", "edit.lock", "edit.name",
            "edit.offset_x", "edit.offset_y", "edit.width", "edit.color",
            "view.sidebar", "view.info", "view.status", "view.grid", "view.rulers",
            "label.size", "label.color", "label.outline", "building.shadow",
        }
        state = server.dispatch("getSnapshot", {})
        for group in ("fields", "fieldSchema"):
            assert retired.isdisjoint(state[group])
            assert {"label.size.road", "label.color.road", "label.outline.road",
                    "transport.names", "transport.mask", "land_use.grid"} <= state[group].keys()
        assert state["fieldSchema"]["label.outline.road"]["path"] == "labels.road.stroke_width"
        for key in retired:
            with pytest.raises(ValueError, match="Unknown field"):
                server.dispatch("setField", {"key": key, "value": False})
        assert server.themes.revision() == state["themeRevision"]

        shadow = backend.current_style_data()["buildings"]["shadow"]
        server.dispatch("setField", {"key": "building.border", "value": "#123456"})
        draft = server.dispatch("getThemeDraft", {})
        assert draft["data"]["buildings"]["shadow"] == shadow
        assert draft["data"]["buildings"]["border"] == "#123456"
    finally:
        server.samples.close()
        backend.close()
        server._preview_files.cleanup()
