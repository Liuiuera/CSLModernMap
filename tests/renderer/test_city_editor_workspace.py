"""城市编辑工作区的临时主题、配置接受及固定输出。"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from test_city_artwork import city_job
from test_transit_artwork import transit_job
from test_transit_artwork_backend import pump


def ready_scene(engine, monkeypatch):
    from csmodernmap.city_artwork import required_sources
    from csmodernmap.ui_contracts import ContextMode
    monkeypatch.setattr(engine, '_city_base_needs_rebuild', lambda *args: False)
    job, _, _ = engine._capture_output_snapshot(ContextMode.NORMAL, 'PNG', {'output': {'size': 512}})
    bundle = SimpleNamespace(scene_id='editor', revision=1,
        manifest={'sources': {source: 'ready' for source in required_sources(job['layers'], 'shade')}})
    engine._artwork_scene = (0, bundle)
    return bundle


@pytest.mark.parametrize('kind', ['normal', 'transit'])
@pytest.mark.parametrize('failure', ['false', 'oserror'])
def test_editor_preferences_write_failure_keeps_a_working_draft(city_job, transit_job, monkeypatch, kind, failure):
    from csmodernmap import guir_backend
    engine = city_job[0]
    backend = engine.backend
    if kind == 'transit':
        _, backend.document, backend.session = transit_job
    ready_scene(engine, monkeypatch)
    events = []
    engine.event = lambda name, data: events.append((name, data))
    save = guir_backend.save_settings

    def fail(*args):
        if failure == 'oserror':
            raise OSError('preferences directory is read-only')
        return False

    monkeypatch.setattr(guir_backend, 'save_settings', fail)
    answer = engine.dispatch('beginCityArtwork', {'documentEpoch': 0, 'operationId': 7,
        'kind': kind, 'longEdge': 512})
    assert answer['started']
    pump(engine, lambda: not engine._artwork_active)
    state = engine.dispatch('getCityArtworkState', {'documentEpoch': 0})
    assert state['active'] and engine.artwork_state.snapshot is not None
    assert backend.artwork_preferences(kind)['longEdge'] == 512
    assert backend.artwork_preferences_warning
    ready = [data for name, data in events if name == 'artworkReady']
    assert ready and backend.artwork_preferences_warning in ready[-1]['warnings']
    assert state['warnings'].count(backend.artwork_preferences_warning) == 1
    assert not any(name == 'artworkFailed' for name, _ in events)
    if kind == 'transit':
        engine.dispatch('setTransitOption', {'draft': True, 'key': 'line_label_size', 'value': 17})
        assert engine._draft_transit_options()['line_label_size'] == 17
        assert backend.artwork_preferences(kind)['transitChanges']['line_label_size'] == 17

    monkeypatch.setattr(guir_backend, 'save_settings', save)
    backend.save_settings_now()
    assert not backend.artwork_preferences_warning
    from csmodernmap.settings_store import load_settings
    saved = load_settings(backend._settings_dir)
    assert saved['values']['artwork_preferences'][kind]['longEdge'] == 512


def test_theme_migration_protection_keeps_editor_preferences_in_memory(city_job, monkeypatch):
    from csmodernmap import guir_backend
    backend = city_job[0].backend
    monkeypatch.setattr(backend, '_theme_migration_aborted', True)
    monkeypatch.setattr(guir_backend, 'save_settings', lambda *args: pytest.fail('Protected settings were overwritten'))
    assert not backend.save_artwork_preferences('normal', {'longEdge': 512})
    assert backend.artwork_preferences('normal')['longEdge'] == 512
    assert backend.artwork_preferences_warning


def test_temporary_theme_exports_without_persisting(city_job, monkeypatch, tmp_path):
    engine = city_job[0]
    ready_scene(engine, monkeypatch)
    original = deepcopy(engine.backend.current_style_data())
    revision = engine.theme_revision()
    engine.dispatch('beginCityArtwork', {'documentEpoch': 0, 'longEdge': 512})
    pump(engine, lambda: not engine._artwork_active)
    data = deepcopy(original)
    data['canvas']['background'] = '#123456'
    engine.dispatch('previewCityArtworkTheme', {'documentEpoch': 0, 'data': data})
    export = engine.export_artwork(tmp_path/'temporary.png', long_edge=256)
    pump(engine, lambda: not engine._artwork_active)
    assert export.result().endswith('temporary.png')
    assert engine.artwork_state.freeze().to_dict()['previewBase']['theme']['road']['background'] == '#123456'
    assert engine.backend.current_style_data() == original
    assert engine.theme_revision() == revision
    engine.dispatch('leaveCityArtwork', {'documentEpoch': 0})
    assert engine.backend.current_style_data() == original
    assert engine.dispatch('getCityArtworkState', {'documentEpoch': 0})['active'] is False


def test_edit_burst_delivers_last_revision_and_export_flushes_pending(city_job, monkeypatch, tmp_path):
    engine = city_job[0]
    ready_scene(engine, monkeypatch)
    start = {'documentEpoch': 0, 'longEdge': 512, 'incremental': True}
    frames = []
    engine.event = lambda name, data: frames.append((name, data))
    engine.dispatch('beginCityArtwork', start)
    pump(engine, lambda: not engine._artwork_active)
    engine.artwork_state.acknowledge((0, 1))
    style = deepcopy(engine.backend.current_style_data())
    for revision, color in enumerate(('#123456', '#654321', '#CCCCCC'), 2):
        style['buildings']['default'] = color
        state = engine.dispatch('previewCityArtworkTheme', {'documentEpoch': 0, 'data': style, 'debounce': True})
        assert state['scheduled'] and state['artworkRevision'] == revision
    assert [d['artworkRevision'] for n, d in frames if n == 'artworkRequested'] == [1]
    pump(engine, lambda: engine.artwork_state.snapshot.identity == (0, 4))
    assert [d['artworkRevision'] for n, d in frames if n == 'artworkRequested'] == [1, 4]
    patch = [d['artwork'] for n, d in frames if n == 'artworkReady'][-1]
    assert patch['baseRevision'] == 1 and patch['resources'] == {} and 'objects' not in patch
    full = engine.dispatch('getCityArtworkSnapshot', {'documentEpoch': 0, 'artworkRevision': 4})
    assert full['previewBase']['theme']['building']['fill'] == '#CCCCCC'
    engine.dispatch('updateCityArtwork', {'documentEpoch': 0, 'rotation': 90, 'debounce': True})
    engine.dispatch('refreshCityArtwork', {'documentEpoch': 0, 'debounce': True})
    output = engine.export_artwork(tmp_path/'rotated.png', long_edge=256)
    assert engine._city_edit_timer is None
    pump(engine, output.done)
    assert output.result().endswith('rotated.png')
    assert engine.artwork_state.freeze().to_dict()['job']['derive_params']['rotation'] == 90
    assert [d['artworkRevision'] for n, d in frames if n == 'artworkRequested'] == [1, 4, 6]


def test_configuration_is_atomic_and_independent_of_browse_rotation(city_job, monkeypatch):
    engine = city_job[0]
    ready_scene(engine, monkeypatch)
    previous_rotation = engine.backend.rotation
    density = {'density_enabled': True, 'density_tier': 'very_sparse'}
    saved = engine.backend.get_poi_profile('normal_png')
    frozen = {**saved, **density, 'overlap_avoidance': False}
    engine.backend.set_poi_profile('normal_png', frozen)
    engine.dispatch('beginCityArtwork', {'documentEpoch': 0, 'longEdge': 512, 'rotation': 90,
        'elementScale': 0.735,
        'region': {'bounds': [0, 0, 4000, 2000], 'source': 'selection'}})
    pump(engine, lambda: not engine._artwork_active)
    before = engine.dispatch('getCityArtworkState', {'documentEpoch': 0})
    assert before['config']['width'] == 512
    assert before['config']['height'] == 256
    assert before['config']['rotation'] == 90
    assert before['config']['elementScale'] == 0.735
    assert before['config']['poiProfile'] == frozen
    engine.backend.set_poi_profile('normal_png', saved)
    assert engine.backend.rotation == previous_rotation
    for invalid in ({'longEdge': 0}, {'rotation': 45}, {'longEdge': 1024.5},
                    {'region': {'source': 'selection', 'bounds': [1, 2, 1, 2]}}):
        with pytest.raises(ValueError):
            engine.dispatch('updateCityArtwork', {'documentEpoch': 0, **invalid})
        assert engine.dispatch('getCityArtworkState', {'documentEpoch': 0}) == before
    with pytest.raises(RuntimeError, match='changed'):
        engine.dispatch('updateCityArtwork', {'documentEpoch': 0, 'expectedRevision': 0, 'longEdge': 1024})
    engine.dispatch('updateCityArtwork', {'documentEpoch': 0, 'expectedRevision': before['revision'],
        'longEdge': 1024, 'rotation': 180, 'elementScale': 1.25})
    pump(engine, lambda: not engine._artwork_active)
    after = engine.dispatch('getCityArtworkState', {'documentEpoch': 0})
    assert after['revision'] > before['revision']
    assert after['config']['elementScale'] == 1.25
    assert after['config']['poiProfile'] == frozen
    updated = engine.dispatch('setDraftPoiPolicy', {'documentEpoch': 0, 'expectedRevision': after['revision'],
                              'changes': {'density_enabled': False}})
    assert updated['revision'] > after['revision']
    assert updated['config']['poiProfile'] == {**frozen, 'density_enabled': False}
    assert engine.backend.get_poi_profile('normal_png') == saved
    assert all(engine._city_draft['job']['poi_profile'][key] == value
               for key, value in updated['config']['poiProfile'].items())
    assert (after['config']['width'], after['config']['height']) == (512, 1024)
    assert after['config']['region'] == before['config']['region']
    assert engine.backend.rotation == previous_rotation


def test_prepare_period_export_keeps_original_revision_after_edit(city_job, monkeypatch, tmp_path):
    engine = city_job[0]
    bundle = ready_scene(engine, monkeypatch)
    bundle.manifest['sources'].pop('water')
    monkeypatch.setattr(engine.backend, 'compile_preview_scene', lambda *args, **kw: True)
    engine.dispatch('beginCityArtwork', {'documentEpoch': 0, 'longEdge': 512, 'rotation': 0,
        'region': {'source': 'selection', 'bounds': [0, 0, 4000, 2000]}})
    first_revision = engine._city_draft['revision']
    assert engine.dispatch('exportCityArtwork', {'documentEpoch': 0, 'expectedRevision': first_revision,
        'target': str(tmp_path/'original.png'), 'longEdge': 256})['started']
    assert not engine._artwork_active
    engine.dispatch('updateCityArtwork', {'documentEpoch': 0, 'expectedRevision': first_revision,
        'longEdge': 1024, 'rotation': 90})
    second_revision = engine._city_draft['revision']
    assert second_revision > first_revision
    bundle.manifest['sources']['water'] = 'ready'
    engine._scene_ready(bundle, 'http://localhost/manifest.json')
    pump(engine, lambda: not engine._artwork_active)
    from PIL import Image
    with Image.open(tmp_path/'original.png') as image:
        assert image.size == (128, 256)
    assert engine.artwork_state.freeze().identity == (0, second_revision)
    assert engine.artwork_state.freeze().to_dict()['job']['derive_params']['rotation'] == 90
    assert not engine._city_waiting_drafts


def test_alternate_theme_selection_and_save_do_not_require_global_switch(city_job, monkeypatch):
    engine = city_job[0]
    ready_scene(engine, monkeypatch)
    current = engine.backend.theme_stem
    alternative = next(theme['id'] for theme in engine.backend.theme_choices() if theme['id'] != current)
    draft = engine.dispatch('getThemeDraft', {'theme': alternative})
    assert draft['theme'] == alternative
    assert engine.backend.theme_stem == current
    engine.dispatch('beginCityArtwork', {'documentEpoch': 0, 'longEdge': 512})
    pump(engine, lambda: not engine._artwork_active)
    data = draft['data']
    data['name'] = 'Editor saved alternate'
    engine.dispatch('previewCityArtworkTheme', {'documentEpoch': 0, 'data': data, 'theme': alternative})
    pump(engine, lambda: not engine._artwork_active)
    assert engine._city_draft['job']['style'] == alternative
    assert engine.artwork_state.freeze().to_dict()['previewBase']['theme']['road']['background'] == data['canvas']['background']
    assert engine.backend.theme_stem == current
    result = engine.dispatch('commitThemeDraft', {'documentEpoch': 0, 'artwork': True,
        'theme': alternative, 'baseTheme': draft['baseTheme'], 'settingsRevision': draft['settingsRevision'],
        'data': data})
    assert result['saved']
    assert engine.backend.current_style_data()['name'] == 'Editor saved alternate'
    assert 'themeData' not in engine._city_draft


def test_transit_draft_stages_discards_and_saves_its_own_options(tmp_path, transit_job):
    from test_png_session_export import setup_engine
    engine, events = setup_engine(tmp_path / 'draft')
    backend = engine.backend
    _, backend.document, backend.session = transit_job
    engine._artwork_scene = (0, SimpleNamespace(scene_id='transit', revision=1, manifest={'sources': {}}))
    epoch = {'documentEpoch': 0}
    def enter():
        engine.dispatch('beginCityArtwork', {**epoch, 'kind': 'transit', 'longEdge': 512})
        pump(engine, lambda: not engine._artwork_active)
        assert engine.dispatch('getCityArtworkState', epoch)['config']['kind'] == 'transit'
        assert any(name == 'artworkReady' for name, _ in events)
    try:
        engine.dispatch('setTransitOption', {'map': True, 'key': 'line_label_size', 'value': 25})
        original_size = engine.transit_options()['line_label_size']
        enter()
        engine.dispatch('setTransitOption', {'draft': True, 'key': 'line_label_size', 'value': 17})
        assert engine.snapshot()['transitOptions']['line_label_size'] == 17
        engine.dispatch('leaveCityArtwork', epoch)
        assert engine.transit_options()['line_label_size'] == original_size
        enter()
        engine.dispatch('setTransitLines', {**epoch, 'draft': True, 'lineIds': []})
        engine.dispatch('refreshCityArtwork', epoch)
        pump(engine, lambda: not engine._artwork_active)
        assert not any(o['kind'] == 'polyline' for o in engine.artwork_state.freeze().to_dict()['objects'])
        engine.dispatch('setTransitOption', {'draft': True, 'key': 'line_label_size', 'value': 17})
        engine.dispatch('saveDraftTransitOptions', epoch)
        assert not engine.snapshot()['transitDraftChanged']
        engine.dispatch('leaveCityArtwork', epoch)
        assert engine.transit_options()['line_ids'] == []
        assert backend.map_transit_options()['line_ids'] is None
        from csmodernmap.guir_backend import GuirBackend
        restored = GuirBackend(backend.scheduler, settings_dir=tmp_path / 'draft')
        try:
            assert restored.map_transit_options()['line_label_size'] == 25
            assert restored.transit_options()['line_label_size'] == 17
        finally:
            restored.close()
    finally:
        backend.close()
        engine._preview_files.cleanup()


@pytest.mark.parametrize('encoding', ['archive', 'text', 'gzip'])
def test_open_map_remains_read_only_through_theme_and_output_edits(city_job, tmp_path, encoding):
    import gzip
    from csmodernmap.cmm import DocumentSession, MapDocument
    from csmodernmap.cmm.archive import write_archive
    from csmodernmap.guir_backend import GuirBackend
    from csmodernmap.winui_engine import LoopScheduler

    engine, _, _, _ = city_job
    backend = engine.backend
    path = tmp_path / ('city.cmm.gz' if encoding == 'gzip' else 'city.cmm')
    if encoding == 'archive':
        write_archive(backend.document, path)
    else:
        raw = backend.document.to_json().encode('utf-8')
        path.write_bytes(gzip.compress(raw) if encoding == 'gzip' else raw)
    source = path.read_bytes()
    backend.document = MapDocument.from_json(path)
    backend.session = DocumentSession(backend.document)
    backend.source_file = str(path)
    before = backend.field_value('building.default')
    params = {'documentEpoch': 0}
    engine.dispatch('setField', {'key': 'building.default', 'value': '#386294'})
    theme = backend.theme_stem
    for action, expected in [('undoEdit', before), ('redoEdit', '#386294')]:
        engine.dispatch(action, dict(params, settingsRevision=engine.theme_revision()))
        assert backend.field_value('building.default') == expected
    for kind, edge in [('normal', 1024), ('transit', 2048)]:
        backend.save_artwork_preferences(kind, {'sourceFile': str(path), 'longEdge': edge})
    for fmt in ('PNG', 'HTML'):
        with pytest.raises(ValueError, match='read-only'):
            engine.dispatch('export', dict(params, context='normal', format=fmt, target=str(path)))
    with pytest.raises(ValueError, match='read-only'):
        engine.export_artwork(path)
    with pytest.raises(ValueError, match='read-only'):
        engine.dispatch('exportThemeDraft', {'path': str(path), 'data': backend.current_style_data()})
    assert path.read_bytes() == source
    reopened = GuirBackend(LoopScheduler(), settings_dir=backend._settings_dir)
    try:
        reopened.source_file = str(path)
        assert reopened.theme_stem == theme and reopened.field_value('building.default') == '#386294'
        assert [reopened.artwork_preferences(kind)['longEdge'] for kind in ('normal', 'transit')] == [1024, 2048]
    finally:
        reopened.close()
