"""Optional checks against archives from the CS1 game assemblies."""
import io
import os

import pytest
from PIL import Image

from csmodernmap.cmm import load_document


def test_native_hundred_tiles_trees():
    path = os.environ.get("CS1_HUNDRED_TILES_FIXTURE")
    if not path:
        pytest.skip("Set CS1_HUNDRED_TILES_FIXTURE to the C# HundredTiles test archive")
    doc = load_document(path, validate=True)
    trees = doc.trees
    assert trees.count == 3 and not doc.forests
    assert [(t.asset, t.kind, t.form, t.foliage_color) for t in trees.types] == [
        ("Pine01Winter", "tree", "conifer", None), ("Bush02", "shrub", "unknown", None)]
    assert trees.x.tolist() == [-7, 22, 9600]
    assert trees.z.tolist() == [-21, -21, -21]
    assert trees.y.tolist() == [3.5, 3.5, 3.5]
    assert trees.type_id.tolist() == [0, 1, 0]
    # Game scale for slots 5 and 262145, with unknown shrub height in between.
    assert trees.height.tolist() == [26, 0, 15]
    assert trees.flags.tolist() == [0, 0, 0]


@pytest.mark.parametrize("region", [(-8640, -8640, 10560, 10560), (8640, 8640, 10560, 10560)])
def test_native_hundred_tiles_render(region, tmp_path, modern_style):
    import base64
    import gzip
    import json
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
    style = modern_style.merged({"canvas": {"background": "#ffffff"}, "built_area": {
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
    def features(name):
        packed = embedded["sources"][name + ".geojson"]["gzip"]
        return json.loads(gzip.decompress(base64.b64decode(packed)))["features"]

    roads = features("roads")
    assert any(feature["properties"]["roadId"] == 28154 for feature in roads)
    for name in ("buildings", "districts", "zones"):
        assert features(name), name


@pytest.mark.parametrize(("fixture_var", "archive_version", "gzip_version"), [
    ("CS1_CMM11_FIXTURE_DIR", "cmm1.1", "cmm-v1"),
    ("CS1_CMM12_FIXTURE_DIR", "cmm1.2", "cmm1.2"),
])
def test_native_cs1_archive_cross_language(fixture_var, archive_version, gzip_version):
    import os
    from pathlib import Path
    directory = os.environ.get(fixture_var)
    if not directory:
        pytest.skip(f"set {fixture_var} to the native {archive_version} example directory")
    root = Path(directory)
    path = root / 'native-pending-satellite.cmm'
    if archive_version == 'cmm1.1' and not path.exists():
        path = root / 'native-satellite.cmm'
    sat = load_document(path)
    city = load_document(root / 'native-city.cmm')
    assert sat.schema_version == city.schema_version == archive_version
    assert sat.networks[0].to_dict() == city.networks[0].to_dict()
    if archive_version == "cmm1.1":
        legacy = load_document(root / 'legacy-city.cmm.gz')
        assert legacy.schema_version == gzip_version
        assert legacy.networks[0].to_dict() == city.networks[0].to_dict()
    if archive_version == 'cmm1.1' and sat._satellite_png is not None:
        assert not sat._satellite_layers
        with Image.open(io.BytesIO(sat._satellite_png)) as image:
            assert image.size == (4096, 4096)
            image.load()
    else:
        assert sat._satellite_png is None and set(sat._satellite_layers) == {'land', 'water'}
        for kind, png in sat._satellite_layers.items():
            with Image.open(io.BytesIO(png)) as layer:
                assert layer.size in ((4096, 4096), (8192, 8192))
                assert layer.mode == ('RGB' if kind == 'land' else 'RGBA')
                layer.load()
    assert city._satellite_png is None and city._satellite_info is None and not city._satellite_layers
