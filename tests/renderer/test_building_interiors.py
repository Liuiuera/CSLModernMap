"""组合建筑的描边、填色和预览共用的主题设置。"""
import pytest

from csmodernmap.cmm import MapDocument, DocumentSession
from csmodernmap.layers.building_layer import BuildingLayer
from csmodernmap.building_names import BuildingNames
from csmodernmap.poi_color import POIColorResolver
from csmodernmap.preview_scene import _building_features, _order_building_interiors
from csmodernmap.preview_theme import preview_theme
from csmodernmap.renderer import Renderer
from csmodernmap.theme_contract import sanitize_theme_data, validate_theme_values
from csmodernmap.theme_metadata import describe_theme


def square(i, x, z, size, parent=None, **attrs):
    return dict(id=i, parent_id=parent, name=f'test {i}', footprint=[
        [x, z], [x + size, z], [x + size, z + size], [x, z + size]], **attrs)


def scene(game='cs2'):
    return DocumentSession(MapDocument.from_dict({
        'schema_version': 'cmm-v1', 'metadata': {'origin': {'game': game}},
        'buildings': [square(1, -20, -20, 40, 10, geometry_source='cs2:mesh-bounds'),
                      square(2, -10, -10, 20, 10, geometry_source='cs2:mesh-bounds'),
                      square(3, -40, -40, 80, 10, geometry_source='cs2:mesh-bounds'),
                      square(10, -50, -50, 100, geometry_source='cs2:structure-container', child_ids=[1, 2, 3])]}))


def test_only_strictly_smaller_enclosed_group_members_are_lightened():
    session = DocumentSession(MapDocument.from_dict({
        'schema_version': 'cmm-v1', 'metadata': {'origin': {'game': 'cs1'}},
        'buildings': [square(1, 0, 0, 100), square(2, 0, 0, 100, 1),
                      square(3, 90, 90, 20, 1), square(4, 110, 110, 20, 1),
                      square(5, 15, 15, 10), square(6, 0, 0, 20, 1)]}))
    assert set(session.building_interiors()) == {6}
    assert session.building_interiors()[6][1] == 1
    assert scene().building_interiors() == {1: (3, 1), 2: (3, 2)}


@pytest.mark.parametrize('amount, expected', [
    (0, [(55, 105, 155)] * 3),
    (.2, [(55, 105, 155), (95, 135, 175), (127, 159, 191)]),
    (1, [(55, 105, 155), (255, 255, 255), (255, 255, 255)]),
])
def test_group_fills_before_outlines(modern_style, amount, expected):
    session = scene()
    modern_style.data['buildings'].update(default='#37699B', color_mode='uniform',
                                          inner_lighten=amount, border='#000000', border_width=2)
    for fill_only in (False, True):
        renderer = Renderer(modern_style, 200, 200)
        renderer.add_layer(BuildingLayer(fill_only=fill_only))
        image = renderer.render(session.document, region=(-50, -50, 50, 50), session=session).convert('RGB')
        assert [image.getpixel((x, 100)) for x in (40, 70, 100)] == expected
        assert (image.getpixel((60, 100)) == (0, 0, 0)) == (not fill_only)


def test_preview_preserves_identity_and_uses_outer_color():
    features = [{'properties': dict(buildingId=i, poiColor=f'#{i:06X}', colorCategory=str(i), height_m=None)}
                for i in (2, 4, 1, 3)]
    _order_building_interiors(features, scene().building_interiors(), 'cs2')
    props = [f['properties'] for f in features]
    assert [p['buildingId'] for p in props] == [3, 4, 1, 2]
    assert [p.get('innerDepth', 0) for p in props] == [0, 0, 1, 2]
    assert props[3]['outerPoiColor'] == '#000003'
    assert props[3]['outerColorCategory'] == '3'
    assert props[3]['poiColor'] == '#000002'


def test_uncolored_outer_uses_station_color():
    features = [{'properties': dict(buildingId=i, poiColor=color, colorCategory='transport', height_m=None)}
                for i, color in [(2, None), (1, '#123456'), (3, None)]]
    _order_building_interiors(features, scene().building_interiors(), 'cs2')
    assert features[0]['properties']['poiColor'] == '#123456'
    assert features[2]['properties']['outerPoiColor'] == '#123456'


def preview_buildings(session):
    names = BuildingNames(session.document.buildings, use_game_names=True)
    features = _building_features(session, {}, names, POIColorResolver({}))
    return {feature['properties']['buildingId']: feature['properties'] for feature in features}


@pytest.mark.parametrize('lighten', [0, .2])
def test_each_outer_uses_its_own_color_in_png_and_preview(modern_style, monkeypatch, lighten):
    session = DocumentSession(MapDocument.from_dict({
        'schema_version': 'cmm-v1', 'metadata': {'origin': {'game': 'cs2'}},
        'buildings': [square(1, -20, -45, 40), square(2, -10, -35, 20, 1),
                      square(3, -20, 5, 40, 1), square(4, -10, 15, 20, 3)]}))
    # The first outer has its own color. The second borrows only from its own child.
    colors = {1: (55, 105, 155), 2: (0, 0, 0), 4: (155, 105, 55)}
    monkeypatch.setattr(POIColorResolver, 'building_color',
                        lambda self, b, game: ('test', colors[b.id]) if b.id in colors else None)
    cfg = modern_style.data['buildings']
    cfg.update(color_mode='poi', poi_tint={'contrast': 1}, border_width=0)
    if lighten:
        cfg.pop('inner_lighten', None)  # Directly loaded legacy theme.
    else:
        cfg['inner_lighten'] = 0
    props = preview_buildings(session)
    renderer = Renderer(modern_style, 200, 200)
    renderer.add_layer(BuildingLayer())
    image = renderer.render(session.document, region=(-50, -50, 50, 50), session=session).convert('RGB')
    for outer, inner, x, rgb in [(1, 2, 150, colors[1]), (3, 4, 50, colors[4])]:
        assert props[inner]['outerPoiColor'] == props[outer]['poiColor'] == '#%02X%02X%02X' % rgb
        assert image.getpixel((x, 70)) == rgb
        assert image.getpixel((x, 100)) == tuple(round(c + (255 - c) * lighten) for c in rgb)
    # The second child is outside this crop but still supplies the outer color.
    crop = renderer.render(session.document, region=(12, 21, 18, 27), session=session).convert('RGB')
    assert crop.getpixel((100, 100)) == colors[4]


def test_rooftop_offsets_use_outer_base_once_and_clip_below_ground():
    session = scene()
    extension, roof, main, _ = session.document.buildings
    main.base_elevation_m, main.height_m = 241.269, 27.48
    extension.base_elevation_m, extension.height_m = 266.069, 15.88
    roof.base_elevation_m, roof.height_m = 261.783, 7.829
    props = preview_buildings(session)
    assert props[1]['extrusionBase'] == pytest.approx(24.8)
    assert props[1]['extrusionTop'] == pytest.approx(40.68)
    assert props[2]['extrusionBase'] == pytest.approx(20.514)
    assert props[2]['extrusionTop'] == pytest.approx(28.343)
    assert (props[1]['base_elevation_m'], props[1]['height_m']) == (266.069, 15.88)
    assert 'extrusionTop' not in props[3]
    extension.base_elevation_m = 240.269
    roof.base_elevation_m = 200
    props = preview_buildings(session)
    assert props[1]['extrusionBase'] == 0
    assert props[1]['extrusionTop'] == pytest.approx(14.88)
    assert props[2]['extrusionTop'] == 0


@pytest.mark.parametrize('name', ['CargoHarbor01 mesh 0', 'FootballField01', 'FootballFieldDecal01',
                                  'AmericanFootballField01', 'AmericanFootballFieldDecal01'])
def test_ground_only_keeps_original_height_and_does_not_lift_children(name):
    session = scene()
    child, _, main, _ = session.document.buildings
    main.name, main.base_elevation_m, main.height_m = name, 277.68, 81.158
    child.name, child.base_elevation_m, child.height_m = 'CargoHarbor01 Cargo Cranes mesh 0', 285.622, 73.217
    props = preview_buildings(session)
    assert props[3]['height_m'] == 81.158 and props[3]['extrusionTop'] == 0
    assert props[1]['height_m'] == 73.217 and 'extrusionBase' not in props[1]
    assert 'extrusionTop' not in props[1]
    assert props[2]['height_m'] is None and 'extrusionTop' not in props[2]


def test_extrusion_blacklist_is_cs2_only_and_matches_exact_source_name():
    for game, name in [('cs1', 'CargoHarbor01 mesh 0'), ('cs2', 'CargoHarbor01 mesh 01')]:
        session = scene(game)
        main = session.document.buildings[2]
        main.name, main.height_m, main.base_elevation_m = name, 50, 120
        assert 'extrusionTop' not in preview_buildings(session)[3]


def test_inspector_reports_inner_color_and_edits_theme_ratio(tmp_path, modern_style):
    from csmodernmap.object_inspector import describe
    from test_theme_library_v31 import backend_at

    modern_style.data['buildings'].update(default='#37699B', color_mode='uniform')
    modern_style.data['buildings'].pop('inner_lighten', None)
    frame = {'objectType': 'building', 'properties': {'innerDepth': 1, 'colorCategory': 'transport'}}
    with backend_at(tmp_path) as backend:
        model, bindings = describe(backend, frame, style_data=modern_style.data)
    assert '#5F87AF' in [fact['value'] for fact in model['summary']]
    assert bindings['building.inner_lighten']['path'] == ('buildings', 'inner_lighten')
    assert bindings['building.inner_lighten']['default'] == .2


def test_inner_lighten_theme(modern_style):
    modern_style.data['buildings'].pop('inner_lighten', None)
    data = sanitize_theme_data(modern_style.data)
    assert data['buildings']['inner_lighten'] == preview_theme(modern_style)['building']['innerLighten'] == .2
    field = describe_theme(data, host='winui')['buildings.inner_lighten']
    assert (field['low'], field['high'], field['step']) == (0, 1, .01)
    assert field['label'] == '内部建筑减淡比例'
    data['buildings']['inner_lighten'] = 0
    assert preview_theme(data)['building']['innerLighten'] == 0
    for value in (-.01, 1.1, True, '0.5', None):
        data['buildings']['inner_lighten'] = value
        with pytest.raises(ValueError, match='buildings.inner_lighten'):
            validate_theme_values(data)
