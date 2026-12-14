"""Regression checks for the desktop hot paths, independent of GUI runtimes."""
import io
from unittest.mock import Mock

from PIL import Image
import pytest

from csmodernmap import artwork_capture, settings_store
from csmodernmap.engine.protocol import LoopScheduler
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.winui_engine import EngineServer


@pytest.fixture
def backend(tmp_path):
    engine = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    try:
        yield engine
    finally:
        engine.close()


def test_snapshot_keeps_large_payloads_in_dedicated_queries(backend):
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    backend.facility_poi_catalog = Mock(return_value=[{"id": "park"}])
    backend._map_line_ids = [5, 9]
    backend.last_diagnostics = {"stats": {"rendered": 7}}
    try:
        snapshot = server.dispatch("getSnapshot", {})
        server.dispatch("hello", {"protocolVersion": 1.1})
        assert server.dispatch("getSnapshot", {}) == snapshot
        backend.facility_poi_catalog.assert_not_called()
        assert snapshot["mapTransitOptions"]["line_ids"] == [5, 9]
        assert {"transport.stations", "transport.station_names"} <= snapshot["fields"].keys()
        assert not {"merge", "diagnostics", "outputDir", "mapTransitTypes", "mapTransitLineIds",
                    "mapStations", "mapStationNames", "themeMigrationIssues"}.intersection(snapshot)
        assert server.dispatch("getFacilityCatalog", {})["facilities"] == [{"id": "park"}]
        backend.facility_poi_catalog.assert_called_once_with()
        assert server.dispatch("getDiagnostics", {})["details"] == backend.last_diagnostics
        assert server.dispatch("getExportProfile", {})["outputDir"] == backend.output_dir
    finally:
        server._preview_files.cleanup()


def test_same_values_and_idle_shutdown_never_write(tmp_path):
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    backend._write_settings = Mock(return_value=True)
    try:
        backend.set_rotation(str(backend.rotation) + "°")
        backend.set_output_profile("normal_png", backend.get_output_profile("normal_png"))
        backend.set_poi_visibility_snapshot(backend.poi_visibility_snapshot())
        backend.set_layer_visibility("label", backend.layer_visibility["label"])
        backend.set_size(backend.size)
        assert backend._pending_save.token is None
    finally:
        backend.close()
    backend._write_settings.assert_not_called()


def test_retired_ranges_are_removed_without_changing_output_settings(tmp_path):
    retired = {"range_var": "best3", "range_n": 3, "range_anchor": "busiest",
               "tile_ranges": {"cs2": {"tiles": 0, "anchor": "center"}}}
    settings_store.write_settings({**retired, "rotation_var": "90°", "unrelated": True}, tmp_path)
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    backend.close()
    values = settings_store.read_settings(tmp_path)["values"]
    assert retired.keys().isdisjoint(values)
    assert values["rotation_var"] == "90°" and values["unrelated"] is True


def test_pending_changes_flushed_once_on_close(tmp_path):
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    backend._write_settings = Mock(wraps=backend._write_settings)
    for i in range(10):
        backend.output_dir = str(tmp_path / str(i))
    backend.set_rotation(90)
    token = backend._pending_save.token
    backend.set_rotation(90)
    assert token is not None and backend._pending_save.token == token
    backend._write_settings.assert_not_called()
    backend.close()
    backend._write_settings.assert_called_once()
    values = settings_store.read_settings(tmp_path)["values"]
    assert values["rotation_var"] == "90°"
    assert values["output_dir"] == str(tmp_path / "9")


@pytest.mark.parametrize("first_success", [True, False])
def test_close_retries_only_failed_save(tmp_path, first_success):
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    backend._write_settings = Mock(side_effect=[first_success, True])
    backend.set_rotation(180)
    backend.save_settings_now()
    assert backend._pending_save.token is None
    backend.close()
    assert backend._write_settings.call_count == (1 if first_success else 2)


@pytest.mark.parametrize("size,encodes", [(4, 1), (8, 2)])
def test_draft_bitmap_only_reencodes_after_resize(monkeypatch, size, encodes):
    encoder = Mock(wraps=artwork_capture.image_resource)
    monkeypatch.setattr(artwork_capture, "image_resource", encoder)
    capture = artwork_capture.ArtworkCapture(draft=True)
    with Image.new("RGBA", (size, size), "red") as image:
        capture.image("mark", image, (0, 0, 4, 4))
    assert encoder.call_count == encodes
    assert next(iter(capture.resources.values()))["width"] == 4
    assert next(iter(capture.export_resources.values()))["width"] == size


def test_translation_only_loads_requested_language_and_fallback(monkeypatch):
    from csmodernmap import i18n

    # Use a fresh loader without invalidating other tests' shared translations.
    from functools import cache
    loader = cache(i18n._catalog.__wrapped__)
    monkeypatch.setattr(i18n, "_catalog", loader)
    missing = "test.nonexistent.language.key"
    assert i18n.tr_for("zh-CN", missing) == missing
    assert loader.cache_info().currsize == 1
    assert i18n.tr_for("xx", missing) == missing
    assert loader.cache_info().currsize == 2
    assert loader("en")._fallback is loader("zh-CN")
    for lang in i18n.AVAILABLE_LANGS:
        assert i18n.tr_for(lang, missing) == missing
    assert loader.cache_info().currsize == len(i18n.AVAILABLE_LANGS)


def test_failed_artwork_preferences_retry_in_original_directory(tmp_path):
    from csmodernmap.engine.artwork_config import save_artwork_preferences

    first = tmp_path / "A"
    second = tmp_path / "B"
    engine = GuirBackend(LoopScheduler(), settings_dir=first)
    engine._settings_dir_explicit = False
    writer = engine._write_settings
    engine._write_settings = Mock(return_value=False)
    try:
        assert not save_artwork_preferences(engine, "map", {"size": 42})
        engine._write_settings = Mock(wraps=writer)
        engine._switch_settings_dir_for_city(second / "city.cmm")
        assert not engine.artwork_preferences_warning
        assert settings_store.read_settings(first)["values"]["artwork_preferences"]["map"]["size"] == 42
    finally:
        engine.close()
    engine._write_settings.assert_called_once()
    assert not (second / "settings.json").exists()


@pytest.mark.parametrize("send_close", [True, False], ids=["close", "eof"])
def test_settings_flushed_before_worker_shutdown(tmp_path, send_close):
    raw = '{"id":1,"method":"close","params":{}}\n' if send_close else ""
    engine = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    server = EngineServer(io.StringIO(raw), io.StringIO(), engine)
    engine.output_dir = "pending"
    engine._write_settings = Mock(wraps=engine._write_settings)
    close = server.samples.close

    def check_saved():
        assert settings_store.read_settings(tmp_path)["values"]["output_dir"] == "pending"
        close()

    server.samples.close = check_saved
    assert server.run() == 0
    engine._write_settings.assert_called_once()


def test_delta_rejects_stale_document_but_accepts_legacy_call(backend):
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        params = {"key": "rotationDelta", "value": 90}
        with pytest.raises(RuntimeError):
            server.dispatch("setOutputOption", dict(params, documentEpoch=99))
        assert backend.rotation == 0
        server.dispatch("setOutputOption", dict(params, documentEpoch=0))
        server.dispatch("setOutputOption", params)
        assert backend.rotation == 180
    finally:
        server._preview_files.cleanup()
