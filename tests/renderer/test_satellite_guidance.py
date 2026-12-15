"""WinUI satellite imagery sessions, manual overrides and selective restoration."""
import io

import pytest

from csmodernmap.cmm import DocumentSession
from csmodernmap.cmm.loader import load_document
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.winui_engine import EngineServer, LoopScheduler
from test_cmm11_archive import members, package


@pytest.fixture
def satellite_engine(tmp_path):
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path/'settings')
    backend.document = load_document(package(tmp_path/'city.cmm', members()))
    backend.session = DocumentSession(backend.document)
    backend.set_theme('modern')
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        yield backend, server
    finally:
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.parametrize('failure', ['stale', 'missing', 'texture', 'busy'])
def test_recommendations_fail_before_changing_theme_or_layers(satellite_engine, failure):
    backend, server = satellite_engine
    before = backend.layer_visibility.copy()
    visibility = backend.poi_visibility_snapshot()
    params = {'documentEpoch': 0, 'maxTextureSize': 4096, 'rememberSatelliteSettings': True}
    if failure == 'stale':
        params['documentEpoch'] = 99
    elif failure == 'missing':
        backend.document._satellite_info = None
        backend.document._satellite_png = None
    elif failure == 'texture':
        params['maxTextureSize'] = 2
    else:
        server._export.request_id = "active-export"
        server._export.format = "RMG"
    with pytest.raises((ValueError, RuntimeError)):
        server.dispatch('applySatelliteRecommendations', params)
    assert backend.theme_stem == 'modern'
    assert backend.layer_visibility == before
    assert backend.poi_visibility_snapshot() == visibility
    assert server._satellite_session is None


def satellite_switch(server, enabled, restore=None, epoch=0, *, exit_theme=None):
    return server.dispatch('setLayerVisibility', {
        'key': 'satellite', 'enabled': enabled, 'rememberSatelliteSettings': True,
        'restoreSatellite': restore, 'documentEpoch': epoch, 'exitTheme': exit_theme})


@pytest.mark.parametrize('manual_theme', [False, True])
def test_theme_entry_restores_only_untouched_settings(satellite_engine, manual_theme):
    backend, server = satellite_engine
    backend.layer_visibility.update(terrain=True, water=True, building=True)
    icons = backend.poi_visibility_snapshot()
    icons['icons'].update(transit=False, ordinary=False)
    backend.set_poi_visibility_snapshot(icons)
    server.dispatch('applySatelliteRecommendations', {'documentEpoch': 0, 'rememberSatelliteSettings': True})
    for enabled in (True, False):
        server.dispatch('setLayerVisibility', {'key': 'water', 'enabled': enabled})
    for enabled in (False, True):
        server.dispatch('setLabelChild', {'key': 'transit_icon', 'enabled': enabled})
    visibility = backend.poi_visibility_snapshot()
    visibility['names']['ordinary'] = not visibility['names']['ordinary']
    server.dispatch('setLabelChild', {'key': 'ordinary_icon_text', 'enabled': visibility['names']['ordinary']})
    if manual_theme:
        for theme in ('modern', 'satellite'):
            server.dispatch('setTheme', {'theme': theme})
    assert satellite_switch(server, False) == {'needsSatelliteExitChoice': True}
    satellite_switch(server, False, restore=True)
    assert backend.theme_stem == ('satellite' if manual_theme else 'modern')
    assert not backend.layer_visibility['water']
    assert backend.layer_visibility['building'] and backend.layer_visibility['terrain']
    assert backend.poi_visibility_snapshot() == {
        **icons, 'icons': {**icons['icons'], 'transit': True}, 'names': visibility['names']}


def test_open_document_clears_restore_and_rejects_stale_choice(satellite_engine, monkeypatch):
    backend, server = satellite_engine
    backend.layer_visibility['terrain'] = True
    satellite_switch(server, True)
    assert satellite_switch(server, False) == {'needsSatelliteExitChoice': True}
    monkeypatch.setattr(backend, 'open_file', lambda path, callbacks, *, on_read_error: True)
    server.dispatch('openDocument', {'path': 'another.cmm'})
    with pytest.raises(RuntimeError):
        satellite_switch(server, False, restore=True)
    assert not satellite_switch(server, False, epoch=1)['layers']['satellite']
    assert not backend.layer_visibility['terrain']
