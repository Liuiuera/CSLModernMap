"""CS1 HundredTiles selection and production writer-to-renderer checks."""
import os
from types import SimpleNamespace as NS

import pytest

from csmodernmap import guir_backend
from csmodernmap.cmm import load_document
from style_fixtures import complete_style


def test_hundred_tiles_world_and_selection(monkeypatch):
    from csmodernmap.engine.selection import Selection
    from csmodernmap.export_region import document_bounds
    from csmodernmap.map_extent import document_city_bounds

    city = (-8640, -8640, 10560, 10560)
    northeast = (8640, 8640, 10560, 10560)
    monkeypatch.setattr(guir_backend, "save_settings", lambda *a: True)
    backend = guir_backend.GuirBackend(NS(call_soon=lambda *_: 1, call_later=lambda *a: 1, cancel=lambda *a: None))
    backend.source_file = "fixture.cmm"
    doc = NS(metadata=NS(origin=NS(game="cs1")))
    doc.extensions = {"map_tile_grid": {"columns": 10, "rows": 10,
                      "tile_size_m": 1920, "origin": [-8640, -8640]}}
    doc.terrain = NS(rows=1201, cols=1201, cell=16, origin=NS(x=-8648, z=-8648))
    backend.document = doc
    assert document_bounds(doc) == document_city_bounds(doc) == backend.world_rect() == city
    selection = Selection(backend, None)
    assert selection.preset({"tiles": 1})["bounds"] == (0, 0, 1920, 1920)
    with pytest.raises(ValueError, match="invalid range tile count"):
        selection.preset({"tiles": 11})
    preset = selection.preset({"tiles": 10})
    assert backend.capture_png_export_job("normal", region=preset["bounds"])["region"] == city
    assert backend.capture_png_export_job("normal", region=northeast)["region"] == northeast

    # A cropped raster still uses the original tile lattice.
    doc.terrain = NS(rows=121, cols=121, cell=16, origin=NS(x=8632, z=8632))
    assert document_bounds(doc) == (8632, 8632, 10560, 10560)
    doc.terrain = None
    assert document_bounds(doc) == city
    doc.extensions["map_tile_grid"]["columns"] = doc.extensions["map_tile_grid"]["rows"] = 9
    assert document_bounds(doc) == (-8640, -8640, 8640, 8640)


@pytest.mark.parametrize("region", [(-8640, -8640, 10560, 10560), (8640, 8640, 10560, 10560)])
def test_native_hundred_tiles_render(region, tmp_path):
    import base64
    import io
    import json
    from PIL import Image
    from csmodernmap.cmm import DocumentSession
    from csmodernmap.export_region import document_bounds
    from csmodernmap.layers.built_area_layer import BuiltAreaLayer
    from csmodernmap.preview_scene import PreviewSceneCompiler, world_to_geo
    from csmodernmap.renderer import Renderer
    from csmodernmap.web_export_v2 import export_preview_bundle

    path = os.environ.get("CS1_HUNDRED_TILES_FIXTURE")
    if not path:
        pytest.skip("Set CS1_HUNDRED_TILES_FIXTURE to the C# HundredTiles test archive")
    doc = load_document(path, validate=True)
    full = (-8640, -8640, 10560, 10560)
    assert document_bounds(doc) == tuple(doc._satellite_info["world_bounds_xz"]) == full
    assert doc.terrain.height.values.shape == (1201, 1201)
    assert doc.terrain.height.values[1, 0] == 2
    assert doc.terrain.height.values[-1, -1] == doc.terrain.water_depth.values[-1, -1] == 3
    session = DocumentSession(doc)
    style = complete_style({"canvas": {"background": "#ffffff"}, "built_area": {
        "enabled": True, "backend": "surface", "color": "#f00000", "buffer_meters": 0,
        "surface_cell_meters": 16, "opacity": 1, "include_parks": False}})
    renderer = Renderer(style, 1024, 1024)
    renderer.add_layer(BuiltAreaLayer())
    png = tmp_path / "map.png"
    renderer.render(doc, region=None if region == full else region, session=session).save(png)
    px = round((region[3] - 9610) * 1024 / (region[3] - region[1]))
    py = round((region[2] - 9610) * 1024 / (region[2] - region[0]))
    with Image.open(png) as img:
        assert img.getpixel((px, py))[:3] == (240, 0, 0)
        assert img.getpixel((0, 0))[:3] == (255, 255, 255)

    html = tmp_path / "map.html"
    bundle = PreviewSceneCompiler.compile_full(
        session, style, 1, options={"bounds": region},
        visibility={"satellite": True, "district": True, "zone": True})
    try:
        export_preview_bundle(bundle, "HundredTiles fixture", html, region=region, navigation_enabled=False)
    finally:
        bundle.close()
    payload = json.loads(html.read_text(encoding="utf-8").split(
        "<script>window.__CSL_SCENE__=", 1)[1].split(";</script>", 1)[0])
    manifest = payload["manifest"]
    assert tuple(manifest["world"]["bounds"]) == tuple(manifest["initialRegion"]) == region
    assert tuple(manifest["surfaceFields"]["builtArea"]["worldBounds"]) == region
    west, south, east, north = region
    assert manifest["satelliteCorners"] == [
        world_to_geo(east, north), world_to_geo(east, south),
        world_to_geo(west, south), world_to_geo(west, north)]
    embedded = payload["embedded"]
    image_data = embedded["images"]["satellite.png"].split(",", 1)[1]
    with Image.open(io.BytesIO(base64.b64decode(image_data))) as satellite:
        assert satellite.size == ((4096, 4096) if region == full else (410, 410))
        # The white reference square in the native land image rotates into the northeast corner.
        assert satellite.convert("L").point(lambda v: 255 if v > 180 else 0).getbbox() == (185, 184, 217, 216)
    roads = embedded["sources"]["roads.geojson"]["features"]
    assert any(feature["properties"]["roadId"] == 28154 for feature in roads)
    for name in ("buildings", "districts", "zones"):
        assert payload["embedded"]["sources"][name + ".geojson"]["features"], name


def test_unknown_grid_fits_available_objects_without_claiming_81_tiles():
    from csmodernmap.cmm import MapDocument
    from csmodernmap.export_region import document_bounds
    from csmodernmap.map_extent import document_tile_grid, layer_grid_bounds
    doc = MapDocument.from_dict({
        "schema_version": "cmm-v1", "metadata": {"origin": {"game": "cs1"}},
        "extensions": {"map_tile_grid": {"source": "unavailable"}},
        "nodes": [{"id": 1, "pos": [9500, 0, 9300]}],
        "buildings": [{"id": 8, "footprint": [[10900, 9700], [11100, 9700], [11100, 9900], [10900, 9900]]}],
    })
    assert document_tile_grid(doc) is None
    bounds = document_bounds(doc)
    assert bounds[0] < 9500 and bounds[1] < 9300
    assert bounds[2] > 11100 and bounds[3] > 9900
    assert layer_grid_bounds(doc) == bounds


def test_standard_grid_fallback_retains_outer_road_track_and_building(modern_style, tmp_path):
    import json
    from csmodernmap.cmm import DocumentSession
    from csmodernmap.export_region import document_bounds
    from csmodernmap.layers.building_layer import BuildingLayer
    from csmodernmap.layers.road_layer import RoadLayer
    from csmodernmap.preview_scene import PreviewSceneCompiler
    from csmodernmap.renderer import Renderer
    path = os.environ.get("CS1_UNKNOWN_GRID_FIXTURE")
    if not path:
        pytest.skip("Set CS1_UNKNOWN_GRID_FIXTURE to the production C# map-grid recovery archive")
    doc = load_document(path, validate=True)
    assert [(segment.id, segment.kind.value, segment.track_kinds) for segment in doc.networks] == [
        (7, "ROAD", ["TRAM"])]
    assert [building.id for building in doc.buildings] == [8]
    assert document_bounds(doc) == (-8640, -8640, 8640, 8640)
    assert doc.terrain.height.values.shape == doc.terrain.water_depth.values.shape == (1081, 1081)
    assert doc.terrain.height.values[-1, -1] == 3
    assert doc.terrain.water_depth.values[-1, -1] == 0.5
    # The C# fixture puts both objects outside the standard 81 tiles.
    bounds = (8000, 8000, 11500, 10500)
    session = DocumentSession(doc)
    bundle = PreviewSceneCompiler.compile_full(session, modern_style, 1, options={"bounds": bounds})
    try:
        assert tuple(bundle.manifest["world"]["bounds"]) == bounds
        roads = json.loads((bundle.root / "roads.geojson").read_text())["features"]
        buildings = json.loads((bundle.root / "buildings.geojson").read_text())["features"]
        tracks = json.loads((bundle.root / "railway.geojson").read_text())["features"]
        assert roads and buildings
        assert any(track["properties"]["railType"] == "tram" for track in tracks)
    finally:
        bundle.close()
    renderer = Renderer(modern_style, 512, 512)
    renderer.add_layer(RoadLayer())
    renderer.add_layer(BuildingLayer())
    image = renderer.render(doc, region=bounds, session=session)
    image.save(tmp_path / "unknown-grid.png")
    assert len(image.getcolors(512 * 512)) > 1
