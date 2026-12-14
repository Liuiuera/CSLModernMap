"""草稿复用保持固定布局、正式资源和依赖失效。"""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import ImageChops, ImageFont

from csmodernmap.city_artwork import build_city_artwork
from csmodernmap.artwork import render_artwork
from csmodernmap.cmm import DocumentSession
from csmodernmap import fonts
from test_city_artwork import city_job, build
from test_transit_artwork import transit_job


def test_label_filter_reuses_rules_and_styles_only_within_one_job():
    from csmodernmap.labeling import Label, LabelAnchor, LabelPipeline, RenderJob
    from csmodernmap.labeling.style_resolver import resolve_with_override

    pipeline = LabelPipeline()
    road = Label(1, 'ROAD_NAME', 'GAME', 'A', 'segment', 1, LabelAnchor('LINE'),
                 priority=40, style_ref='labels.road')
    candidates = [road, replace(road, id=2, text='B'), replace(road, id=3, visibility='OFF'),
                  replace(road, id=4, detail_min=1), replace(road, id=5, style_ref='labels.missing')]
    job = RenderJob('normal', ['label'], {})
    policy = SimpleNamespace(abstract_level=0)
    style = {'labels': {'road': {'size': 12}}}
    with patch.object(pipeline.rules, 'evaluate', wraps=pipeline.rules.evaluate) as evaluate, \
            patch('csmodernmap.labeling.pipeline.resolve_with_override', wraps=resolve_with_override) as resolve:
        result = pipeline.filter(candidates, job, style, policy)
    assert [item.label.id for item in result] == [1, 2]
    assert evaluate.call_count == 2  # AUTO、OFF
    assert resolve.call_count == 2  # 两种样式路径
    changed = replace(job, style_override={'labels': {'road': {'size': 24}}})
    assert pipeline.filter([road], changed, style, policy)[0].style['size'] == 24
    assert result[0].style['size'] == 12
    hidden = replace(job, rule_overrides=({'type': 'ROAD_NAME', 'value': 'OFF'},))
    assert not pipeline.filter([road], hidden, style, policy)


def test_building_and_text_paint_reuse_placement_and_match_cold_export(city_job, monkeypatch):
    _, job, document, session = city_job
    job['layers'] += ['building', 'watermark']
    style = job['ui']['style_overrides'][job['style']]
    style['buildings']['color_mode'] = 'uniform'
    first = build(city_job, draft=True).to_dict()
    for section in ('building', 'text', 'watermark'):
        if section == 'building':
            style['buildings']['default'] = '#C12234'
        elif section == 'text':
            style['labels']['district']['color'] = '#4621D4'
        else:
            style['name'] = 'Renamed'
        info = {}
        with monkeypatch.context() as patch:
            patch.setattr('csmodernmap.labeling.LabelPipeline.run', lambda *a, **k: pytest.fail('ran placement'))
            patch.setattr('csmodernmap.layers.poi_icon_layer.POIIconLayer.render', lambda *a: pytest.fail('ran POI'))
            changed = build(city_job, draft=True, diagnostics=info)
        cold = build_city_artwork(job, document, session=DocumentSession(document), draft=True,
                                  document_epoch=0, revision=1)
        assert changed.to_dict() == cold.to_dict()
        if section == 'building':
            assert info['reusedLayout'] and changed.to_dict()['objects'] == first['objects']
        with render_artwork(changed) as actual, render_artwork(cold) as expected:
            assert actual.tobytes() == expected.tobytes()


def test_preset_switch_uses_effective_styles_and_matches_cold(city_job):
    engine, job, document, _ = city_job
    build(city_job, draft=True)
    themes = job['ui']['style_overrides']
    themes['copy'] = deepcopy(themes[job['style']])
    themes['dark'] = engine.backend.theme_data('dark')
    for theme in ('copy', 'dark'):
        job['style'] = theme
        info = {}
        changed = build(city_job, draft=True, diagnostics=info)
        cold = build_city_artwork(job, document, session=DocumentSession(document), draft=True,
                                  document_epoch=0, revision=1)
        assert info['reusedLayout'] == (theme == 'copy')
        assert changed.to_dict() == cold.to_dict()


def test_transit_draft_reuses_independent_components(transit_job):
    from csmodernmap.transit_artwork import build_transit_artwork
    job, document, session = transit_job
    job['opts']['ordinary_pois'] = 'hidden'
    job['layers'] = ['building']
    def render(active, info):
        return build_transit_artwork(job, document, document_epoch=0, revision=1,
                                     draft=True, session=active, diagnostics=info)
    render(session, {})
    job['ui']['style_overrides'][job['style']]['buildings']['default'] = '#1266AB'
    info = {}
    assert render(session, info).digest == render(DocumentSession(document), {}).digest
    assert info['reusedLayout'] and not info['reusedBase']
    job['opts']['station_name_size'] += 4
    assert render(session, info).digest == render(DocumentSession(document), {}).digest
    assert info['reusedBase'] and not info['reusedLayout']
    job['ui']['style_overrides'][job['style']]['poi_icons']['name_color'] = '#132457'
    assert render(session, info).digest == render(DocumentSession(document), {}).digest
    assert info['reusedBase'] and not info['reusedLayout']


def test_layer_changes_reuse_other_groups_and_update_export(city_job, monkeypatch):
    _, job, document, session = city_job
    build(city_job, draft=True)
    for change in ('building', 'road-color', 'watermark', 'hide-names', 'hide-poi'):
        if change == 'hide-names':
            job['ui']['road_names'] = False
        elif change == 'road-color':
            job['ui']['style_overrides'][job['style']]['labels']['road']['color'] = '#884455'
        elif change == 'hide-poi':
            job['layers'].remove('poi')
        else:
            job['layers'].append(change)
        with monkeypatch.context() as patch:
            if change != 'hide-names':
                patch.setattr('csmodernmap.labeling.LabelPipeline.run', lambda *a, **k: pytest.fail('reran labels'))
            patch.setattr('csmodernmap.layers.poi_icon_layer.POIIconLayer.render', lambda *a: pytest.fail('reran POI'))
            changed = build(city_job, draft=True)
        cold = build_city_artwork(job, document, session=DocumentSession(document), draft=True, document_epoch=0, revision=1)
        assert changed.to_dict() == cold.to_dict()
        with render_artwork(changed) as actual, render_artwork(cold) as expected:
            assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize('background', ['#e7f0e4', '#101010'])
def test_background_reuses_layout_and_updates_frozen_export(city_job, monkeypatch, background):
    _, job, document, session = city_job
    job['_preview_binding'] = {'sceneId': 'old', 'revision': 1}
    first = build(city_job, draft=True)
    before = first.to_dict()
    job['ui']['style_overrides'][job['style']]['canvas']['background'] = background
    job['_preview_binding'] = {'sceneId': 'new', 'revision': 2}
    diagnostics = {}
    with monkeypatch.context() as patch:
        patch.setattr('csmodernmap.labeling.LabelPipeline.run',
                      lambda *a, **k: pytest.fail('Background change reran layout'))
        updated = build_city_artwork(job, document, session=session, draft=True,
            document_epoch=0, revision=2, diagnostics=diagnostics)
    actual = updated.to_dict()
    assert diagnostics['reusedLayout'] and diagnostics['timings']['layout'] == 0
    assert actual['objects'] == before['objects'] and actual['resources'] == before['resources']
    assert actual['previewBase']['sceneId'] == 'new' and actual['previewBase']['revision'] == 2
    assert actual['revision'] == actual['previewBase']['layoutRevision'] == 2
    assert actual['background'] == background+'ff' and actual['styleId'] != before['styleId']
    assert first.to_dict() == before
    # 新的正式底图配方采用新颜色，旧版仍保留原配方；与独立重建逐像素相同。
    cold = build_city_artwork(job, document, session=DocumentSession(document), draft=True,
                             document_epoch=0, revision=2)
    assert cold.to_dict() == actual
    with render_artwork(updated) as output, render_artwork(cold) as expected:
        assert ImageChops.difference(output.convert('RGB'), expected.convert('RGB')).getbbox() is None
        assert output.getpixel((0, 0))[:3] == tuple(bytes.fromhex(background[1:]))


@pytest.mark.parametrize('change', ['font-size', 'rotation'])
def test_layout_dependencies_invalidate_reuse(city_job, change):
    _, job, _, _ = city_job
    first = build(city_job, draft=True)
    style = job['ui']['style_overrides'][job['style']]
    if change == 'font-size':
        style['labels']['road']['size'] += 12
    else:
        job['ui']['rotation'] = 90
    diagnostics = {}
    changed = build(city_job, draft=True, diagnostics=diagnostics)
    assert not diagnostics['reusedLayout']
    assert diagnostics['timings']['layout'] > 0
    assert changed.digest != first.digest


def test_road_bounds_are_shared_by_layout_and_repeated_paint(city_job, monkeypatch):
    measured = []
    getbbox = ImageFont.FreeTypeFont.getbbox

    def record(font, text, *args, **kwargs):
        if text == 'Named Road':
            measured.append(font)
        return getbbox(font, text, *args, **kwargs)

    monkeypatch.setattr(ImageFont.FreeTypeFont, 'getbbox', record)
    objects = build(city_job, draft=True).to_dict()['objects']
    assert sum(obj.get('title') == 'Named Road' for obj in objects) > 1
    assert len(measured) == 1


@pytest.mark.parametrize('scene', ['city_job', 'transit_job'])
def test_names_share_one_raster_font_per_capture(scene, request, monkeypatch):
    from test_transit_artwork import build as build_transit

    data = request.getfixturevalue(scene)
    render = build if scene == 'city_job' else build_transit
    variants = []
    font_variant = ImageFont.FreeTypeFont.font_variant

    def record(font, *args, **kwargs):
        variants.append(font)
        return font_variant(font, *args, **kwargs)

    monkeypatch.setattr(ImageFont.FreeTypeFont, 'font_variant', record)
    for capture_count in (1, 2):
        objects = render(data).to_dict()['objects']
        assert sum(':name:' in obj['id'] for obj in objects) > 1
        assert len(variants) == capture_count


def test_text_reuse_distinguishes_font_size_text_and_stroke():
    from csmodernmap.artwork_capture import ArtworkCapture
    from csmodernmap.layers.label_layer import LabelLayer

    layer = LabelLayer()
    capture = ArtworkCapture()
    normal = layer._get_font(14)
    bold = layer._get_font(14, bold=True)
    assert capture.raster_font(normal, 56) is not capture.raster_font(bold, 56)
    assert capture.raster_font(normal, 57).size == 57
    for font, text, stroke in [(normal, 'Main', 1), (normal, 'Main', 3),
                               (normal, 'Longer road', 1), (bold, 'Main', 1)]:
        assert layer._text_bbox(font, text, stroke) == font.getbbox(text, stroke_width=stroke)


def test_label_font_resolved_once_per_size_and_render(monkeypatch):
    from csmodernmap.layers.label_layer import LabelLayer

    calls = []
    original = fonts._match

    def find(name, bold):
        calls.append((name, bold))
        return original(name, bold)

    monkeypatch.setattr(fonts, '_match', find)
    layer = LabelLayer()
    first = layer._get_font(12, 'Test')
    first_calls = list(calls)
    assert first_calls
    assert layer._get_font(12, 'Test') is first
    assert calls == first_calls
    LabelLayer()._get_font(12, 'Test')
    assert calls == first_calls * 2


def test_font_face_reused_only_within_render(monkeypatch, tmp_path):
    calls = []
    chosen = [tmp_path/'one.ttf']
    def find(name, bold):
        calls.append((name, bold))
        return fonts.FontFace(chosen[0], 0)
    monkeypatch.setattr(fonts, '_match', find)
    with fonts.font_resolution_scope():
        for _ in range(3):
            assert fonts.resolve_font_face('Test').path == chosen[0]
    assert len(calls) == 1
    chosen[:] = [tmp_path/'new.ttf']
    with fonts.font_resolution_scope():
        assert fonts.resolve_font_face('Test').path == chosen[0]
    assert len(calls) == 2


def test_bundled_poi_mapping_is_read_once(monkeypatch):
    from csmodernmap.services.poi import direct_mapping
    reads = []
    read = direct_mapping._read

    def track(path, *args):
        reads.append(path)
        return read(path, *args)

    direct_mapping.clear_cache()
    monkeypatch.setattr(direct_mapping, "_read", track)
    path = direct_mapping.bundled_path()
    snapshot = direct_mapping.load_mapping_snapshot(path)
    assert snapshot is direct_mapping.load_mapping_snapshot(defaults=True)
    assert reads == [path]


def test_poi_mapping_cache_follows_content_not_temporary_filename(city_job, monkeypatch, tmp_path):
    from csmodernmap.services.poi.direct_mapping import save_mapping
    _, _, _, session = city_job
    entry = {"game": "cs1", "id": "test", "display": True, "icons": {"cn_icons": ""}}
    mapping = {"cs1::test": entry}
    paths = [tmp_path / "first.json", tmp_path / "second.json"]
    for path in paths:
        save_mapping(mapping, path)
    calls = []

    def produce(*args, direct, **kwargs):
        calls.append(direct["cs1::test"]["display"])
        return direct

    monkeypatch.setattr("csmodernmap.services.poi.service.produce", produce)
    first = session.poi_catalog(override_path=paths[0])
    assert session.poi_catalog(override_path=paths[1]) is first
    entry["display"] = False
    save_mapping(mapping, paths[1])
    changed = session.poi_catalog(override_path=paths[1])
    assert changed != first and calls == [True, False]


def test_transit_session_reuse_preserves_selection_and_station_identity(transit_job):
    from csmodernmap.transit_context import build_transit_context
    from csmodernmap.gui_render_worker import _load_ui_style
    job, _, session = transit_job
    data = session._legacy_view()
    cfg = _load_ui_style(job['ui'], job['style']).get('transports')
    first = build_transit_context(data, cfg, ['Metro', 'Bus'], session=session)
    second = build_transit_context(data, cfg, ['Metro', 'Bus'], session=session)
    cold = build_transit_context(data, cfg, ['Metro', 'Bus'])
    assert first[0] is second[0]
    assert first[0].stops == cold[0].stops
    assert [(s.id, s.member_stop_keys) for s in first[0].stations] == [
        (s.id, s.member_stop_keys) for s in cold[0].stations]
    selected = build_transit_context(data, dict(cfg, enabled_line_ids=[2]), ['Metro', 'Bus'], session=session)
    assert [line.id for line in selected[0].lines] == [2]
    assert selected[0] is not first[0]
