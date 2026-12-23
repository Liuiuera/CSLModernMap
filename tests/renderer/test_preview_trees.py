"""3D tree visibility, binary layout and independent preview/export regions."""
import base64
import json
import struct

import pytest

from csmodernmap.cmm import DocumentSession, MapDocument
from csmodernmap.cmm.trees import DEAD, TreeData, TreeType
from csmodernmap.export_clip import clip_scene_payload
from csmodernmap.preview_scene import PreviewSceneCompiler
from csmodernmap.preview_trees import has_trees, pack_trees
from csmodernmap.web_export_v2 import payload_from_preview_bundle

WORLD = [-512, -512, 512, 512]


def sample():
    types = (TreeType("A", "tree", "unknown", None), TreeType("B", "tree", "conifer", None),
             TreeType("C", "shrub", "unknown", None))
    # Include a coincident pair, a dead tree, a shrub, a road tree and an excluded upper edge.
    return TreeData(types, struct.pack(
        "<24f8H16B", 256, -0.01, -0.01, -512, 12, 13, 14, 512,
        32, -256, -256, -512, 0, 0, 0, 0, *([100]*8),
        0, 1, 0, 1, 0, 2, 1, 0, 0, 255, 25, 9, 11, 4, 5, 42,
        0, 0, 0, 0, DEAD, 0, 1, 0))


def test_block_layout():
    trees = sample()
    assert not has_trees(None, WORLD)
    assert not has_trees(TreeData((), b""), WORLD)
    assert not has_trees(trees, [0, -1, 256, 100])
    packed = json.loads(pack_trees(trees, WORLD))
    assert (packed["v"], packed["blocks"], packed["count"]) == (1, 3, 4)
    data = base64.b64decode(packed["data"])
    assert list(struct.iter_unpack("<hhI", data[:24])) == [(-2, -2, 0), (-1, -1, 1), (1, 0, 3)]
    assert list(struct.iter_unpack("<HHBB", data[24:])) == [
        (0, 0, 9, 2), (4095, 0, 255, 2), (4095, 0, 25, 0), (0, 512, 0, 0)]


@pytest.mark.parametrize("trees", [None, TreeData((), b""), sample()])
def test_scene_and_offline_region(trees, modern_style):
    doc = MapDocument.from_dict({"nodes": [{"id": 1, "pos": [0, 0, 0]}]}, trees=trees)
    bundle = PreviewSceneCompiler.compile_full(DocumentSession(doc), modern_style, 1, options={"bounds": WORLD})
    try:
        assert "preview3d" not in bundle.manifest
        if not trees or not trees.count:
            assert "trees3d" not in bundle.manifest and bundle.trees3d_payload() is None
            return
        name = bundle.manifest["trees3d"]["url"]
        assert bundle._trees is None
        full = payload_from_preview_bundle(bundle, navigation_enabled=False)
        cached = bundle.trees3d_payload()
        assert cached.decode() == full["embedded"]["sources"][name]
        for bounds, count in [([-1, -256, 0, 0], 2), ([-1, -256, 300, 40], 3), ([1, 1, 30, 30], 0)]:
            direct = payload_from_preview_bundle(bundle, region=bounds, navigation_enabled=False)
            repeated = clip_scene_payload(full, bounds)
            for payload in (direct, repeated):
                assert ("trees3d" in payload["manifest"]) == bool(count)
                assert (name in payload["embedded"]["sources"]) == bool(count)
            if count:
                source = direct["embedded"]["sources"][name]
                assert json.loads(source)["count"] == count
                assert repeated["embedded"]["sources"][name] == source
        assert bundle.trees3d_payload() is cached and json.loads(cached)["count"] == 4
    finally:
        bundle.close()
