"""Release patches are reviewed before changing a personal theme."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import yaml

from csmodernmap import settings_store
from csmodernmap import theme_preset_update as updates
from csmodernmap.style import load_style
from csmodernmap._paths import resource_dir
from csmodernmap.winui_engine import EngineServer
from test_theme_library_v31 import backend_at, write_settings


@pytest.fixture
def pending(tmp_path, monkeypatch):
    manifest = {'schemaVersion': 1, 'revision': 'test-release', 'fromVersion': '6.7.3', 'toVersion': '6.7.4',
                'themes': {'modern': [{'path': ['water', 'color'], 'beforeExists': True,
                    'afterExists': True, 'before': '#112233', 'after': '#224466'}]}}
    monkeypatch.setattr(updates, 'release_manifest', lambda: manifest)
    data = load_style(str(resource_dir('styles') / 'modern.yaml')).data
    data['water']['color'] = '#123456'
    data['extension'] = {'keep': [7, 11]}
    write_settings(tmp_path, {'style_var': 'user_personal', 'unrelated': 42, 'user_themes': {
        'user_personal': {'name': 'Personal', 'base': None, 'data': data, 'legacyBase': 'modern'}}}, 3.1)
    return tmp_path, manifest, data


def decide(backend, apply, identity=None):
    notice = backend.pending_preset_update(identity, include_handled=True)
    backend.acknowledge_theme_update(apply, notice['theme'], notice['revision'], notice['sourceDigest'])


def test_restart_does_not_apply_preset_or_create_archived_choice(pending):
    directory, _, original = pending
    for _ in range(2):
        with backend_at(directory) as backend:
            assert backend.theme_stem == 'user_personal'
            assert backend.current_style_data()['water']['color'] == original['water']['color']
            assert len(backend.user_themes) == 1
            assert backend.pending_preset_update()['changes'][0]['conflict']


def test_invalid_preset_metadata_does_not_block_snapshot(pending, capsys):
    directory, _, original = pending
    path = directory / 'settings.json'
    settings = json.loads(path.read_text(encoding='utf-8'))
    settings['values']['user_themes']['user_personal']['legacyBase'] = ['modern']
    path.write_text(json.dumps(settings), encoding='utf-8')
    original_settings = path.read_bytes()

    with backend_at(directory) as backend:
        server = EngineServer(io.StringIO(), io.StringIO(), backend)
        try:
            snapshot = server.dispatch('getSnapshot', {})
            assert snapshot['theme'] == 'user_personal'
            assert {'user_personal', 'modern'} <= {theme['id'] for theme in snapshot['themes']}
            assert snapshot['themeUpdate'] is None
            road_color = snapshot['styleCategories']['labels.road']['fields']['color']
            assert road_color['resetValue'] == original['labels']['road']['color']
            assert 'Theme preset update check failed for user_personal' in capsys.readouterr().err
            with pytest.raises(TypeError):
                server.dispatch('getThemeUpdate', {'theme': 'user_personal'})

            draft = server.dispatch('getThemeDraft', {})
            assert draft['baseTheme'] is None
            assert draft['data']['water']['color'] == original['water']['color']
            assert draft['defaults']['water']['color'] == original['water']['color']
            assert path.read_bytes() == original_settings

            draft['data']['water']['color'] = '#456789'
            result = server.dispatch('commitThemeDraft', {
                'theme': draft['theme'], 'data': draft['data'], 'baseTheme': draft['baseTheme'],
                'settingsRevision': draft['settingsRevision'], 'documentEpoch': draft['documentEpoch'],
            })
            assert result['theme'] == 'user_personal' and result['saved']
            assert result['draft']['data']['water']['color'] == '#456789'
            assert result['draft']['defaults']['water']['color'] == original['water']['color']

            saved = json.loads(path.read_text(encoding='utf-8'))['values']
            personal = saved['user_themes']['user_personal']
            assert saved['unrelated'] == 42
            assert personal['legacyBase'] == ['modern']
            assert personal['data']['water']['color'] == '#456789'
            assert personal['data']['extension'] == original['extension']

            deleted = server.dispatch('deleteTheme', {
                'theme': result['theme'], 'settingsRevision': result['settingsRevision'],
                'documentEpoch': result['draft']['documentEpoch'],
            })
            assert deleted['deleted'] == 'user_personal'
            assert deleted['draft']['theme'] == 'modern'
            assert 'user_personal' not in backend.user_themes
        finally:
            server._preview_files.cleanup()

    saved = json.loads(path.read_text(encoding='utf-8'))['values']
    assert saved['unrelated'] == 42
    assert saved['style_var'] == 'modern'
    assert 'user_personal' not in saved['user_themes']


@pytest.mark.parametrize('apply', [True, False])
def test_choice_is_saved_once_without_switching_identity(pending, apply):
    directory, _, original = pending
    with backend_at(directory) as backend:
        decide(backend, apply)
        assert backend.theme_stem == 'user_personal' and len(backend.user_themes) == 1
        assert backend.current_style_data()['water']['color'] == ('#224466' if apply else original['water']['color'])
        assert backend.current_style_data()['extension'] == original['extension']
        assert backend.pending_preset_update() is None
    with backend_at(directory) as backend:
        assert backend.pending_preset_update() is None
        assert (backend.pending_preset_update(include_handled=True) is not None) == (not apply)
    assert json.loads((directory / 'settings.json').read_text(encoding='utf-8'))['values']['unrelated'] == 42
    assert bool(list((directory / 'theme-backups').glob('preset-*.yaml'))) == apply


def test_save_failure_preserves_original_settings_and_pending_notice(pending, monkeypatch):
    directory, _, original = pending
    with backend_at(directory) as backend:
        backend.save_settings_now()
        raw = (directory / 'settings.json').read_bytes()
        target = directory / 'settings.json'
        original_replace = settings_store.os.replace

        def reject_settings(source, destination):
            if destination == target:
                raise PermissionError(13, 'test access denied', str(destination))
            original_replace(source, destination)

        monkeypatch.setattr(settings_store.os, 'replace', reject_settings)
        with pytest.raises(PermissionError) as error:
            decide(backend, True)
        assert error.value.filename == str(target)
        assert not list(directory.glob('settings.json.*.tmp'))
        assert backend.pending_preset_update()
        assert backend.current_style_data()['water']['color'] == original['water']['color']
        assert (directory / 'settings.json').read_bytes() == raw


def test_apply_uses_private_temporary_files_for_settings_and_backup(pending):
    directory, _, _ = pending
    with backend_at(directory) as backend:
        theme = backend.current_style_data()
        raw = yaml.safe_dump(theme, allow_unicode=True, sort_keys=False).encode('utf-8')
        backup = directory / 'theme-backups' / f'preset-{hashlib.sha256(raw).hexdigest()}.yaml'
        for stale in (backup.with_suffix('.yaml.tmp'), directory / 'settings.json.tmp'):
            stale.mkdir(parents=True)
            (stale / 'unrelated').write_text('preserve', encoding='utf-8')

        decide(backend, True)

        assert backup.read_bytes() == raw
        assert backend.current_style_data()['water']['color'] == '#224466'
        assert (backup.with_suffix('.yaml.tmp') / 'unrelated').is_file()
        assert (directory / 'settings.json.tmp' / 'unrelated').is_file()


def test_railway_update_rows_use_track_groups_and_field_types(tmp_path):
    data = load_style(str(resource_dir('styles') / 'modern.yaml')).data
    changes = updates.release_manifest()['history']['6.7.4']['themes']['modern']
    for change in changes:
        if change['path'][0] != 'railway':
            continue
        _, track, field = change['path']
        if change['beforeExists']:
            data['railway'][track][field] = change['before']
        else:
            data['railway'][track].pop(field, None)
    write_settings(tmp_path, {'style_var': 'user_personal', 'user_themes': {
        'user_personal': {'name': 'Personal', 'base': None, 'data': data,
                          'legacyBase': 'modern', 'presetUpdateVersion': '6.7.4'}}}, 3.1)
    with backend_at(tmp_path) as backend:
        notice = EngineServer.theme_update_notice(SimpleNamespace(backend=backend))
    rows = {row['path']: row for row in notice['changes']}
    color = rows['railway', 'metro', 'dash']
    pattern = rows['railway', 'metro', 'pattern']
    assert color['section'] == pattern['section'] == '轨道 · 地铁'
    assert (color['kind'], color['label'], color['after']) == ('color', '颜色', '#F4DCEA')
    assert (pattern['kind'], pattern['label'], pattern['afterLabel']) == ('numbers', '虚线间隔', '2.5 / 3')
    assert len({rows['railway', track, 'width']['section']
                for track in ('train', 'metro', 'tram', 'monorail', 'cablecar')}) == 5


def test_inactive_theme_can_be_reviewed_without_changing_current_theme(pending):
    directory, _, _ = pending
    with backend_at(directory) as backend:
        backend.set_theme('bright')
        assert backend.pending_preset_update() is None
        decide(backend, True, 'user_personal')
        assert backend.theme_stem == 'bright'
        assert backend.theme_data('user_personal')['water']['color'] == '#224466'


def test_already_equal_and_unrelated_custom_fields_do_not_prompt(pending):
    directory, _, _ = pending
    with backend_at(directory) as backend:
        backend.apply_style_override('water.color', '#224466')
        assert backend.pending_preset_update() is None
        assert backend.current_style_data()['extension'] == {'keep': [7, 11]}


def test_next_release_can_offer_new_changes_after_keep(pending):
    directory, manifest, _ = pending
    with backend_at(directory) as backend:
        decide(backend, False)
        manifest['revision'] = 'next-release'
        manifest['themes']['modern'][0]['after'] = '#556677'
        notice = backend.pending_preset_update()
        assert notice and notice['changes'][0]['after'] == '#556677'


@pytest.fixture
def release_changes(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools/renderer"))
    from update_theme_manifest import release_changes
    return release_changes


def test_known_source_release_uses_its_cumulative_changes(pending, release_changes):
    directory, manifest, _ = pending
    cumulative = {'modern': release_changes({'canvas': {'background': '#FFFFFF'}},
                                             {'canvas': {'background': '#ABCDEF'}})}
    with backend_at(directory) as backend:
        decide(backend, False)
        manifest.update(fromVersion='6.7.5', toVersion='6.7.6', revision='newer-release',
                        history={'6.7.4': {'themes': cumulative}})
        notice = backend.pending_preset_update()
        assert notice['fromVersion'] == '6.7.4'
        assert notice['changes'][0]['path'] == ['canvas', 'background']
        decide(backend, False)
        assert backend.pending_preset_update(include_handled=True)['fromVersion'] == '6.7.4'


def test_release_patch_handles_deletion_null_and_arrays_without_touching_other_values(pending, release_changes):
    _, _, original = pending
    before = {'extension': {'deleted': 1, 'nullable': 1, 'array': [1, 2]}, 'name': 'Old'}
    after = {'extension': {'nullable': None, 'array': [3, 4]}, 'name': 'New'}
    changes = release_changes(before, after)
    assert len(changes) == 3
    original['extension'] = {**before['extension'], 'keep': True}
    result = updates.apply_changes(original, changes)
    assert result['extension'] == {**after['extension'], 'keep': True}
    assert original['extension']['deleted'] == 1


def test_current_shipped_release_manifest_only_contains_actual_published_theme_origins():
    data = json.loads((resource_dir('styles') / 'presets.updates.json').read_text(encoding='utf-8'))
    assert set(data['themes']) == {'modern', 'bright', 'dark', 'warm_natural', 'vintage'}
    assert data['fromVersion'] == '6.7.3' and data['toVersion'] == '6.7.5'
    assert data['sourceRevision'].startswith('e0d7044')
    assert all(change['path'][0] != 'size_contract' for changes in data['themes'].values() for change in changes)

    previous = data['history']['6.7.4']
    assert previous['sourceRevision'].startswith('a92179a')
    for stem in ('modern', 'dark', 'urban_white'):
        changes = previous['themes'][stem]
        changed_paths = {tuple(c['path']) for c in changes}
        assert {('railway', 'train', 'width'), ('railway', 'metro', 'pattern'),
                ('railway', 'metro', 'dash_width')} <= changed_paths
        current = load_style(str(resource_dir('styles') / (stem + '.yaml'))).data
        assert all(updates.value_at(current, c['path']) == (c['after'] if c['afterExists'] else updates.MISSING)
                   for c in changes if c['path'][0] == 'railway')


def test_update_response_includes_final_undo_state(pending):
    with backend_at(pending[0]) as backend:
        server = EngineServer(io.StringIO(), io.StringIO(), backend)
        try:
            notice = backend.pending_preset_update()
            result = server.dispatch("acknowledgeThemeUpdate", {
                "theme": notice["theme"], "revision": notice["revision"],
                "sourceDigest": notice["sourceDigest"], "apply": True, "documentEpoch": 0,
            })
            assert result["snapshot"]["canUndoTheme"]
            assert result["snapshot"] == server.dispatch("getSnapshot", {})
        finally:
            server._preview_files.cleanup()
