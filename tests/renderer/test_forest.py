"""林区图层的筛选、世界格网、渲染顺序及缓存。"""
import base64
import io
import json

import numpy as np
from PIL import Image
import pytest

from csmodernmap.cmm import DocumentSession, MapDocument
from csmodernmap.cmm.trees import TreeData, TreeType
from csmodernmap.layers.forest_layer import ForestLayer
from csmodernmap.layers.registry import painter_order_keys
from csmodernmap.preview_scene import PreviewSceneCompiler
from csmodernmap.renderer import Renderer
from csmodernmap.services.forest import THRESHOLDS, coverage, forest_surface
from csmodernmap.web_export_v2 import payload_from_preview_bundle


def city(spacing=16, row=False):
    x, z = np.meshgrid(np.arange(-120, 121, spacing), [0] if row else np.arange(-64, 65, spacing))
    payload = x.astype("<f4").tobytes() + z.astype("<f4").tobytes() + bytes(x.size*8)
    trees = TreeData((TreeType("Tree", "tree", "unknown", None),), payload)
    return MapDocument.from_dict({
        "metadata": {"origin": {"game": "cs1"}},
        "extensions": {"map_tile_grid": {"source": "unavailable"}},
        "nodes": [{"id": 1, "pos": [-220, 0, -120]}, {"id": 2, "pos": [220, 0, 120]}],
        "forests": [{"data": [0, 0]}],
    }, trees=trees)


def test_filter_and_coverage():
    assert coverage({}) == "standard" and THRESHOLDS["standard"] == (26, 12)
    with pytest.raises(ValueError, match="forest.coverage"):
        coverage({"coverage": "other"})
    assert forest_surface(DocumentSession(city(8, row=True)), "maximal")[0].data.min() > 0
    session = DocumentSession(city())
    previous = None
    for level in THRESHOLDS:
        field, world = forest_surface(session, level)
        assert world.rows < world.cols
        mask = field.data <= 0
        assert mask.any()
        if previous is not None:
            assert not (previous & ~mask).any()
        previous = mask
        assert forest_surface(session, level)[0] is field
        assert forest_surface(session.for_background_render(), level)[0] is field
    assert session.service_cache.get("forest", "minimal") is None


def test_preview_forest_lazy_revision_and_export(modern_style):
    session = DocumentSession(city())
    order = painter_order_keys()
    assert order.index("built_area") < order.index("forest") < order.index("water")
    first = PreviewSceneCompiler.compile_full(session, modern_style, 1, visibility={"forest": False})
    try:
        assert not (first.root/"forest-surface.png").exists()
        assert not json.loads((first.root/"forest.geojson").read_bytes())["features"]
        assert first.manifest["surfaceFields"]["forest"]["coverage"] == "standard"
        path = first.forest_path()
        before = path.read_bytes()
        pixels = np.asarray(Image.open(path)).astype("i4")
        assert np.array_equal(pixels[:, :, 0]*256 + pixels[:, :, 1] - 32768,
                              forest_surface(session, "standard")[0].data)
        for i, override in enumerate(({"color": "#00AA00"}, {"coverage": "maximal"}), 2):
            other = PreviewSceneCompiler.compile_full(session, modern_style.merged({"forest": override}),
                                                       i, previous=first)
            try:
                changed = {k for k, v in other.manifest["sourceRevisions"].items() if v == i}
                assert changed == ({"forest"} if i == 3 else set())
                assert (other.forest_path().read_bytes() == before) == (i == 2)
                assert other.trees3d_payload() == first.trees3d_payload()
                assert path.read_bytes() == before
            finally:
                other.close()
        region = [-80, -40, 80, 40]
        payload = payload_from_preview_bundle(first, region=region, navigation_enabled=False)
        assert payload["manifest"]["surfaceFields"]["forest"]["worldBounds"] == region
        assert not payload["manifest"]["layers"]["forest"]
        assert "forest-surface.png" in payload["embedded"]["images"]
    finally:
        first.close()


@pytest.mark.parametrize("trees", [None, TreeData((), b"")])
def test_legacy_forest_points_only_when_uncaptured(trees, modern_style):
    doc = city()
    doc.trees = trees
    bundle = PreviewSceneCompiler.compile_full(DocumentSession(doc), modern_style, 1)
    try:
        assert "forest" not in bundle.manifest["surfaceFields"]
        assert bool(json.loads((bundle.root/"forest.geojson").read_bytes())["features"]) == (trees is None)
    finally:
        bundle.close()


def test_cropped_forest_between_tree_trunks(modern_style):
    # 相邻树列位于 x = -8 和 8 米，中间的条带仍然是林区。
    region = [-6, -36, 6, 36]
    session = DocumentSession(city())
    bundle = PreviewSceneCompiler.compile_full(session, modern_style, 1, options={"bounds": region})
    try:
        payload = payload_from_preview_bundle(bundle, region=region, navigation_enabled=False)
        assert "trees3d" not in payload["manifest"]
        assert payload["manifest"]["surfaceFields"]["forest"]["worldBounds"] == region
        uri = payload["embedded"]["images"]["forest-surface.png"]
        with Image.open(io.BytesIO(base64.b64decode(uri.split(",")[1]))) as image:
            assert np.all(np.asarray(image)[:, :, 0] < 128)
    finally:
        bundle.close()


def test_rotated_png_matches_region(modern_style):
    session = DocumentSession(city())
    style = modern_style.merged({"forest": {"color": "#115533"}})

    def render(rotation):
        renderer = Renderer(style, 320, 320, rotation=rotation)
        renderer.add_layer(ForestLayer())
        return np.asarray(renderer.render(session.document, region=(-160, -160, 160, 160), session=session))

    flat, rotated = render(0), render(90)
    assert tuple(flat[160, 160, :3]) == (17, 85, 51)
    assert any(np.allclose(np.rot90(flat, n), rotated, atol=1) for n in (1, 3))
