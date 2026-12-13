"""Single-pass CMM reads and document-scoped POI editing."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest

from csmodernmap.cmm import DocumentSession, MapDocument, dump_json, load_document
from csmodernmap.engine.poi import Poi, mapping_saved
from csmodernmap.services.poi.direct_mapping import bundled_path, load_mapping, load_mapping_snapshot


def test_archive_city_and_edits_accept_bom(tmp_path):
    path = tmp_path / 'example.cmm'
    raw = MapDocument.from_dict({}).to_dict()
    raw.update(schema_version='cmm1.2', extensions={'example': '城市'})
    text = json.dumps(raw, ensure_ascii=False, indent=3)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr('city.json', text.encode('utf-8-sig'))
        zipped.writestr('edits.json', '{"layer": true}'.encode("utf-8-sig"))
    doc = load_document(path, validate=False)
    assert doc.extensions == raw['extensions']
    assert doc._archive_edits == {'layer': True}


def test_failed_archive_replace_preserves_previous_file(tmp_path, monkeypatch):
    path = tmp_path / 'example.cmm'
    path.write_bytes(b'previous archive')

    def fail_replace(temp, target):
        assert target == path and temp != path and zipfile.is_zipfile(temp)
        raise OSError('cannot replace archive')

    monkeypatch.setattr(os, 'replace', fail_replace)
    with pytest.raises(OSError, match='cannot replace archive'):
        dump_json(MapDocument.from_dict({}), path)
    assert path.read_bytes() == b'previous archive'
    assert list(tmp_path.iterdir()) == [path]


@pytest.fixture
def poi(tmp_path):
    doc = MapDocument.from_dict({'metadata': {'origin': {'game': 'cs1'}}})
    doc.buildings = [SimpleNamespace(category_id='local-test', category_name=name,
                                     category_locale='en') for name in ('first', 'last')]
    override = tmp_path / 'mapping.json'
    override.write_text('{"schema_version":3,"entries":[]}', encoding='utf-8')
    backend = SimpleNamespace(document=doc, session=DocumentSession(doc),
                              poi_mapping_override=override, source_file=None)
    backend.poi_mapping_saved = lambda: mapping_saved(backend)
    return Poi(backend, tmp_path, lambda: 1)


def test_ticket_reuses_document_rows_and_preserves_unrelated_cache(poi, monkeypatch):
    backend = poi.backend
    cache = backend.session.service_cache
    retained = ['road_scene', 'road_order', 'traffic_snapshot', 'city_growth',
                'satellite.export']
    reset = ['poi_catalog', 'poi.bitmap_catalog', 'facility_catalog', 'labels', 'other']
    for key in retained + reset:
        cache.put(key, {}, key)

    reads = []
    original = Path.open

    def opened(path, *args, **kwargs):
        reads.append(path)
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'open', opened)
        result = poi.open_editor({})
    assert reads.count(bundled_path()) == reads.count(backend.poi_mapping_override) == 1
    key = 'cs1::local-test'
    assert result['entries'][key]['names']['en'] == 'last'
    assert result['sources']['cs1']
    # A caller mutating a response must not alter the ticket or saved record.
    result['entries'][key]['names']['en'] = 'detached'
    changes = {key: {'icons': {'cn_icons': ''}, 'display': False}}
    params = dict(token=result['token'], changes=changes)

    class NoRescan:
        def __iter__(self):
            raise AssertionError('unexpected document traversal')

    backend.document.buildings = NoRescan()
    assert poi.validate(params) == {'issues': []}
    before = load_mapping_snapshot(backend.poi_mapping_override).fingerprint
    assert poi.save(params) == {'saved': 1}
    record = load_mapping(backend.poi_mapping_override)[key]
    assert record['names']['en'] == 'last' and record['display'] is False
    assert load_mapping_snapshot(backend.poi_mapping_override).fingerprint != before
    assert all(cache.get(key, {}) == key for key in retained)
    assert all(cache.get(key, {}) is None for key in reset)
    with pytest.raises(RuntimeError):
        poi.save(params)


def test_ticket_cannot_overwrite_external_change_even_if_timestamp_preserved(poi):
    path = poi.backend.poi_mapping_override
    token = poi.open_editor({})['token']
    stat = path.stat()
    replacement = b'{"schema_version":3,"entries":[] }'
    path.write_bytes(replacement)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    for action in (poi.validate, poi.save):
        with pytest.raises(RuntimeError):
            action({'token': token, 'changes': {}})
    assert path.read_bytes() == replacement


def test_new_ticket_rejects_old_edits_and_preserves_overrides(poi):
    path = poi.backend.poi_mapping_override
    key = next(iter(load_mapping(defaults=True)))
    original = load_mapping(defaults=True)[key]
    changed = {**original, 'display': not original['display']}
    path.write_text(json.dumps({'schema_version': 3, 'entries': [changed]}), encoding='utf-8')
    old = poi.open_editor({})['token']
    model = poi.open_editor({})
    assert model['entries'][key]['display'] == changed['display']
    assert model['entries'][key]['default']['display'] == original['display']
    with pytest.raises(RuntimeError):
        poi.save({'token': old, 'changes': {}})
    with pytest.raises(ValueError):
        poi.save({'token': model['token'], 'changes': {key: {'display': True, 'icons': {}}}})
    before = path.read_bytes()
    assert poi.save({'token': model['token'], 'changes': {}}) == {'saved': 0}
    assert path.read_bytes() == before
