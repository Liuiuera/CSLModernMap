"""WinUI satellite imagery sessions, manual overrides and selective restoration."""
import io
import json
import os
from pathlib import Path
import subprocess
from xml.etree import ElementTree

import pytest

from csmodernmap.cmm import DocumentSession
from csmodernmap.cmm.loader import load_document
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.satellite_image import COVERING_LAYERS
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


@pytest.mark.parametrize('optional', [(False, True, False), (True, False, True)])
def test_recommendations_apply_only_explicit_layers_and_persist(satellite_engine, optional):
    backend, server = satellite_engine
    backend.layer_visibility.update({key: True for key in COVERING_LAYERS})
    backend.layer_visibility.update(zip(('railway', 'metro', 'traffic'), optional))
    backend.layer_visibility.update(road=False, label=False)
    visibility = backend.poi_visibility_snapshot()
    visibility['icons'] = {group: False for group in visibility['icons']}
    backend.set_poi_visibility_snapshot(visibility)
    names = visibility['names'].copy()
    before = backend.layer_visibility.copy()
    satellite_switch(server, True)
    assert backend.layer_visibility == {**before, 'satellite': True, 'terrain': False}
    assert backend.theme_stem == 'modern'
    result = server.dispatch('applySatelliteRecommendations', {'documentEpoch': 0, 'maxTextureSize': 4096, 'rememberSatelliteSettings': True})
    assert backend.theme_stem == 'satellite'
    assert all(backend.layer_visibility[key] for key in ('satellite', 'road', 'poi', 'label'))
    assert not any(backend.layer_visibility[key] for key in COVERING_LAYERS)
    assert tuple(backend.layer_visibility[key] for key in ('railway', 'metro', 'traffic')) == optional
    assert all(backend.poi_visibility_snapshot()['icons'].values())
    assert backend.poi_visibility_snapshot()['names'] == names
    assert result['mapLayers'] == backend.map_layer_visibility()
    backend.save_settings_now()
    reopened = GuirBackend(LoopScheduler(), settings_dir=backend._settings_dir)
    try:
        assert reopened.theme_stem == 'satellite'
        assert reopened.layer_visibility['road'] and reopened.layer_visibility['label']
        assert not any(reopened.layer_visibility[key] for key in COVERING_LAYERS)
        assert tuple(reopened.layer_visibility[key] for key in ('railway', 'metro', 'traffic')) == optional
    finally:
        reopened.close()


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


@pytest.mark.parametrize('terrain', [False, True])
@pytest.mark.parametrize('recommend', [False, True])
def test_layer_entry_and_restore(satellite_engine, terrain, recommend):
    backend, server = satellite_engine
    backend.layer_visibility.update(terrain=terrain, water=True, road=False)
    icons = backend.poi_visibility_snapshot()
    icons['icons']['ordinary'] = False
    backend.set_poi_visibility_snapshot(icons)
    original = backend.layer_visibility.copy()
    assert satellite_switch(server, True)['layers'] == {**original, 'satellite': True, 'terrain': False}
    if recommend:
        server.dispatch('applySatelliteRecommendations', {'documentEpoch': 0, 'rememberSatelliteSettings': True})
    exit_result = satellite_switch(server, False)
    if terrain or recommend:
        assert exit_result == {'needsSatelliteExitChoice': True}
        assert backend.layer_visibility['satellite']
        satellite_switch(server, False, restore=True)
    else:
        assert not exit_result['layers']['satellite']
    assert backend.layer_visibility == original
    assert backend.poi_visibility_snapshot() == icons
    assert backend.theme_stem == 'modern'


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


def test_keep_and_new_session(satellite_engine):
    backend, server = satellite_engine
    backend.layer_visibility.update(terrain=True, water=True)
    server.dispatch('applySatelliteRecommendations', {'documentEpoch': 0, 'rememberSatelliteSettings': True})
    current = backend.layer_visibility.copy()
    visibility = backend.poi_visibility_snapshot()
    assert satellite_switch(server, False) == {'needsSatelliteExitChoice': True}
    satellite_switch(server, False, restore=False)
    assert backend.layer_visibility == {**current, 'satellite': False}
    assert backend.theme_stem == 'satellite' and backend.poi_visibility_snapshot() == visibility
    satellite_switch(server, True)
    assert not satellite_switch(server, False)['layers']['satellite']


def test_terrain_stays_locked_when_satellite_theme_is_changed(satellite_engine):
    backend, server = satellite_engine
    backend.layer_visibility['terrain'] = True
    server.dispatch('applySatelliteRecommendations', {'documentEpoch': 0, 'rememberSatelliteSettings': True})
    switched = server.dispatch('setTheme', {'theme': 'modern'})['snapshot']
    assert switched['theme'] == 'modern' and switched['layers']['satellite']
    with pytest.raises(ValueError, match="Terrain visibility is locked"):
        server.dispatch('setLayerVisibility', {'key': 'terrain', 'enabled': True})
    assert not backend.layer_visibility['terrain']
    assert satellite_switch(server, False) == {'needsSatelliteExitChoice': True}
    satellite_switch(server, False, restore=True)
    assert backend.layer_visibility['terrain']
    for enabled in (False, True):
        assert server.dispatch('setLayerVisibility', {'key': 'terrain', 'enabled': enabled})['layers']['terrain'] is enabled


@pytest.mark.parametrize('restore', [False, True])
def test_exit_to_selected_theme_preserves_manual_layers(satellite_engine, restore):
    backend, server = satellite_engine
    backend.layer_visibility.update(terrain=True, water=True)
    server.dispatch('applySatelliteRecommendations', {'documentEpoch': 0, 'rememberSatelliteSettings': True})
    for enabled in (True, False):
        server.dispatch('setLayerVisibility', {'key': 'water', 'enabled': enabled})

    assert satellite_switch(server, False, exit_theme='dark') == {'needsSatelliteExitChoice': True}
    assert backend.theme_stem == 'satellite' and backend.layer_visibility['satellite']
    result = satellite_switch(server, False, restore, exit_theme='dark')
    assert backend.theme_stem == 'dark'
    assert not result['layers']['satellite'] and not result['layers']['water']
    assert result['layers']['terrain'] is restore
    assert server._satellite_session is None


def test_exit_to_selected_theme_needs_no_choice_for_theme_alone(satellite_engine):
    backend, server = satellite_engine
    params = {'documentEpoch': 0, 'rememberSatelliteSettings': True}
    server.dispatch('applySatelliteRecommendations', params)
    satellite_switch(server, False, restore=False, exit_theme='modern')
    server.dispatch('applySatelliteRecommendations', params)
    assert server._satellite_session.restore_values() == {'theme': 'modern'}

    result = satellite_switch(server, False, exit_theme='dark')
    assert not result['layers']['satellite'] and backend.theme_stem == 'dark'


def test_poi_master_and_pending_manual_edits_survive_recommendations(satellite_engine):
    backend, server = satellite_engine
    backend.layer_visibility.update(terrain=True, water=True)
    icons = backend.poi_visibility_snapshot()
    icons['icons'] = dict.fromkeys(icons['icons'], False)
    backend.set_poi_visibility_snapshot(icons)
    satellite_switch(server, True)
    server.dispatch('applySatelliteRecommendations', {'documentEpoch': 0, 'rememberSatelliteSettings': True})
    assert not backend.layer_visibility['terrain']
    for enabled in (False, True):
        server.dispatch('setLayerVisibility', {'key': 'poi', 'enabled': enabled})
    satellite_switch(server, False, restore=True)
    assert backend.layer_visibility['terrain'] and backend.layer_visibility['water']
    assert all(backend.poi_visibility_snapshot()['icons'].values())


@pytest.mark.parametrize('available', [False, True])
def test_theme_only_keeps_layers(satellite_engine, available):
    backend, server = satellite_engine
    if not available:
        backend.document._satellite_info = backend.document._satellite_png = None
    backend.layer_visibility['terrain'] = True
    before = backend.layer_visibility.copy()
    result = server.dispatch('setTheme', {'theme': 'satellite'})['snapshot']
    assert result['theme'] == 'satellite' and result['layers'] == before
    assert result['satelliteAvailable'] == available
    assert server._satellite_session is None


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


@pytest.mark.parametrize('recommend', [False, True])
def test_client_without_restore_dialog_can_close_satellite(satellite_engine, recommend):
    backend, server = satellite_engine
    backend.split_map_symbols = True
    backend.layer_visibility['terrain'] = True
    server.dispatch('setLayerVisibility', {'key': 'satellite', 'enabled': True, 'documentEpoch': 0})
    assert backend.layer_visibility['terrain']
    if recommend:
        server.dispatch('applySatelliteRecommendations', {'documentEpoch': 0})
    result = server.dispatch('setLayerVisibility', {'key': 'satellite', 'enabled': False, 'documentEpoch': 0})
    assert result['layers']['satellite'] is False
    assert result['layers']['terrain'] is (not recommend)
    assert server._satellite_session is None


def test_split_map_symbol_switches_restore_only_untouched_values(satellite_engine):
    backend, server = satellite_engine
    backend.split_map_symbols = True
    backend.set_map_symbol_visibility({'poi': False, 'poi_text': False})
    server.dispatch('applySatelliteRecommendations', {'documentEpoch': 0, 'rememberSatelliteSettings': True})
    assert backend.map_symbol_visibility() == {'poi': True, 'poi_text': True}
    for enabled in (False, True):
        server.dispatch('setLabelChild', {'key': 'poi_text', 'enabled': enabled})
    satellite_switch(server, False, restore=True)
    assert backend.map_symbol_visibility() == {'poi': False, 'poi_text': True}

@pytest.mark.skipif(os.environ.get('CSLMM_NATIVE_SATELLITE_TEST') != '1',
                    reason='opt-in Windows App SDK and WebView2 check')
def test_native_satellite_dialogs(tmp_path):
    from theme_editor_fixture import theme_editor_document

    root = Path(__file__).resolve().parents[2]
    renderer = root / 'dev/CSLModernMapRenderer'
    # Compile the check with the real application XAML and satellite resources.
    project = ElementTree.Element('Project')
    ElementTree.SubElement(ElementTree.SubElement(project, 'ItemGroup'), 'Compile',
                           Include=str(root / 'tests/winui-native/SatelliteChecks.cs'))
    targets = tmp_path / 'SatelliteChecks.targets'
    ElementTree.ElementTree(project).write(targets, encoding='utf-8')
    output = tmp_path / 'app'
    subprocess.run(['dotnet', 'build', str(renderer / 'winui/CSLModernMapWinUI.csproj'),
                    '-c', 'SatelliteChecks', '-o', str(output),
                    '-p:StartupObject=RibbonChecks.SatelliteChecks',
                    f'-p:CustomAfterMicrosoftCommonTargets={targets}'], check=True)
    entries = members()
    city = theme_editor_document().to_dict()
    city.update(schema_version='cmm1.1', satellite={'world_bounds_xz': [0, 0, 1280, 1280]})
    entries['city.json'] = json.dumps(city)
    source = package(tmp_path / 'city.cmm', entries)
    settings = tmp_path / 'native-settings'
    settings.mkdir()
    result = subprocess.run([str(output / 'CSLModernMapRenderer.exe'), str(source), str(renderer)],
                            env={**os.environ, 'CSLMM_USER_DATA_DIR': str(settings),
                                 'WEBVIEW2_USER_DATA_FOLDER': str(tmp_path / 'WebView2')}, timeout=360)
    log = (settings / 'satellite-checks.log').read_text(encoding='utf-8')
    assert result.returncode == 0 and log.endswith('PASS\n'), log
