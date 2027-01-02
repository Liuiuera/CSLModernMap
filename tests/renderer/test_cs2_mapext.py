"""CS2 expanded city coverage from archive through preview and output."""
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from csmodernmap import cli
from csmodernmap.cmm import DocumentSession, MapDocument, load_document
from csmodernmap.cmm.archive import write_archive
from csmodernmap.cmm.model import Grid
from csmodernmap.cmm.trees import TreeData, TreeType
from csmodernmap.engine.preview_inputs import source_options
from csmodernmap.engine.selection import Selection
from csmodernmap.export_region import document_bounds
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.map_extent import (document_city_bounds, document_has_outside_terrain,
                                    document_tile_grid, layer_grid_bounds)
from csmodernmap.preview_geojson import image_corners
from csmodernmap.preview_scene import PreviewSceneCompiler
from csmodernmap.services.forest import forest_grid
from csmodernmap.web_export_v2 import payload_from_preview_bundle


def square(size):
    half = size / 2
    return -half, -half, half, half


def terrain_metadata(span, outside, tile_grid=True):
    city = square(span)
    world = square(span * (4 if outside else 1))
    n = 2048 if outside else 512
    raw = {
        "schema_version": "cmm1.2",
        "metadata": {"origin": {"game": "cs2", "exporter": "CSLModernMapCs2"}},
        "terrain": {"rows": n, "cols": n, "origin": list(world[:2]), "cell": span / 512},
        "extensions": {"cs2": {"playable_bounds_xz": list(city), "terrain_bounds_xz": list(world)},
                       "map_tile_grid": {
            "columns": 23, "rows": 23, "origin": list(city[:2]),
            "tile_size_m": span / 23, "source": "runtime",
        } if tile_grid else {"source": "unavailable"}},
    }
    return raw


@pytest.mark.parametrize("span", [14336, 28672, 43008, 57344, 114688])
@pytest.mark.parametrize("outside", [False, True])
@pytest.mark.parametrize("tile_grid", [False, True])
def test_city_world_and_grid_are_independent(span, outside, tile_grid):
    doc = MapDocument.from_dict(terrain_metadata(span, outside, tile_grid))
    assert document_city_bounds(doc) == square(span)
    assert document_bounds(doc) == square(span * (4 if outside else 1))
    assert document_has_outside_terrain(doc) is outside
    grid = document_tile_grid(doc)
    if tile_grid:
        assert grid.limit(square(span)) == 23
    else:
        assert grid is None
    assert layer_grid_bounds(doc) == square(17280 if span == 14336 else span)
    forest = forest_grid(doc)
    assert forest.rows <= 2160 and forest.cols <= 2160


@pytest.mark.parametrize(("span", "min_zoom"), [(57344, 8), (114688, 7)])
def test_expanded_archive_preview_png_and_web(tmp_path, capsys, modern_style, span, min_zoom):
    city = square(span)
    raw = terrain_metadata(span, False, tile_grid=False)
    fixture = Path(__file__).parents[1] / "fixtures/tiny-city.cmm"
    facts = json.loads(fixture.read_text(encoding="utf-8"))
    # Move a town into the far half of the map, beyond the original 14 km city.
    def shifted(points):
        return [[x + 20000, y, z + 4000] for x, y, z in points]

    for node in facts["nodes"]:
        node["pos"], = shifted([node["pos"]])
    for road in facts["networks"]:
        road["geometry"] = shifted(road["geometry"])
        road["car_access"] = {"forward": "allowed", "backward": "allowed", "source": "fixture"}
    for building in facts["buildings"]:
        building["footprint"] = shifted(building["footprint"])
    for stop in facts["stops"]:
        stop["position"], = shifted([stop["position"]])
    raw.update({key: facts[key] for key in ("nodes", "networks", "buildings", "stops", "transit_lines", "routes")})
    raw["districts"] = [{"id": 1, "kind": "DISTRICT", "name": {"text": "东区", "source": "custom"},
                         "boundary": {"points": [[19800, 3800], [20200, 3800], [20200, 4200], [19800, 4200]]}}]
    raw["issues"] = [{"severity": "warn", "code": "TERRAIN_OUTSIDE_UNAVAILABLE", "message": "missing backdrop"}]
    height = np.full((512, 512), -10, dtype="f4")
    water = np.zeros_like(height)
    water[:256, 256:] = 7
    for name, grid in (("height", height), ("water_depth", water)):
        raw["terrain"][name] = Grid(512, 512, city[:2], span / 512, _values=grid).to_dict()
    x, z = np.meshgrid(np.arange(19900, 20400, 16), np.arange(4200, 4700, 16))
    trees = TreeData((TreeType("Tree", "tree", "unknown", None),),
                     x.astype("<f4").tobytes() + z.astype("<f4").tobytes() + bytes(x.size * 8))
    doc = MapDocument.from_dict(raw, trees=trees)
    image = io.BytesIO()
    Image.new("RGB", (32, 32), "tan").save(image, format="PNG")
    doc._satellite_png = image.getvalue()
    satellite_bounds = (12832, -3168, 27168, 11168)
    doc._satellite_info = {"world_bounds_xz": list(satellite_bounds), "output_size": 32}
    path = tmp_path / f"MapExt2-{span}m.cmm"
    write_archive(doc, path)

    assert cli.main(["info", str(path), "--fields", "bounds,worldBounds", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"] == {"bounds": list(city), "worldBounds": list(city)}

    backend = GuirBackend(None, persistent=False)
    backend.document = load_document(path)
    backend.session = DocumentSession(backend.document)
    try:
        profile = Selection(backend, tmp_path).profile()
        assert profile["available"] and profile["limit"] == 0 and not profile["hasOutside"]
        options = source_options(backend)
        assert tuple(options["bounds"]) == city
        bundle = PreviewSceneCompiler.compile_full(backend.session, modern_style, 1, options=options,
                                                   visibility={"satellite": True, "forest": True})
        try:
            manifest = bundle.manifest
            assert manifest["world"]["bounds"] == list(city)
            assert manifest["world"]["minZoom"] == min_zoom
            assert manifest["satelliteCorners"] == image_corners(satellite_bounds)
            for layer in ("districts", "roads", "water"):
                name = manifest["sources"][layer].split("?")[0]
                assert json.loads((bundle.root / name).read_bytes())["features"]
            assert manifest["surfaceFields"]["builtArea"]["worldBounds"] == list(city)
            assert manifest["surfaceFields"]["forest"]["worldBounds"] == list(city)
            payload = payload_from_preview_bundle(bundle, region=city)
            assert payload["manifest"]["world"]["bounds"] == list(city)
            assert payload["manifest"]["world"]["minZoom"] == min_zoom
            assert payload["manifest"]["satelliteCorners"] == image_corners(satellite_bounds)
            assert "satellite.png" in payload["embedded"]["images"]
            assert payload["embedded"]["sources"]["navigation.json"]["nodes"]
        finally:
            bundle.close()
    finally:
        backend.close()

    target = tmp_path / "map.png"
    args = ["export", str(path), "-o", str(target), "--size", "512", "--json"]
    assert cli.main([*args, "--set", "water.color=#00AA77"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["bounds"] == list(city)
    with Image.open(target) as output:
        rgb = output.convert("RGB")
        assert rgb.getpixel((384, 128)) == (0, 170, 119)
        assert rgb.getpixel((128, 128)) != (0, 170, 119)
