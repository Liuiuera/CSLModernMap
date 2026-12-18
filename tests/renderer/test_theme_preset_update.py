"""Release patches are reviewed before changing a personal theme."""
import pytest

from csmodernmap import settings_store
from csmodernmap import theme_preset_update as updates
from csmodernmap.style import load_style
from csmodernmap._paths import resource_dir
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
