"""Configuration 3.1 keeps historic themes and applies release changes only on request."""
from contextlib import contextmanager
import json
import hashlib
from types import SimpleNamespace

import pytest
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.settings_store import load_settings, save_settings
from csmodernmap import theme_migration


@contextmanager
def backend_at(path):
    scheduler = SimpleNamespace(call_soon=lambda *_: 1, call_later=lambda *_: 1, cancel=lambda *_: None)
    backend = GuirBackend(scheduler, settings_dir=path)
    try:
        yield backend
    finally:
        backend.close()


def write_settings(path, values, version=3):
    path.mkdir(parents=True, exist_ok=True)
    target = path / 'settings.json'
    target.write_text(json.dumps({'version': version, 'values': values}), encoding='utf-8')
    return target


def test_backup_failure_preserves_source_and_version(tmp_path, monkeypatch):
    path = write_settings(tmp_path, {'style_var': 'modern'})
    raw = path.read_bytes()
    monkeypatch.setattr(GuirBackend, '_backup_theme', lambda *_: (_ for _ in ()).throw(OSError('backup denied')))
    with backend_at(tmp_path) as backend:
        assert backend._theme_migration_aborted
        assert 'backup denied' in '\n'.join(backend.theme_migration_issues)
        assert not backend.user_themes
    assert path.read_bytes() == raw
    assert load_settings(tmp_path)['version'] == 3


@pytest.mark.parametrize('raw', [None, b'name: [broken', b'[]'])
def test_unavailable_external_file_only_theme_preserves_settings(tmp_path, raw):
    source = tmp_path / 'external.yaml'
    if raw is not None:
        source.write_bytes(raw)
    directory = tmp_path / 'user'
    settings = write_settings(directory, {'style_var': 'user_external', 'user_themes': {
        'user_external': {'name': 'External personal', 'base': None, 'sourceFile': str(source)}}})
    original = settings.read_bytes()
    with backend_at(directory) as backend:
        assert backend._theme_migration_aborted
        issues = '\n'.join(backend.theme_migration_issues)
        assert str(source) in issues or repr(str(source)) in issues
    assert settings.read_bytes() == original
    if raw is not None:
        assert source.read_bytes() == raw


def test_failed_commit_restores_exact_view_file(tmp_path, monkeypatch):
    path = write_settings(tmp_path, {'style_var': 'modern', 'transit_view_station_size': 7})
    old_settings = path.read_bytes()
    old_views = b'{"version":2,"transit":{"stations":{"size":9}},"metro":{}}'
    (tmp_path / 'views.json').write_bytes(old_views)
    monkeypatch.setattr(theme_migration, 'save_settings', lambda *_: False)
    with backend_at(tmp_path) as backend:
        assert backend._theme_migration_aborted
    assert path.read_bytes() == old_settings
    assert (tmp_path / 'views.json').read_bytes() == old_views
    assert not (tmp_path / theme_migration.JOURNAL).exists()


def test_source_change_during_backup_cancels_commit(tmp_path, monkeypatch):
    settings = write_settings(tmp_path, {'style_var': 'modern'})
    raw = settings.read_bytes()
    styles = tmp_path / 'styles'
    styles.mkdir()
    source = styles / 'personal.yaml'
    source.write_text('name: Personal\n', encoding='utf-8')
    backup = GuirBackend._backup_theme
    def changed(backend, name, data):
        backup(backend, name, data)
        if name.endswith('sources.json'):
            source.write_text('name: Edited during update\n', encoding='utf-8')
    monkeypatch.setattr(GuirBackend, '_backup_theme', changed)
    with backend_at(tmp_path) as backend:
        assert backend._theme_migration_aborted
        assert 'changed during' in '\n'.join(backend.theme_migration_issues)
    assert settings.read_bytes() == raw
    assert source.read_text(encoding='utf-8') == 'name: Edited during update\n'


@pytest.mark.parametrize('committed', [False, True])
def test_interrupted_migration_restores_originals_or_keeps_completed_commit(tmp_path, committed):
    settings = write_settings(tmp_path, {'old': True})
    old_settings = settings.read_bytes()
    old_views = b'{"version":2,"transit":{},"metro":{}}'
    backup = tmp_path / 'theme-backups/settings-3.1-test'
    backup.mkdir(parents=True)
    (backup / 'settings.json').write_bytes(old_settings)
    (backup / 'views.json').write_bytes(old_views)
    current_views = b'{"version":3,"transit":{},"metro":{}}'
    (tmp_path / 'views.json').write_bytes(current_views)
    target = json.dumps({'version': 3.1, 'values': {'new': True}}, ensure_ascii=False, indent=2).encode()
    if committed:
        assert save_settings({'new': True}, tmp_path, 3.1)
    (tmp_path / theme_migration.JOURNAL).write_text(json.dumps({
        'backup': backup.name, 'originals': {'settings.json': hashlib.sha256(old_settings).hexdigest(),
                                           'views.json': hashlib.sha256(old_views).hexdigest()},
        'targetDigest': hashlib.sha256(target).hexdigest()}), encoding='utf-8')
    theme_migration.recover(tmp_path)
    assert settings.read_bytes() == (target if committed else old_settings)
    assert (tmp_path / 'views.json').read_bytes() == (current_views if committed else old_views)
    assert not (tmp_path / theme_migration.JOURNAL).exists()
