"""Railway preview contract: shared rules, continuous chains and split GPU layers."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from csmodernmap._paths import resource_dir
from csmodernmap.pixel_sizes import validate
from csmodernmap.style import load_style
from csmodernmap.theme_size_update import plan_update
from csmodernmap.cmm import NetworkKind, RoadLevel, Vec3
from csmodernmap.layers.railway_layer import RailwayLayer, resolve_railway_style


def _network(segment_id: int, start: Vec3, end: Vec3, *, name: str = "Rail"):
    return SimpleNamespace(
        id=segment_id,
        kind=NetworkKind.RAIL,
        name=name, platform=False,
        start_id=segment_id * 2,
        end_id=segment_id * 2 + 1,
        geometry=SimpleNamespace(points=(start, end)),
    )


def test_type_styles_preserve_base_overlay_alpha_width_and_pattern():
    data = load_style(str(resource_dir('styles') / 'modern.yaml')).data
    cfg = data['railway']['train']
    cfg.update(line={"color": "#333333", "alpha": 192}, alpha=150)
    validate(data)
    style = resolve_railway_style(data['railway'])
    assert style['types']['train'] == dict(
        baseColor="#333333", baseOpacity=pytest.approx(192 / 255), width=2.7,
        stationWidth=4.4, dashEnabled=True, dashColor=cfg['dash'],
        dashOpacity=pytest.approx(150 / 255), dashWidth=1.2, dashPattern=[3, 4])
    assert list(dict.fromkeys(s['kind'] for s in style['strokes'])) == style['drawOrder']


def test_legacy_flat_style_applies_to_train_without_inventing_other_dashes():
    calibration = json.loads((resource_dir('resources') / 'theme-sizing-calibration.json').read_text())
    updated = plan_update({'railway': {'line': '#E1E1DE', 'dash': '#87878C'}},
                          calibration, source_id='personal')['theme']
    style = resolve_railway_style(updated['railway'])
    train = style['types']['train']
    assert (train['baseColor'], train['dashColor'], train['width']) == ('#E1E1DE', '#87878C', 3.2)
    assert [s['kind'] for s in style['strokes'] if s['part'] == 'core'] == ['train']


@pytest.mark.parametrize('field', ['width', 'road_casing_width'])
def test_required_pixel_width_names_missing_field(field):
    data = load_style(str(resource_dir('styles') / 'modern.yaml')).data
    del data['railway']['tram'][field]
    with pytest.raises(ValueError, match=rf'railway\.tram\.{field}'):
        validate(data)


def test_older_custom_tram_theme_uses_the_same_default_in_preview_and_png(tmp_path):
    from copy import deepcopy
    import yaml
    from csmodernmap.pixel_sizes import resolve
    from csmodernmap.theme_contract import field_default
    data = load_style(str(resource_dir('styles') / 'modern.yaml')).data
    del data['railway']['tram']['dash_width']
    original = deepcopy(data)
    path = tmp_path / 'personal.yaml'
    path.write_text(yaml.safe_dump(data), encoding='utf-8')

    theme = load_style(str(path))
    default = field_default(('railway', 'tram', 'dash_width'))
    preview = resolve_railway_style(theme.data['railway'])
    resolved, _ = resolve(theme.data, 2)
    png = resolve_railway_style(resolved['railway'])
    assert preview['types']['tram']['dashWidth'] == default
    assert png['types']['tram']['dashWidth'] == default * 2
    assert data == original and yaml.safe_load(path.read_text()) == original


@pytest.mark.parametrize('value', [None, 'bad', -1, float('nan')])
def test_explicit_invalid_tram_overlay_width_still_reports_its_field(value):
    data = load_style(str(resource_dir('styles') / 'modern.yaml')).data
    data['railway']['tram']['dash_width'] = value
    with pytest.raises(ValueError, match=r'railway\.tram\.dash_width'):
        validate(data)


@pytest.mark.parametrize('theme', ['modern', 'dark', 'urban_white'])
def test_five_track_profiles(theme):
    raw = load_style(str(resource_dir('styles') / (theme + '.yaml'))).data['railway']
    tokens = resolve_railway_style(raw)
    strokes = {s['id']: s for s in tokens['strokes']}
    assert [(tokens['types'][kind]['width'], tokens['types'][kind]['stationWidth'])
            for kind in ('train', 'metro', 'tram', 'monorail', 'cablecar')] == [
                (2.7, 4.4), (1.9, 3.4), (1.1, 2), (2.5, 3.8), (1, 2.2)]
    assert [strokes['railway-core-' + kind]['width'] for kind in
            ('train', 'metro', 'tram', 'monorail')] == [1.2, .85, .65, .85]
    assert strokes['railway-core-train']['pattern'] == [3, 4]
    assert strokes['railway-core-train']['station'] is None
    assert strokes['railway-core-metro']['pattern'] == [2.5, 3]
    assert strokes['railway-core-metro']['station'] is False
    assert tokens['types']['metro']['baseColor'] != tokens['types']['train']['baseColor']
    assert strokes['railway-core-monorail']['station'] is None
    assert strokes['railway-core-monorail']['pattern'] is None
    assert strokes['railway-core-tram']['pattern'] == [3, 7]
    if theme == 'urban_white':
        road_ink = strokes['railway-road-line-tram-highway']
        assert (road_ink['roadLevel'], road_ink['width']) == ('highway', 1.1)
        road_station = strokes['railway-road-station-tram-highway']
        assert (road_station['station'], road_station['width'], road_station['color']) == (True, 2, road_ink['color'])
    assert strokes['railway-casing-tram']['width'] == (2.3 if theme == 'urban_white' else 2.1)
    tick = strokes['railway-decoration-cablecar']
    assert tick['width'] == 4.4
    assert tick['pattern'][0] * tick['width'] == pytest.approx(1)
    assert sum(tick['pattern']) * tick['width'] == pytest.approx(14)


def test_preview_reuses_png_chain_merging_and_station_classification():
    a, b, c, d, e = (Vec3(0, 0, 0), Vec3(10, 0, 0), Vec3(20, 0, 0),
                      Vec3(0, 0, 10), Vec3(10, 0, 10))
    document = SimpleNamespace(
        networks=[_network(1, a, b), _network(2, b, c),
                  _network(3, d, e, name="Central Station")],
        node=lambda _node_id: None,
    )
    compiler = RailwayLayer()
    chains = compiler._build_chains(document)["train"]
    ordinary = [points for points, station, _ in chains if not station]
    stations = [points for points, station, _ in chains if station]
    assert ordinary == [[a, b, c]]
    assert stations == [[d, e]]


@pytest.mark.parametrize('game', ['cs1', 'cs2'])
def test_road_tram_casing_splits_without_breaking_core(game):
    points = [Vec3(i * 10, 0, 0) for i in range(6)]
    segments = [_network(i, a, b) for i, (a, b) in enumerate(zip(points, points[1:]), 1)]
    for segment in segments:
        segment.kind = NetworkKind.TRAM

    def source(parent):
        return ({'derived_track': 'TRAM', 'segment_id': parent} if game == 'cs1'
                else {'role': 'track_overlay', 'source_entity': parent})

    sources = {'1': source(89), '2': source(90), '3': source(90), '4': source(91), '5': source(99)}
    parents = {89: SimpleNamespace(kind=NetworkKind.ROAD, level=RoadLevel.HIGHWAY),
               90: SimpleNamespace(kind=NetworkKind.ROAD, level=RoadLevel.BRANCH), 91: segments[0]}
    document = SimpleNamespace(networks=segments, network=parents.get,
                               extensions={game: {'network_sources' if game == 'cs1' else 'derived_networks': sources}})
    chains = RailwayLayer()._build_chains(document)['tram']
    assert chains == [(points, False, None), (points[:2], False, 'highway'), (points[1:4], False, 'branch')]
    segments[0].platform = True
    assert (points[:2], True, 'highway') in RailwayLayer()._build_chains(document)['tram']


def test_draft_validates_pixel_sizes_once_without_building_editor_fields(monkeypatch):
    from csmodernmap import pixel_sizes, theme_metadata
    from csmodernmap.engine.themes import validate_theme_draft
    from csmodernmap.style import Style

    data = load_style(str(resource_dir('styles') / 'modern.yaml')).data
    calls = []

    def check(theme):
        calls.append(theme)
        validate(theme)

    monkeypatch.setattr(pixel_sizes, 'validate', check)
    monkeypatch.setattr(theme_metadata, 'describe_theme', lambda *_: pytest.fail('built editor fields'))
    draft = validate_theme_draft(data)
    pixel_sizes.resolve(Style(draft).data, 2)
    assert calls == [draft]
