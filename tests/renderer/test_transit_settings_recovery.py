"""Invalid display settings must not poison the next export or settings batch."""
import io

import pytest

from csmodernmap.winui_engine import EngineServer
from test_winui_engine_protocol import _guir_backend


@pytest.mark.parametrize('context', ['map', 'transit', 'metro'])
def test_rejected_edit_keeps_other_edits_and_later_requests_work(tmp_path, context):
    backend = _guir_backend(tmp_path)
    engine = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        key = {'map': 'mapTransitOptions', 'transit': 'transitOptions', 'metro': 'metroOptions'}[context]
        before = engine.snapshot()[key]
        toggle = 'merge_enabled' if context == 'metro' else 'stations'
        second = 'facilities_enabled' if context == 'metro' else 'line_label_enabled'
        numeric = 'merge_range' if context == 'metro' else 'line_width'
        edits = [
            {'key': toggle, 'value': not before[toggle]},
            {'key': 'line_ids', 'value': [987654321]},
            {'key': numeric, 'value': -8},
            {'key': second, 'value': not before[second]},
        ]
        result = engine.dispatch('setTransitSettings', {
            'documentEpoch': engine._document_epoch, 'context': context, 'edits': edits})
        assert result[key][toggle] is not before[toggle]
        assert result[key][second] is not before[second]
        assert result[key].get('line_ids') == before.get('line_ids')
        assert result[key][numeric] == before[numeric]
        assert {warning['key'] for warning in result['contextWriteWarnings']} == {'line_ids', numeric}
        assert all(warning['label'] for warning in result['contextWriteWarnings'])
        later = engine.dispatch('setTransitSettings', {
            'documentEpoch': engine._document_epoch, 'context': context,
            'edits': [{'key': toggle, 'value': before[toggle]}]})
        assert later['contextWriteWarnings'] == []
        assert later[key][toggle] == before[toggle]
    finally:
        backend.close()
        engine._preview_files.cleanup()


def test_invalid_context_or_old_city_still_rejects_whole_request(tmp_path):
    backend = _guir_backend(tmp_path)
    engine = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        with pytest.raises(RuntimeError):
            engine.dispatch('setTransitSettings', {'documentEpoch': -1, 'context': 'map', 'edits': []})
        with pytest.raises(ValueError):
            engine.dispatch('setTransitSettings', {'documentEpoch': engine._document_epoch,
                                                  'context': 'unknown', 'edits': []})
    finally:
        backend.close()
        engine._preview_files.cleanup()


def test_view_migration_precedence_and_roundtrip(tmp_path):
    import json
    from csmodernmap.view_settings import load_view_settings, save_view_settings, view_options

    settings = {'values': {'transit_view_station_merge': False, 'transit_view_station_merge_enabled': True,
                           'transit_view_facility_names_enabled': False, 'transit_view_station_names_enabled': True,
                           'transit_view_station_size': 7, 'transit_view_mask_strength': .45,
                           'transit_view_types': ['Blimp', 'Airplane', 'cable car', 'unknown'],
                           'metro_view_line_ids': [7, '6.0', 4.0, '9007199254740993', 'bad', 1.5]}}
    path = tmp_path / 'views.json'
    original = json.dumps({'version': 1, 'legacy': {'transit_view_mask_strength': .5},
                           'transit': {'mask': .25, 'line_ids': [5]}, 'extension': {'custom': 2}})
    path.write_text(original, encoding='utf8')
    view = load_view_settings(tmp_path, settings=settings)
    assert path.read_text(encoding='utf8') == original
    transit = view['transit']
    assert transit['mask'] == .25 and transit['station_name_placement'] == 'hidden'
    assert transit['stations']['merge'] is False and 'line_ids' not in transit
    assert transit['types'] == ['Airplane', 'CableCar']
    assert view['migration']['theme_sizes']['stations.size'] == 7
    assert view['extension'] == {'custom': 2}
    assert view_options(view['metro'], True)['line_ids'] == [7, 6, 4, 9007199254740993]
    assert save_view_settings(view, tmp_path)
    assert load_view_settings(tmp_path) == view


@pytest.mark.parametrize('ids', [None, []])
def test_metro_all_vs_empty_selection(tmp_path, ids):
    from csmodernmap.view_settings import load_view_settings, view_options

    view = load_view_settings(tmp_path, settings={'metro_view_line_ids': ids})
    options = view_options(view['metro'], True)
    assert ('line_ids' in options) == (ids is not None)
    assert options.get('line_ids') == ids


def test_legacy_transit_type_commands_share_modern_selection(tmp_path):
    backend = _guir_backend(tmp_path)
    engine = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        result = engine.dispatch('setTransitSettings', {
            'documentEpoch': engine._document_epoch, 'context': 'transit',
            'edits': [{'key': 'types', 'value': ['Blimp', 'Airplane']}]})
        assert result['transitOptions']['types'] == ['Airplane']
        assert engine.dispatch('setTransitType', {'key': 'Blimp', 'enabled': False, 'context': True}) == {'types': []}
    finally:
        backend.close()
        engine._preview_files.cleanup()
