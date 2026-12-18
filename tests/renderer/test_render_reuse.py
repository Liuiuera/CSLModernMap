"""Regression checks for reusing preview geometry and raster fast paths."""
import pickle
from types import SimpleNamespace

import contourpy
import numpy as np
from PIL import Image, ImageFilter
import pytest

from csmodernmap import preview_road_order as roads
from csmodernmap.cmm import DocumentSession
from csmodernmap.cmm.surface_model import SurfaceField, WorldTransform
from csmodernmap.layers.poi_icon_layer import POIIconLayer, _sublayer_config
from csmodernmap.preview_scene import _write_distance_texture
from csmodernmap.services.poi.ownership import POI_GROUPS
from csmodernmap.services.surface_renderer import composite_distance_fill
from csmodernmap.terrain import elevation_rasterizer, elevation_table
from csmodernmap.zone_geometry import grid_rings
from road_fixtures import joined_surfaces
from test_surface_model import _document


def test_background_reuses_only_completed_document_geometry():
    session = DocumentSession(_document())
    scene = joined_surfaces(narrow=True)
    session.service_cache.put("road_scene", {}, scene)
    session.service_cache.put("preview_only", {}, object())
    fast = session.road_order(accurate=False)
    assert session._pending_road_geometry is not None
    assert pickle.loads(pickle.dumps(session))._pending_road_geometry is None
    early = session.for_background_render()
    assert early._pending_road_geometry is None
    exact = session.road_order()
    assert session._pending_road_geometry is None
    surface = session.surface_model({"cell_meters": 32})
    job = session.for_background_render()
    assert job.preview_id != session.preview_id
    assert job.service_cache.get("preview_only", {}) is None
    assert early.road_order(accurate=False) is fast
    assert early.road_order() is not exact
    assert job.road_scene() is scene
    assert job.road_order() is exact and job.road_order(accurate=False) is fast
    assert exact.pieces[1][0].rings is fast.pieces[1][0].rings
    assert exact.pieces[1][0].boundaries != fast.pieces[1][0].boundaries
    assert exact.pieces == roads.build_road_order(scene).pieces
    assert job.surface_model({"cell_meters": 32}) is surface
    assert job.surface_model({"cell_meters": 64}) is not surface
    assert len(session._surface_cache) == 1
    job.release()
    assert session.surface_model({"cell_meters": 32}) is surface
    assert session.road_order() is exact
    session.release()
    assert session.for_background_render().road_scene() is not scene


def test_base_and_exact_build_shared_geometry_once(monkeypatch):
    session = DocumentSession(_document())
    scene = joined_surfaces(narrow=True)
    session.service_cache.put("road_scene", {}, scene)
    base = session.road_order(accurate=False)
    monkeypatch.setattr(roads, "prepare_road_geometry", lambda *_: pytest.fail("repeated geometry"))
    exact = session.road_order()
    assert all(exact.pieces[k][0].rings is v[0].rings for k, v in base.pieces.items())


def test_connected_road_rings_extracted_once(monkeypatch):
    scene = joined_surfaces(narrow=True)
    calls = []
    original = roads._rings

    def record(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(roads, "_rings", record)
    order = roads.build_road_order(scene, accurate=True)
    assert len(calls) == len(scene.roads)
    assert all(order.pieces[r.id][0].boundaries for r in scene.roads)


@pytest.mark.parametrize("count", [1, 24, 25])
def test_boundary_index_keeps_intersections_just_outside_endpoint(count):
    edge = ((1., 0.0000005), (1., 1.))
    index = roads._BoundaryIndex([edge] * count)
    a, b = (0., 0.), (2., 0.)
    assert len(roads._edge_spans(a, b, index.candidates(a, b))) == 2


def test_hidden_poi_avoids_preparation_and_lazy_catalog(monkeypatch, modern_style):
    session = DocumentSession(_document())
    session._prepare_style = modern_style
    icons = dict.fromkeys(POI_GROUPS, False)
    cfg = modern_style.data["poi_icons"]
    cfg["visibility_snapshot"] = {"icons": icons, "names": dict.fromkeys(POI_GROUPS, True)}
    monkeypatch.setattr(session, "poi_catalog", lambda *a, **kw: pytest.fail("built unused catalog"))
    layer = POIIconLayer()
    layer.prepare(session, None)
    layer.render(SimpleNamespace(shared={}, session=session, style=modern_style, detail_policy=None), session.document)
    assert layer._prepared == {}
    icons["transit"] = True
    assert _sublayer_config(cfg, "transit", None, False)
    assert _sublayer_config(cfg, "building", None, False) is None
    del icons["area"]
    assert _sublayer_config(cfg, "building", None, False)
    icons["area"] = False
    assert _sublayer_config({**cfg, "text_only": True}, "building", None, False)


def test_visible_poi_candidates_are_prepared_once_per_job(monkeypatch, modern_style):
    from csmodernmap.layers import poi_icon_layer as layer
    from csmodernmap.services.poi import PoiCatalog
    session = DocumentSession(_document())
    session._prepare_style = modern_style
    cfg = modern_style.data["poi_icons"]
    cfg["visibility_snapshot"] = {"icons": dict.fromkeys(POI_GROUPS, True)}
    monkeypatch.setattr(session, "poi_catalog", lambda *a, **kw: PoiCatalog(pois=()))
    building = layer.BuildingPOILayer()
    building.prepare(session, None)
    monkeypatch.setattr(layer, "visible_pois", lambda *_: pytest.fail("repeated visibility"))
    building.ctx = SimpleNamespace(shared={})
    for _ in range(2):
        assert building._service_poi_items(SimpleNamespace(buildings=[]), cfg, 0, set()) == []
    cfg["visibility_snapshot"]["icons"] = dict.fromkeys(POI_GROUPS, False)
    building.prepare(session, None)
    assert not building._prepared


def test_elevation_table_is_shared_only_within_job(modern_style):
    ctx = SimpleNamespace(style=modern_style, shared={})
    table = elevation_table(ctx)
    assert elevation_table(ctx) is table
    assert elevation_table(SimpleNamespace(style=modern_style, shared={})) is not table


@pytest.mark.parametrize("blur,upscale", [(0, 1), (1.5, 2), (2, 4)])
def test_cropped_grid_preserves_full_grid_contours(blur, upscale):
    arr = np.zeros((135, 167), dtype=np.uint8)
    arr[41:85, 59:118] = 1
    arr[51:72, 68:104] = 0
    arr[0:14, 91:125] = 1
    actual = grid_rings(arr, 1, 3.7, -123.4, -456.7, upscale, blur)
    img = Image.fromarray(arr * 255).filter(ImageFilter.GaussianBlur(blur))
    img = img.resize((img.width * upscale, img.height * upscale), Image.Resampling.BILINEAR)
    grid = np.asarray(img, dtype=np.float32) / 255
    lines, offsets = contourpy.contour_generator(z=grid).filled(.5, 1.5)
    expected = [(-123.4, -456.7) + (line[i:j] + .5) * (3.7 / upscale)
                for line, ends in zip(lines, offsets) for i, j in zip(ends, ends[1:])]
    assert len(actual) == len(expected) >= 3
    for result, reference in zip(actual, expected):
        np.testing.assert_array_equal(result, reference)
    assert grid_rings(arr, 2, 1, 0, 0, upscale, blur) == []


@pytest.mark.parametrize("mode", ["RGB", "RGBA"])
def test_hard_blocks_and_distance_texture_match_full_sampling(tmp_path, mode):
    grid = np.full((150, 143), 1000, np.float32)
    grid[57:76, 59:72] = -80
    grid[:6, :4] = 0
    field = SurfaceField(grid, "built_area_distance", "linear")
    world = WorldTransform(0, 0, 8, *grid.shape)
    transform = lambda x, z: (1040.25 - z, 1021.75 - x)
    result = Image.new(mode, (1543, 1055), "white")
    reference = result.copy()
    # Independently sample the complete image, including the empty blocks.
    affine = (0, -1/8, (1021.75-4)/8, -1/8, 0, (1040.25-4)/8)
    sampled = Image.fromarray(grid).transform(result.size, Image.Transform.AFFINE, affine,
        resample=Image.Resampling.BILINEAR, fillcolor=32767.0)
    mask = Image.fromarray((np.asarray(sampled) <= 60).astype(np.uint8)*255)
    color = (7, 11, 19, 255) if mode == "RGBA" else (7, 11, 19)
    reference.paste(color, (0, 0, *result.size), mask)
    composite_distance_fill(result, field, world, transform, (7, 11, 19),
                            buffer_meters=60, edge_meters=0)
    assert result.tobytes() == reference.tobytes()
    assert result.getpixel((511, 512)) == color
    _write_distance_texture(tmp_path, field, 1)
    with Image.open(tmp_path / "built-area-surface.png") as image:
        rgb = np.asarray(image, dtype=np.int32)
    np.testing.assert_array_equal(rgb[..., 0] * 256 + rgb[..., 1] - 32768, grid)


@pytest.mark.parametrize("bands", [1, 7, 16, 17])
def test_palette_matches_searchsorted_at_exact_and_repeated_thresholds(bands):
    thresholds = np.arange(bands, dtype=np.float32) // 2
    colors = np.arange(bands * 3, dtype=np.uint8).reshape(-1, 3)
    values = np.stack([thresholds - .001, thresholds, thresholds + .001])
    values = np.vstack([values, np.full_like(thresholds, np.nan),
                        np.full_like(thresholds, np.inf), np.full_like(thresholds, -np.inf)])
    expected = colors[np.clip(np.searchsorted(thresholds, values, side="left") - 1, 0, bands - 1)]
    np.testing.assert_array_equal(elevation_rasterizer(thresholds, colors, False)(values), expected)


@pytest.mark.parametrize("kind", ["DISTRICT", "PARK_ZONE"])
def test_grid_fill_and_stroke_share_one_contour_with_preview(monkeypatch, kind):
    from csmodernmap import zone_geometry
    from csmodernmap.cmm.model import District, DisplayName, Vec2
    from csmodernmap.layers.base import RenderContext
    from csmodernmap.layers.district_layer import DistrictLayer
    from csmodernmap.layers.zone_layer import ZoneLayer
    from csmodernmap.preview_scene import _area_features

    document = _document()
    district = District(7, DisplayName("grid"), kind, "PARK",
                        [Vec2(x, z) for x in range(-45, 46, 10) for z in range(-45, 46, 10)])
    document.districts = [district]
    calls = []
    original = zone_geometry.grid_rings

    def record(mask, value, cell, *args, **kwargs):
        calls.append((value, cell))
        return original(mask, value, cell, *args, **kwargs)

    monkeypatch.setattr(zone_geometry, "grid_rings", record)
    layer = DistrictLayer() if kind == "DISTRICT" else ZoneLayer()
    style = {layer.name: {"border_width": 2, "fill_alpha": 100}}
    image = Image.new("RGB", (160, 160))
    layer.render(RenderContext(image, None, lambda x, z: (80-z, 80-x), style,
                               -80, -80, 80, 80), document)
    assert image.getbbox() and calls == [(1, 10)]
    inferred = _area_features(document, {"style": style})
    assert len(inferred[kind == "PARK_ZONE"]) == 1
    district.grid_cell = 10
    assert inferred == _area_features(document, {"style": style})
    assert calls == [(1, 10)] * 3


@pytest.mark.parametrize("aa", [1, 2])
def test_tiles_share_the_canvas_transform_and_final_zoom(modern_style, monkeypatch, aa):
    from csmodernmap import renderer
    from csmodernmap.layers.building_layer import BuildingLayer

    calls = []
    build = renderer._build_transform

    def track(width, height, *args, **kwargs):
        calls.append((width, height))
        return build(width, height, *args, **kwargs)

    monkeypatch.setattr(renderer, "_build_transform", track)
    painter = renderer.Renderer(modern_style, 320, 192, rotation=90)
    painter.tile_size = 96
    painter.add_layer(BuildingLayer())
    with painter.render(_document(), region=(-100, -60, 100, 60), aa_downsample=aa) as image:
        assert image.size == (320, 192)
    assert calls == ([(320, 192)] if aa == 1 else [(320, 192), (640, 384)])
