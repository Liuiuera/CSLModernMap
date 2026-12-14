"""退出、晚到任务、固定导出与不可变操作计时。"""
import threading
from copy import deepcopy

import pytest

from test_artwork import sample
from test_city_artwork import city_job
from test_transit_artwork_backend import pump


@pytest.mark.parametrize('kind', ['normal', 'transit'])
@pytest.mark.parametrize('enabled', [False, True])
def test_draft_density_survives_refresh_without_changing_saved_profile(city_job, kind, enabled):
    engine = city_job[0]
    saved = engine.backend.get_poi_profile(kind)
    density = {'density_enabled': enabled, 'density_tier': 'extremely_sparse'}
    engine.backend.set_poi_profile(kind, {**saved, **density})
    config, rotation, job, canvas = engine._city_draft_job({'kind': kind, 'longEdge': 1024})
    engine.backend.set_poi_profile(kind, saved)
    previous = {'params': config, 'rotation': rotation, 'job': job, 'canvas': canvas}
    _, _, refreshed, _ = engine._city_draft_job({'longEdge': 2048}, previous)
    for snapshot in (job, refreshed):
        assert snapshot['poi_profile'] == {**saved, **density}
        assert {key: snapshot['ui']['poi_profile'][key] for key in density} == density
    assert engine.backend.get_poi_profile(kind) == saved
    _, _, next_draft, _ = engine._city_draft_job({'kind': kind, 'longEdge': 1024})
    assert next_draft['poi_profile'] == saved


def test_draft_density_rejects_retired_field(city_job):
    with pytest.raises(ValueError, match='PNG export settings'):
        city_job[0]._city_draft_job({'poiDensity': {'density_enabled': True, 'density_tier': 'dense'}})


@pytest.mark.parametrize('pinned', [False, True])
def test_leave_during_layout_clears_late_cache_and_preserves_accepted_export(city_job, monkeypatch, tmp_path, pinned):
    engine, job, _, session = city_job
    entered, release = threading.Event(), threading.Event()
    events = []
    engine.event = lambda name, payload: events.append((name, payload))
    engine._city_draft = {'epoch': 0}
    job['_preview_binding'] = {'sceneId': 'city', 'revision': 1}
    def layout(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        kwargs['progress'](0, 'safe point')
        session.service_cache.put('city.artwork.draft', {'test': 1}, 'late result')
        return sample(epoch=0, revision=kwargs['revision'])
    monkeypatch.setattr('csmodernmap.city_artwork.build_city_artwork', layout)
    try:
        engine.submit_artwork(job, draft=True, operation={'operationId': 11})
        assert entered.wait(5)
        export = engine.export_artwork(tmp_path/'pinned.png') if pinned else None
        engine.dispatch('leaveCityArtwork', {'documentEpoch': 0})
        release.set()
        pump(engine, lambda: not engine._artwork_active)
        if pinned:
            assert export.result() == str(tmp_path/'pinned.png')
            assert (tmp_path/'pinned.png').exists()
        assert not events
        assert engine.artwork_state.snapshot is None
        assert engine.artwork_state.presented is None
        assert not engine.artwork_state._exports
        assert not engine._artwork_started
        assert session.service_cache.get('city.artwork.draft', {'test': 1}) is None
    finally:
        release.set()


def test_superseded_failure_does_not_close_new_operation_or_retain_timers(city_job, monkeypatch):
    engine, job, _, _ = city_job
    entered, release = threading.Event(), threading.Event()
    events = []
    engine.event = lambda name, payload: events.append((name, payload))
    engine._city_draft = {'epoch': 0}
    job['_preview_binding'] = {'sceneId': 'city', 'revision': 1}
    def layout(*args, **kwargs):
        if kwargs['revision'] == 1:
            entered.set()
            assert release.wait(5)
            raise ValueError('obsolete font failure')
        return sample(epoch=0, revision=kwargs['revision'])
    monkeypatch.setattr('csmodernmap.city_artwork.build_city_artwork', layout)
    try:
        engine.submit_artwork(job, draft=True, operation={'operationId': 11})
        assert entered.wait(5)
        engine.submit_artwork(job, draft=True, operation={'operationId': 12})
        engine.submit_artwork(job, draft=True, operation={'operationId': 13, 'operationKind': 'update'})
        release.set()
        pump(engine, lambda: not engine._artwork_active)
        assert [(name, data['operationId']) for name, data in events if name != 'artworkProgress'] == [('artworkReady', 13)]
        assert 'diagnostics' not in next(data for name, data in events if name == 'artworkReady')
        assert all(data['operationId'] == 13 for _, data in events)
        assert set(engine._artwork_started) == {(0, 3)}
        assert not engine.dispatch('artworkPresented', {'documentEpoch': 0, 'artworkRevision': 1})['accepted']
        assert engine.dispatch('artworkPresented', {'documentEpoch': 0, 'artworkRevision': 3,
            'operationId': 13, 'operationKind': 'update', 'hostElapsedMs': 120,
            'hostDelivery': {'jsonChars': 420}})['accepted']
        saved = deepcopy(engine.artwork_diagnostics['presentation'])
        engine.dispatch('artworkPresented', {'documentEpoch': 0, 'artworkRevision': 3,
            'operationId': 99, 'hostElapsedMs': 999})
        assert engine.artwork_diagnostics['presentation'] == saved
        assert saved['operationId'] == 13 and saved['hostElapsedMs'] == 120
        assert not engine._artwork_started
    finally:
        release.set()


@pytest.mark.parametrize('operation_id', [0, -1, True, '12', 1.5])
def test_editor_rejects_invalid_operation_identity(city_job, operation_id):
    engine = city_job[0]
    with pytest.raises(ValueError, match='operation identity'):
        engine.dispatch('beginCityArtwork', {'documentEpoch': 0, 'operationId': operation_id})


def test_failed_refresh_before_submission_cannot_export_previous_layout(city_job, monkeypatch, tmp_path):
    engine = city_job[0]
    engine.artwork_state.request()
    engine.artwork_state.accept(sample(epoch=0))
    config, rotation, job, canvas = engine._city_draft_job({'longEdge': 1024})
    engine._city_draft = {'epoch': 0, 'waiting': False, 'revision': 1,
                          'params': config, 'rotation': rotation, 'job': job, 'canvas': canvas}
    def fail():
        raise ValueError('required source signature failed')
    monkeypatch.setattr(engine, '_start_city_draft', fail)
    with pytest.raises(ValueError, match='source signature'):
        engine.dispatch('refreshCityArtwork', {'documentEpoch': 0, 'operationId': 7})
    assert engine.artwork_state.status == 'failed'
    with pytest.raises(RuntimeError, match='source signature'):
        engine.artwork_state.freeze()
    export = engine.export_artwork(tmp_path/'must-not-exist.png')
    pump(engine, lambda: not engine._artwork_active)
    with pytest.raises(RuntimeError, match='source signature'):
        export.result()
    assert not (tmp_path/'must-not-exist.png').exists()


def test_preparing_exit_ignores_later_ready_scene(city_job, monkeypatch):
    from types import SimpleNamespace
    engine = city_job[0]
    engine._city_draft = {'epoch': 0, 'waiting': True, 'operationId': 19}
    events = []
    engine.event = lambda name, data: events.append(name)
    monkeypatch.setattr(engine, '_start_city_draft', lambda: pytest.fail('Exited editor restarted'))
    engine.dispatch('leaveCityArtwork', {'documentEpoch': 0})
    engine._scene_ready(SimpleNamespace(scene_id='city', revision=2, manifest={}), 'http://localhost/manifest')
    assert events == ['sceneReady']
    assert engine._city_draft is None


def test_async_preparation_failure_reports_current_operation(city_job, monkeypatch):
    from types import SimpleNamespace
    engine = city_job[0]
    engine._city_draft = {'epoch': 0, 'waiting': True, 'operationId': 19, 'revision': 0}
    events = []
    engine.event = lambda name, data: events.append((name, data))
    def fail():
        raise ValueError('required base preparation failed')
    monkeypatch.setattr(engine, '_start_city_draft', fail)
    engine._scene_ready(SimpleNamespace(scene_id='city', revision=2, manifest={}), 'http://localhost/manifest')
    assert events[-1] == ('artworkFailed', {'documentEpoch': 0, 'operationId': 19,
        'artworkRevision': 0, 'message': 'required base preparation failed'})
    assert not engine._city_draft['waiting']
    assert engine.artwork_state.status == 'failed'
