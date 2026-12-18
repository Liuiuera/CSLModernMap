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
    return Poi(backend, lambda: 1)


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
    assert 'sources' not in result
    assert all('source' not in row for row in result['entries'].values())
    assert result['entries'][key]['id'] == 'local-test'
    assert result['entries'][key]['game'] == 'cs1'
    assert result['entries'][key]['default'] == {'icons': {'cn_icons': ''}, 'display': True}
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
    assert record['source'] == 'current document'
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


def test_editor_saves_only_overrides_and_drops_reset_entries(poi):
    path = poi.backend.poi_mapping_override
    defaults = load_mapping(defaults=True)
    key = 'cs1::stop:metro'
    other = 'cs1::stop:bus'

    def edit(key, **changes):
        model = poi.open_editor({})
        fields = {**model['entries'][key]['default'], **changes}
        assert poi.save({'token': model['token'], 'changes': {key: fields}}) == {'saved': 1}
        return json.loads(path.read_bytes())['entries']

    changed = {**defaults[key], 'display': False}
    assert edit(key, display=False) == [changed]
    # Older versions saved the entire table, including unchanged rows.
    legacy = {**defaults, key: changed}
    path.write_text(json.dumps({'schema_version': 3, 'entries': list(legacy.values())}), encoding='utf-8')
    custom = {**defaults[other], 'icons': {'cn_icons': ''}}
    assert edit(other, icons=custom['icons']) == [changed, custom]
    assert edit(key) == [custom]
    assert edit(other) == []
    assert load_mapping(path) == defaults
    local, = edit('cs1::local-test', display=False)
    assert local['id'] == 'local-test'
    assert edit(key, display=False) == [changed, local]
    assert edit('cs1::local-test') == [changed]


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


@pytest.mark.parametrize('appearance', ['light', 'dark'])
def test_editor_library_matches_standalone_pngs(poi, appearance):
    from PIL import Image
    from csmodernmap.poi_color import POIColorResolver

    library = poi.open_editor({})['libraries']['cn_icons']
    resolver = POIColorResolver({'appearance': appearance, '_poi_mapping_override': bundled_path()})
    icons = resolver.icon_map
    folder = Path(resolver.icons_dir)
    if appearance == 'dark':
        folder /= 'dark'
    assert {item['file'] for item in library} == {item['file'] for item in icons.icons}
    for item in library:
        filename = item['file']
        icon = icons.render_icon(icons.get_icon(filename)['id'])
        with Image.open(folder / filename) as source:
            assert icon.mode == 'RGBA' and icon.size == source.size
            assert icon.tobytes() == source.convert('RGBA').tobytes()


def test_builtin_classifier_and_session_poi_defaults():
    from csmodernmap.services.poi.classifier import classify_building_poi
    from csmodernmap.services.poi import POIJobParams

    assert classify_building_poi('HealthCare Facility', '', '')[1] == 'hospital'
    doc = MapDocument.from_dict({
        'metadata': {'origin': {'game': 'cs1'}},
        'buildings': [{'id': 1, 'name': 'House', 'display_name': {'text': 'House', 'source': 'custom'},
                       'position': [0, 0, 0], 'footprint': {'points': [[0, 0], [10, 0], [10, 10], [0, 10]]}}],
    })
    session = DocumentSession(doc)
    path = str(bundled_path())
    house, = session.poi_catalog(override_path=path).pois
    assert (house.kind, house.priority, house.min_zoom) == ('other', 50, 0.0)
    assert house.draw_name and house.dedupe_group == 'facility:48m:kind+icon+name'
    params = POIJobParams(priority_overrides={'other': 4}, min_zoom_overrides={'other': 1.25},
                          dedupe_overrides={'other': 123})
    changed, = session.poi_catalog(params, override_path=path).pois
    assert (changed.priority, changed.min_zoom) == (54, 1.25)
    assert changed.dedupe_group == 'facility:123m:kind+icon+name'


def test_old_poi_aliases_are_resolved_once_and_written_for_archive_readers():
    from csmodernmap.cmm.model import POI, ObjectRef

    old = dict(id='facility:1', category='hospital', primary_ref={'kind': 'building', 'id': 3},
               name_pool_key='clinic')
    poi = POI.from_dict(old)
    assert (poi.kind, poi.source, poi.pool_key) == ('hospital', ObjectRef('building', 3), 'clinic')
    assert not {'primary_ref', 'name_pool_key'} & vars(poi).keys()
    poi = POI.from_dict(dict(old, kind='facility', source={'kind': 'building', 'id': 4}, pool_key=''))
    wire = poi.to_dict()
    assert wire['primary_ref'] == wire['source'] == {'kind': 'building', 'id': 4}
    assert wire['name_pool_key'] == wire['pool_key'] == ''
    assert wire['category'] == 'hospital' and wire['kind'] == 'facility'
    assert POI.from_dict(wire) == poi


def test_old_label_and_render_job_fields_are_input_only():
    from csmodernmap.cmm.model import Label, RenderJob

    label = Label.from_dict(dict(kind='road', text={'text': 'Main'}, ref={'kind': 'network', 'id': 7}))
    assert (label.type, label.ref_id, label.text) == ('ROAD', 7, 'Main')
    assert Label.from_dict(label.to_dict()) == label
    job = RenderJob.from_dict({'detail': 'detailed'})
    assert job.detail_mode == 'detailed' and 'detail' not in job.to_dict()
    assert RenderJob.from_dict({**job.to_dict(), 'detail': 'other'}) == job
