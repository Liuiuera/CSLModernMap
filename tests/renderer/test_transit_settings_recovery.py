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
