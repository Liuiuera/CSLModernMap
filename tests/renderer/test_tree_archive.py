"""CMM trees v1 byte layout, attachment integrity and old-map compatibility."""
import json
import os
from pathlib import Path
import struct
from zipfile import ZipFile

import numpy as np
import pytest

from csmodernmap.cmm import MapDocument, TreeOwner, dump_json, load_document
from csmodernmap.cmm.archive import read_archive
from csmodernmap.cmm.trees import DEAD, OWNER_MASK


def sample():
    city = MapDocument.from_dict({}).to_dict()
    city.update(schema_version="cmm1.2", trees={
        "version": 1, "member": "trees.bin", "count": 3,
        "types": [
            dict(asset="松", kind="tree", form="conifer", foliage_color="#517a40"),
            dict(asset="Bush", kind="shrub", form="unknown", foliage_color=None),
        ],
    })
    payload = struct.pack("<9f3H6B", -1.5, 2, 3, 10, -20, 30, 100, 200, -5,
                          0, 1, 0, 7, 0, 255, 1, 10, 4)
    return city, payload


def package(path, city, payload):
    with ZipFile(path, "w") as out:
        out.writestr("city.json", json.dumps(city))
        if payload is not None:
            out.writestr("trees.bin", payload)
    return path


def test_column_views_and_roundtrip(tmp_path):
    city, payload = sample()
    src = package(tmp_path / "src.cmm", city, payload)
    doc = load_document(src)
    trees = doc.trees
    assert trees.count == 3 and trees.manifest() == city["trees"]
    assert not trees.x.flags.writeable and trees.x.base is trees.payload
    assert trees.x.tolist() == [-1.5, 2, 3]
    assert trees.z.tolist() == [10, -20, 30]
    assert trees.y.tolist() == [100, 200, -5]
    assert trees.type_id.tolist() == [0, 1, 0]
    assert trees.height.tolist() == [7, 0, 255]
    assert (trees.flags & OWNER_MASK).tolist() == [TreeOwner.ROAD, TreeOwner.BUILDING, TreeOwner.UNKNOWN]
    assert (trees.flags & DEAD).tolist() == [0, DEAD, 0]
    assert not doc.forests and not doc._satellite_info
    dest = tmp_path / "new.cmm"
    dump_json(doc, dest)
    assert load_document(dest).trees.payload == payload
    with ZipFile(dest) as archive:
        assert json.loads(archive.read("city.json"))["trees"] == city["trees"]
        assert archive.read("trees.bin") == payload
    assert len(read_archive(dest)) == 5
    with pytest.raises(ValueError, match="preserve"):
        dump_json(doc, tmp_path / "lossy.json")
    with pytest.raises(ValueError, match="trees.bin"):
        MapDocument.from_json(json.dumps(city))
    assert doc.anonymize().trees is None


@pytest.mark.parametrize("game", ["cs1", "cs2"])
def test_native_tree_archive(game, tmp_path):
    root = os.getenv("CMM_TREE_FIXTURE_DIR")
    if not root:
        pytest.skip("Pass the cmm-writers output directory in CMM_TREE_FIXTURE_DIR")
    doc = load_document(Path(root) / f"{game}-trees.cmm")
    city, payload = sample()
    assert doc.metadata.origin.game == game
    assert doc.trees.manifest() == city["trees"]
    assert doc.trees.payload == payload
    dest = tmp_path / "saved.cmm"
    dump_json(doc, dest)
    assert load_document(dest).trees.payload == payload


def test_large_native_tree_columns(tmp_path):
    root = os.getenv("CMM_TREE_FIXTURE_DIR")
    if not root:
        pytest.skip("Pass the cmm-writers output directory in CMM_TREE_FIXTURE_DIR")
    doc = load_document(Path(root) / "large-trees.cmm")
    trees = doc.trees
    assert trees.count == 1_000_003
    i = np.arange(trees.count, dtype=np.int32)
    assert np.array_equal(trees.x, i % 8000)
    assert np.array_equal(trees.z, -(i % 5000))
    assert np.array_equal(trees.y, i % 1000)
    assert not np.any(trees.type_id)
    assert np.array_equal(trees.height, i % 254 + 1)
    assert np.array_equal(trees.flags, i % 5 | ((i & 1) << 3))
    dest = tmp_path / "large.cmm"
    dump_json(doc, dest)
    assert load_document(dest).trees.payload == trees.payload


def test_trees_satellite_and_edits_are_independent(tmp_path):
    from io import BytesIO
    from PIL import Image

    city, payload = sample()
    city["satellite"] = {"world_bounds_xz": [0, 0, 4, 4]}
    path = package(tmp_path / "city.cmm", city, payload)
    png = BytesIO()
    Image.new("RGB", (4, 4)).save(png, "PNG")
    with ZipFile(path, "a") as out:
        out.writestr("satellite.png", png.getvalue())
        out.writestr("edits.json", '{"names":{"3":"park"}}')
    doc = load_document(path)
    dump_json(doc, path)
    result = load_document(path)
    assert result.trees.payload == payload
    assert result._satellite_png == png.getvalue()
    assert result._archive_edits == {"names": {"3": "park"}}


def test_legacy_forests_and_explicit_empty_capture(tmp_path):
    city, _ = sample()
    city.pop("trees")
    city["forests"] = [{"data": [1, 2]}]
    old = load_document(package(tmp_path / "old.cmm", city, None))
    assert old.trees is None and old.forests[0].data == [1, 2]
    city["trees"] = dict(version=1, member="trees.bin", types=[], count=0)
    doc = load_document(package(tmp_path / "zero.cmm", city, b""))
    assert doc.trees.count == 0 and doc.forests[0].data == [1, 2]


@pytest.mark.parametrize("bad", ["missing", "orphan", "duplicate", "length", "index", "nan", "version",
                                 "count", "owner", "reserved", "color", "asset", "form", "kind", "path"])
def test_malformed_trees_never_become_an_empty_forest(tmp_path, bad):
    city, data = sample()
    info = city["trees"]
    row = info["types"][0]
    if bad == "missing": data = None
    elif bad == "orphan": del city["trees"]
    elif bad == "length": data = data[:-1]
    elif bad == "index": data = data[:36] + b"\x02" + data[37:]
    elif bad == "nan": data = struct.pack("<f", np.nan) + data[4:]
    elif bad == "owner": data = data[:-1] + b"\x05"
    elif bad == "reserved": data = data[:-1] + b"\x10"
    elif bad == "version": info["version"] = 2
    elif bad == "count": info["count"] = 3.0
    elif bad == "color": row["foliage_color"] = "#xyz"
    elif bad == "asset": row["asset"] = " "
    elif bad in ("kind", "form"): row[bad] = "invalid"
    elif bad == "path": info["member"] = "../trees.bin"
    path = package(tmp_path / "bad.cmm", city, data)
    if bad == "duplicate":
        with pytest.warns(UserWarning, match="Duplicate"), ZipFile(path, "a") as archive:
            archive.writestr("trees.bin", data)
    with pytest.raises(ValueError, match="tree"):
        MapDocument.from_json(path, recover_records=True)
