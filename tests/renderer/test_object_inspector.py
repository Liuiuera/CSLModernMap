"""Exercise typed object editing against the real engine and paint resolvers."""
from copy import deepcopy
import io
import math

import pytest

from csmodernmap import i18n
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.winui_engine import EngineServer, LoopScheduler
from csmodernmap.preview_scene import _preview_area_square_meters, road_theme, preview_theme, world_to_geo
from csmodernmap.layers.railway_layer import resolve_railway_style


@pytest.fixture
def server(tmp_path):
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    backend.document = object()
    backend.transit_line_catalog = lambda: [{'id': 12, 'name': '测试线路', 'kind': 'Metro'}]
    engine = EngineServer(io.StringIO(), io.StringIO(), backend)
    yield engine
    backend.close()
    engine._preview_files.cleanup()


def selection(object_type, **props):
    return {'objectType': object_type, 'featureId': 'test:1', 'properties': props}


def read(server, obj, context='map'):
    return server.dispatch('getObjectInspector', {'object': obj, 'context': context, 'documentEpoch': 0})


def write(server, obj, model, key, value, context='map'):
    return server.dispatch('setField', {'object': obj, 'context': context, 'documentEpoch': 0,
                                               'settingsRevision': model['settingsRevision'], 'key': key, 'value': value})


def fields(model, section=None):
    return {f['key']: f for s in model['sections'] if section is None or s['key'] == section for f in s['fields']}


@pytest.mark.parametrize('kind,props', [
    ('road', {'level': 'branch', 'mode': 'ground'}), ('building', {'category': 'school'}),
    ('poi', {'visibilityGroup': 'transit', 'category': 'metro'}),
    ('transit_line', {'kind': 'metro', 'lineId': 12, 'stopCount': 0}),
    ('transit_station', {'kind': 'metro', 'servingLineIds': '[12]', 'servingLineCount': 1}),
    ('railway', {'railType': 'train', 'station': False}),
    ('district', {'kind': 'DISTRICT'}), ('zone', {'kind': 'PARK_ZONE'}),
])
def test_every_selectable_type_has_summary_and_typed_controls(server, kind, props):
    model = read(server, selection(kind, **props))
    assert model['summary']
    assert len(fields(model, 'appearance')) >= 3
    assert model['sections'][0]['scope']
    for field in fields(model).values():
        assert field['kind'] in ('color', 'number', 'toggle', 'choice', 'font')
        assert not isinstance(field['value'], (dict, list))
    assert model['technical']


@pytest.mark.parametrize('kind,props,path,quick', [
    ('road', {'level': 'main', 'mode': 'ground'}, 'roads.main', ('road.fill', 'road.border', 'road.line_width')),
    ('railway', {'railType': 'metro', 'station': True}, 'railway.metro', ('track.color', 'track.width')),
    ('transit_line', {'kind': 'bus'}, 'transports.types.Bus', ('line.width', 'line.fallback_color')),
    ('transit_station', {'kind': 'metro'}, 'transports.station', ('station.fill', 'station.outline', 'transport.diameter')),
    ('poi', {'category': 'park'}, 'poi_icons', ('poi.size', 'poi.name_size')),
    ('water', {'areaSquareMeters': 80, 'shorelineMeters': 40}, 'water', ('water.color', 'water.border', 'water.width')),
    ('district', {'kind': 'DISTRICT', 'areaSquareMeters': 80}, 'district', ('district.color', 'area.width', 'district.opacity')),
    ('zone', {'kind': 'PARK_ZONE', 'zoneKind': 'NATURE_RESERVE'}, 'zone', ('zone.fill', 'zone.color', 'area.width', 'zone.opacity')),
])
def test_compact_inspector_fields_have_a_focused_theme_destination(server, kind, props, path, quick):
    model = read(server, selection(kind, **props))
    assert model['stylePath'] == path
    assert model['quickFields'] == quick
    assert set(quick) <= fields(model).keys()
    assert not set(str(value) for value in props.values() if isinstance(value, str)) & {
        fact['value'] for fact in model['summary']
    }
    if kind == 'water':
        assert (model['areaSquareMeters'], model['shorelineMeters']) == (80, 40)
    if kind == 'zone':
        assert model['subtitle'] == i18n.tr('ui.guir_backend.facility_poi_catalog.b2c3ea6ae5')


def test_water_and_transit_quick_fields_update_theme_paint(server):
    water = selection('water')
    model = write(server, water, read(server, water), 'water.color', '#123456')
    write(server, water, model, 'water.width', 2.5)
    bus = selection('transit_line', kind='bus')
    before = preview_theme(server.backend.current_style_data())['transit']['typeWidths']
    model = write(server, bus, read(server, bus), 'line.width', 6.5)
    write(server, bus, model, 'line.fallback_color', '#765432')
    station = selection('transit_station', kind='metro')
    model = write(server, station, read(server, station), 'station.outline', '#234567')
    write(server, station, model, 'transport.diameter', 16)
    style = server.backend.current_style_data()
    paint = preview_theme(style)
    assert (paint['water']['fill'], paint['water']['width']) == ('#123456', 2.5)
    assert paint['transit']['typeWidths'] == {**before, 'bus': 6.5}
    assert style['transports']['types']['Bus']['color'] == '#765432'
    assert (paint['transit']['stationOutline'], paint['transit']['stationSize']) == ('#234567', 16)


def test_preview_area_counts_holes_and_disconnected_parts():
    def square(x, z, side):
        return [world_to_geo(x + dx, z + dz) for dx, dz in ((0, 0), (side, 0), (side, side), (0, side), (0, 0))]

    geometry = {'type': 'MultiPolygon', 'coordinates': [[square(0, 0, 10), square(1, 1, 4)], [square(20, 20, 2)]]}
    assert _preview_area_square_meters(geometry) == 100 - 16 + 4


@pytest.mark.parametrize('level', ['highway', 'main', 'branch', 'special', 'beautification'])
@pytest.mark.parametrize('mode', ['ground', 'elevated', 'tunnel'])
def test_road_edits_follow_actual_level_and_mode(server, level, mode):
    obj = selection('road', level=level, mode=mode, styleKey=f'{level}:{mode}')
    before = deepcopy(road_theme(server.backend.current_style_data()))
    model = write(server, obj, read(server, obj), 'road.fill', '#123456')
    after = road_theme(server.backend.current_style_data())
    assert after['levels'][f'{level}:{mode}']['fill'] == '#123456'
    if level == 'branch':
        assert after['levels']['main:ground'] == before['levels']['main:ground']
    assert fields(model)['road.fill']['value'] == '#123456'


def test_independent_elevated_override_and_scoped_reset(server):
    style = server.backend._style_data_mut()
    style['roads']['branch_elevated'] = {**style['roads']['branch'], 'fill': '#AABBCC', 'border': '#BBCCDD', 'line_width': 1.2}
    obj = selection('road', level='branch', mode='elevated')
    before_main = deepcopy(road_theme(style)['levels']['main:ground'])
    model = write(server, obj, read(server, obj), 'road.fill', '#123456')
    assert road_theme(server.backend.current_style_data())['levels']['branch:elevated']['fill'] == '#123456'
    assert road_theme(server.backend.current_style_data())['levels']['branch:ground']['fill'] != '#123456'
    server.backend.apply_style_override('label.size.road', 21)
    model = read(server, obj)
    server.dispatch('resetFields', {'object': obj, 'context': 'map', 'documentEpoch': 0,
                                          'settingsRevision': model['settingsRevision'], 'group': 'appearance'})
    assert road_theme(server.backend.current_style_data())['levels']['main:ground'] == before_main
    assert server.backend.field_value('label.size.road') == 21


def test_building_mode_reveals_relevant_controls(server):
    obj = selection('building', category='green', colorCategory='park', height_m=12.5, base_elevation_m=6.0)
    model = read(server, obj)
    assert [(fact['kind'], fact['value']) for fact in model['summary']
            if fact['kind'] in ('category', 'height', 'elevation')] == [
        ('category', i18n.tr('building.category.park')), ('height', '12.5 m'), ('elevation', '6.0 m')]
    assert 'building.poi_tint.contrast' in fields(model, 'appearance')
    assert 'building.default' not in fields(model, 'appearance')
    model = server.dispatch('setField', {'object': obj, 'context': 'map', 'documentEpoch': 0,
        'settingsRevision': model['settingsRevision'], 'key': 'building.color_mode', 'value': 'uniform'})
    assert 'building.default' in fields(model, 'appearance')
    assert 'building.poi_tint.contrast' not in fields(model)


@pytest.mark.parametrize('mode', ['poi', 'uniform', 'category'])
def test_building_outline_is_global_in_each_coloring_mode(server, mode):
    obj = selection('building', colorCategory='park')
    model = write(server, obj, read(server, obj), 'building.color_mode', mode)
    assert model['buildingCategory'] == 'park'
    assert model['stylePath'] == ('buildings.category_colors.park' if mode == 'category' else 'buildings')
    width = fields(model, 'appearance')['building.border_width']
    assert (width['path'], width['unit'], width['low'], width['step']) == ('buildings.border_width', 'px', 0, .1)
    before = deepcopy(server.backend.current_style_data()['buildings']['category_colors'])
    model = write(server, obj, model, 'building.border', '#123456')
    model = write(server, obj, model, 'building.border_width', 2.5)
    assert preview_theme(server.backend.current_style_data())['building']['width'] == 2.5
    model = write(server, obj, model, 'building.border_width', 0)
    style = server.backend.current_style_data()
    assert style['buildings']['border_width'] == 0
    assert style['buildings']['category_colors'] == before
    paint = preview_theme(style)['building']
    assert (paint['border'], paint['width']) == ('#123456', 0)


def test_poi_group_visibility_preserves_other_groups_and_can_reenable(server):
    obj = selection('poi', visibilityGroup='transit', category='metro')
    before = server.backend.poi_visibility_snapshot()
    model = write(server, obj, read(server, obj), 'visibility.icons', False)
    assert not fields(model)['visibility.names']['enabled']
    assert model['notices']
    model = write(server, obj, model, 'visibility.icons', True)
    assert fields(model)['visibility.names']['enabled']
    for group in ('facility', 'ordinary'):
        assert server.backend.poi_visibility_snapshot()['icons'][group] == before['icons'][group]


def test_line_and_station_controls_use_different_channels(server):
    line = read(server, selection('transit_line', kind='metro'))
    station = read(server, selection('transit_station', kind='metro'))
    assert 'view.line_width' in fields(line) and 'view.station_diameter' not in fields(line)
    assert 'view.station_diameter' in fields(station) and 'view.line_width' not in fields(station)
    assert 'view.station_name_size' in fields(station)
    assert 'view.facilities_enabled' in fields(station)


def test_transit_context_options_update_server_session_without_touching_map_labels(server):
    obj = selection('transit_line', kind='metro')
    before = deepcopy(server.backend.current_style_data()['transports'].get('label', {}))
    model = write(server, obj, read(server, obj, 'transit'), 'view.line_label_size', 23, 'transit')
    assert server.transit_options()['line_label_size'] == 23
    assert fields(model)['view.line_label_size']['value'] == 23
    assert server.backend.current_style_data()['transports'].get('label', {}) == before


def test_zone_fill_and_border_are_distinct_and_opacity_is_percent(server):
    obj = selection('zone', kind='PARK_ZONE')
    model = write(server, obj, read(server, obj), 'zone.fill', '#112233')
    model = write(server, obj, model, 'zone.color', '#445566')
    model = write(server, obj, model, 'zone.opacity', 40)
    style = server.backend.current_style_data()
    assert style['zone']['fill'] == '#112233'
    assert style['zone']['border'] == '#445566'
    assert style['zone']['fill_alpha'] == 102
    paint = preview_theme(style)
    assert paint['zone']['fill'] == '#112233'
    assert paint['zone']['opacity'] == pytest.approx(.4)


def test_railway_edit_materializes_inherited_color_without_changing_other_types(server):
    obj = selection('railway', railType='train', station=False)
    before = resolve_railway_style(server.backend.current_style_data()['railway'])
    model = write(server, obj, read(server, obj), 'track.width', 5)
    after = resolve_railway_style(server.backend.current_style_data()['railway'])
    assert after['types']['train']['baseColor'] == before['types']['train']['baseColor']
    assert after['types']['metro'] == before['types']['metro']
    assert fields(model)['track.width']['value'] == 5


@pytest.mark.parametrize('key,value', [('road.fill', 'red'), ('road.fill', 'roads.primary.fill'),
                                     ('road.line_width', math.nan), ('road.line_width', True),
                                     ('road.line_width', 0), ('arbitrary.path', '#112233')])
def test_invalid_or_arbitrary_mutation_is_rejected_without_changes(server, key, value):
    obj = selection('road', level='branch')
    model = read(server, obj)
    before = deepcopy(server.backend.current_style_data())
    with pytest.raises(ValueError):
        write(server, obj, model, key, value)
    assert server.backend.current_style_data() == before


def test_zero_width_keeps_selected_theme_and_allows_further_edits(server):
    obj = selection('road', level='branch')
    model = read(server, obj)
    theme = server.backend.theme_stem
    width = fields(model)['road.line_width']
    assert width['low'] > 0
    with pytest.raises(ValueError, match='outside the supported range'):
        write(server, obj, model, 'road.line_width', 0)
    assert server.backend.theme_stem == theme
    assert read(server, obj)['settingsRevision'] == model['settingsRevision']
    model = write(server, obj, model, 'road.line_width', 2.5)
    model = write(server, obj, model, 'road.border_width', 0)
    assert fields(model)['road.line_width']['value'] == 2.5
    assert fields(model)['road.border_width']['value'] == 0


def test_stale_epoch_and_changed_settings_are_rejected(server):
    obj = selection('road', level='branch')
    model = read(server, obj)
    server.backend.apply_style_override('road.level.main.fill', '#123456')
    with pytest.raises(RuntimeError, match='设置已改变'):
        write(server, obj, model, 'road.fill', '#445566')
    with pytest.raises(RuntimeError, match='城市已切换'):
        server.dispatch('getObjectInspector', {'object': obj, 'documentEpoch': 99})


def test_all_raw_data_is_preserved_and_english_labels_are_available(server):
    obj = selection('unknown', **{f'extra{i}': i for i in range(60)}, missing=None, zero=0, disabled=False)
    model = read(server, obj)
    assert len(model['technical']) == 64
    assert not model['sections']
    previous = i18n.LANG
    try:
        i18n.set_lang('en')
        model = read(server, selection('road', level='branch', mode='tunnel'))
        assert model['typeLabel'] == 'Road'
        assert fields(model)['road.fill']['label'] == 'Fill color'
    finally:
        i18n.set_lang(previous)


def test_inspector_cannot_edit_global_policy(server):
    obj = selection('poi', poiGroup='ordinary', visibilityGroup='ordinary')
    model = read(server, obj)
    assert not any(key.startswith('preview.') for key in fields(model))
    before = {target: server.backend.get_poi_profile(target) for target in ('preview', 'normal_png')}
    for key in ('preview.density_tier', 'preview.merge_distance', 'preview.overlap'):
        with pytest.raises(ValueError):
            write(server, obj, model, key, False)
    assert all(server.backend.get_poi_profile(key) == policy for key, policy in before.items())


def test_open_theme_draft_cannot_overwrite_inspector_edits(server):
    draft = server.dispatch('getThemeDraft', {})
    edited = deepcopy(draft['data'])
    edited['roads']['branch']['fill'] = '#778899'
    obj = selection('road', level='branch')
    write(server, obj, read(server, obj), 'road.fill', '#123456')
    with pytest.raises(RuntimeError, match='其他页面修改'):
        server.dispatch('commitThemeDraft', {'theme': draft['theme'], 'data': edited, 'baseline': draft['data'],
                       'documentEpoch': 0, 'settingsRevision': draft['settingsRevision']})
    assert road_theme(server.backend.current_style_data())['levels']['branch:ground']['fill'] == '#123456'


def history(server, obj, model, method, context='map'):
    return server.dispatch(method, {'object': obj, 'context': context, 'documentEpoch': 0,
                                    'settingsRevision': model['settingsRevision']})


def test_undo_redo_restore_only_the_edited_style_path_and_pixel_width(server):
    obj = selection('road', level='branch')
    before = deepcopy(server.backend.current_style_data())
    model = write(server, obj, read(server, obj), 'road.fill', '#123456')
    before['name'] = server.backend.current_style_data()['name']  # Editing a preset creates a personal theme.
    model = write(server, obj, model, 'road.line_width', 2.5)
    assert model['canUndo']
    model = history(server, obj, model, 'undoEdit')
    assert road_theme(server.backend.current_style_data())['levels']['branch:ground']['lineWidth'] == road_theme(before)['levels']['branch:ground']['lineWidth']
    assert fields(model)['road.fill']['value'] == '#123456'
    model = history(server, obj, model, 'undoEdit')
    assert server.backend.current_style_data() == before
    model = history(server, obj, model, 'redoEdit')
    model = history(server, obj, model, 'redoEdit')
    assert fields(model)['road.line_width']['value'] == 2.5
    assert fields(model)['road.fill']['value'] == '#123456'
    assert not model['canRedo']


def test_history_cannot_overwrite_other_page_changes(server):
    obj = selection('road', level='branch')
    write(server, obj, read(server, obj), 'road.fill', '#123456')
    server.backend.apply_style_override('road.level.main.fill', '#445566')
    with pytest.raises(RuntimeError, match='其他操作修改'):
        history(server, obj, read(server, obj), 'undoEdit')
    assert road_theme(server.backend.current_style_data())['levels']['main:ground']['fill'] == '#445566'


def test_undo_poi_visibility_and_profile_retains_png_state(server):
    obj = selection('poi', visibilityGroup='ordinary')
    before = server.backend.poi_visibility_snapshot()
    png = deepcopy(server.backend.get_poi_profile('normal_png'))
    model = write(server, obj, read(server, obj), 'visibility.icons', False)
    model = history(server, obj, model, 'undoEdit')
    assert server.backend.poi_visibility_snapshot() == before
    assert not model['canUndo']
    assert server.backend.get_poi_profile('preview')['density_tier'] == 'standard'
    assert server.backend.get_poi_profile('normal_png') == png


def test_history_across_map_and_transit_contexts(server):
    road = selection('road', level='branch')
    line = selection('transit_line', kind='metro')
    before = server.transit_options()['line_label_size']
    write(server, road, read(server, road), 'road.fill', '#123456')
    write(server, line, read(server, line, 'transit'), 'view.line_label_size', 23, 'transit')
    model = history(server, road, read(server, road), 'undoEdit')
    assert server.transit_options()['line_label_size'] == before
    model = history(server, road, model, 'undoEdit')
    model = history(server, line, read(server, line, 'transit'), 'redoEdit', 'transit')
    model = history(server, line, model, 'redoEdit', 'transit')
    assert server.transit_options()['line_label_size'] == 23


def test_new_edit_after_external_change_invalidates_old_history(server):
    obj = selection('road', level='branch')
    write(server, obj, read(server, obj), 'road.fill', '#123456')
    server.backend.apply_style_override('road.level.branch.fill', '#445566')
    model = write(server, obj, read(server, obj), 'road.border', '#778899')
    model = history(server, obj, model, 'undoEdit')
    assert fields(model)['road.fill']['value'] == '#445566'
    assert not model['canUndo']


def test_view_history_is_reset_when_the_document_epoch_changes(server):
    obj = selection('transit_line', kind='metro')
    model = write(server, obj, read(server, obj, 'transit'), 'view.line_label_size', 23, 'transit')
    assert model['canUndo']
    server._begin_document_replacement()
    server.backend.document = object()
    model = server.dispatch('getObjectInspector', {'object': obj, 'context': 'transit', 'documentEpoch': 1})
    assert not model['canUndo'] and not model['canRedo']


def test_theme_history_follows_the_active_theme_across_documents(server):
    obj = selection('road', level='branch')
    write(server, obj, read(server, obj), 'road.fill', '#123456')
    server._document_epoch = 1
    model = server.dispatch('getObjectInspector', {'object': obj, 'context': 'map', 'documentEpoch': 1})
    assert model['canUndo'] and not model['canRedo']
    undone = server.dispatch('undoEdit', {'documentEpoch': 1, 'settingsRevision': server.theme_revision()})
    assert undone['canRedo'] and not undone['canUndo']

def test_shared_autosave_rebases_disjoint_edits_and_undo_persists(server, tmp_path):
    obj = selection('road', level='branch')
    editor = server.dispatch('getThemeDraft', {})
    data = deepcopy(editor['data'])
    data['canvas']['background'] = '#061234'
    write(server, obj, read(server, obj), 'road.fill', '#123456')
    personal = server.backend.theme_stem
    request = {'theme': editor['theme'], 'baseline': editor['data'], 'settingsRevision': editor['settingsRevision'],
               'documentEpoch': 0, 'data': data}
    result = server.dispatch('commitThemeDraft', request)['draft']
    assert result['theme'] == personal and len(server.backend.user_themes) == 1
    assert fields(read(server, obj))['road.fill']['value'] == '#123456'
    assert result['savedData']['canvas']['background'] == '#061234'
    conflict = deepcopy(editor['data'])
    conflict['roads']['branch']['fill'] = '#987654'
    with pytest.raises(RuntimeError, match='其他页面修改'):
        server.dispatch('commitThemeDraft', {**request, 'data': conflict})
    after_undo = history(server, obj, read(server, obj), 'undoEdit')
    assert after_undo['canRedo'] and server.backend.current_style_data()['canvas'] == editor['data']['canvas']
    server.dispatch('redoEdit', {'documentEpoch': 0, 'settingsRevision': server.theme_revision()})
    reopened = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    try:
        assert reopened.theme_stem == personal
        assert reopened.current_style_data() == server.backend.current_style_data()
    finally:
        reopened.close()


def test_failed_theme_autosave_keeps_the_previous_state_and_history(server, monkeypatch):
    previous = server.dispatch('getThemeDraft', {})
    monkeypatch.setattr('csmodernmap.guir_backend.save_settings', lambda *args: False)
    with pytest.raises(OSError):
        server.dispatch('setField', {'key': 'road.level.branch.fill', 'value': '#123456'})
    restored = server.dispatch('getThemeDraft', {})
    assert restored['theme'] == previous['theme'] and restored['data'] == previous['data']
    assert restored['canUndo'] == previous['canUndo']


@pytest.mark.parametrize('variant, expected', [
    ('school', 'buildings.category_colors.education.color'),
    ('independent', 'roads.branch_elevated.fill'),
    ('inherited', 'roads.branch.fill'),
    ('partial_quay', 'roads.beautification.fill'),
])
def test_category_targets_match_theme_and_renderer_across_entries(server, variant, expected):
    style = server.backend._style_data_mut()
    roads = style['roads']
    if variant == 'school':
        style['buildings']['color_mode'] = 'category'
        obj = selection('building', colorCategory='education')
        key, attr = 'building.category.color', 'color'
    else:
        level, mode = ('quay', 'ground') if variant == 'partial_quay' else ('branch', 'elevated')
        obj = selection('road', level=level, mode=mode)
        key, attr = 'road.fill', 'fill'
        if variant == 'partial_quay':
            roads['quay'] = {'footprint_scale': .73}
        elif variant == 'independent':
            roads['branch_elevated'] = {**roads['branch'], 'fill': '#314259'}
        else:
            roads.pop('branch_elevated', None)

    model = read(server, obj)
    category = model['stylePath']
    picked = fields(model)[key]
    draft = server.dispatch('getThemeDraft', {})
    field = draft['styleCategories'][category]['fields'][attr]
    for prop in ('path', 'label', 'scope', 'value', 'resetValue', 'allowAlpha'):
        assert field[prop] == picked[prop]
    assert field['path'] == expected
    if variant == 'school':
        assert not field['allowAlpha']
        with pytest.raises(ValueError, match='#RRGGBB'):
            write(server, obj, model, key, '#31425980')
    else:
        assert field['value'] == road_theme(style)['levels'][f'{level}:{mode}']['fill']
    if variant == 'partial_quay':
        assert fields(model)['road.footprint_scale']['path'] == 'roads.quay.footprint_scale'
        assert ' / ' in field['scope']

    def change(method, **kwargs):
        return server.dispatch(method, dict(documentEpoch=0, settingsRevision=server.theme_revision(), **kwargs))
    if variant == 'school':
        with pytest.raises(ValueError, match='#RRGGBB'):
            change('setField', category=category, key=attr, value='#31425980')
    change('setField', category=category, key=attr, value='#8A72B6')
    assert fields(read(server, obj))[key]['value'] == '#8A72B6'
    change('undoEdit')
    assert fields(read(server, obj))[key]['value'] == field['value']
    change('redoEdit')
    assert fields(read(server, obj))[key]['value'] == '#8A72B6'
    change('resetFields', category=category)
    assert fields(read(server, obj))[key]['value'] == field['resetValue']


def test_quay_paint_and_samples_use_inherited_pixel_lengths(server):
    from csmodernmap.pixel_sizes import resolve
    style = server.backend._style_data_mut()
    style['roads']['beautification'].update(line_width=8.25, border_width=.625)
    style['roads']['quay'] = {'fill': '#123456', 'footprint_scale': .75}
    model = read(server, selection('road', level='quay'))
    draft = server.theme_draft()
    group = draft['styleCategories'][model['stylePath']]['fields']
    pixels, _ = resolve(style, 2)
    preview = road_theme(pixels)['levels']['quay:ground']
    assert group['fill']['path'] == 'roads.quay.fill'
    assert group['line_width']['path'] == 'roads.beautification.line_width'
    assert fields(model)['road.line_width']['value'] * 2 == preview['lineWidth'] == 16.5
    assert fields(model)['road.border_width']['value'] * 2 == preview['borderPx'] == 1.25


def test_resetting_name_style_preserves_visibility_and_theme_redo(server):
    road = selection('road', level='branch')
    model = write(server, road, read(server, road), 'label.color.road', '#123456')
    model = write(server, road, model, 'road.names', False)
    model = server.dispatch('resetFields', {'object': road, 'documentEpoch': 0, 'group': 'names',
                                            'settingsRevision': model['settingsRevision']})
    assert fields(model)['road.names']['value'] is False
    server.dispatch('undoEdit', {'documentEpoch': 0, 'settingsRevision': server.theme_revision()})
    assert fields(read(server, road))['label.color.road']['value'] == '#123456'
    write(server, road, read(server, road), 'road.names', True)
    server.dispatch('redoEdit', {'documentEpoch': 0, 'settingsRevision': server.theme_revision()})
    assert fields(read(server, road))['road.names']['value'] is True
    assert fields(read(server, road))['label.color.road']['value'] != '#123456'
