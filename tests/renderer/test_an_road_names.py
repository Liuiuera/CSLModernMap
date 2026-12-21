"""A&N group membership is independent of vanilla road chains."""
import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest

from csmodernmap.cmm import MapDocument, dump_json, load_document
from csmodernmap.labeling.collectors import collect_road_names
from csmodernmap.labeling.road_paths import street_chains
from csmodernmap.preview_scene import _street_label_features

MEMBER = "an-road-names.json"


def example():
    city = MapDocument.from_dict({}).to_dict()
    city.update(schema_version="cmm1.2", an_road_names=MEMBER)
    city["metadata"]["origin"]["game"] = "cs2"
    city["networks"] = [
        dict(id=i, kind="ROAD", start_id=i, end_id=i + 1, game_name="原路",
             geometry=dict(points=[[100*i, 0, 0], [100*i + 100, 0, 0]]))
        for i in range(1, 5)]
    names = dict(version=1, roads=[
        dict(name="环湖路", source="custom", segments=[1, 3]),
        dict(name="G-2 北 京沪高速", source="game", segments=[2])])
    return city, names


def package(path, city, names):
    with ZipFile(path, "w") as archive:
        archive.writestr("city.json", json.dumps(city))
        if names is not None:
            archive.writestr(MEMBER, json.dumps(names))
    return path


def check_names(doc):
    features = _street_label_features(street_chains(doc))
    assert {p["roadId"]: (p["text"], p["nameSource"]) for p in
            (feature["properties"] for feature in features)} == {
        1: ("环湖路", "custom"), 2: ("G-2 北 京沪高速", "game"),
        3: ("环湖路", "custom"), 4: ("原路", "game")}
    assert [label.text for label in collect_road_names(doc)] == ["环湖路", "环湖路"]
    assert len(collect_road_names(doc, {"use_game_names": True})) == 4


def test_native_road_names():
    path = os.getenv("CMM_AN_FIXTURE")
    if not path:
        pytest.skip("Pass the second cs2-growth output path in CMM_AN_FIXTURE")
    doc = load_document(Path(path))
    assert doc.trees.count == 0
    check_names(doc)


def test_roundtrip_and_anonymize(tmp_path):
    city, names = example()
    doc = load_document(package(tmp_path / "src.cmm", city, names))
    check_names(doc)
    dest = tmp_path / "saved.cmm"
    dump_json(doc, dest)
    check_names(load_document(dest))
    with ZipFile(dest) as archive:
        raw = json.loads(archive.read("city.json"))
        assert raw["an_road_names"] == MEMBER and json.loads(archive.read(MEMBER)) == names
        assert all(n["game_name"] == "原路" and not n["display_name"] for n in raw["networks"])
    with pytest.raises(ValueError, match=MEMBER):
        dump_json(doc, tmp_path / "lossy.json")
    anonymous = tmp_path / "anonymous.cmm"
    dump_json(doc.anonymize(), anonymous)
    with ZipFile(anonymous) as archive:
        assert MEMBER not in archive.namelist()
        assert "an_road_names" not in json.loads(archive.read("city.json"))
    assert not street_chains(load_document(anonymous))
    del city["an_road_names"]
    old = load_document(package(tmp_path / "plain.cmm", city, None))
    assert [c.text for c in street_chains(old)] == ["原路"]


def test_satellite_and_road_names(tmp_path):
    from io import BytesIO
    from PIL import Image

    city, names = example()
    city["satellite"] = {"world_bounds_xz": [0, 0, 4, 4]}
    path = package(tmp_path / "satellite.cmm", city, names)
    png = BytesIO()
    Image.new("RGB", (4, 4)).save(png, "PNG")
    with ZipFile(path, "a") as archive:
        archive.writestr("satellite.png", png.getvalue())
    dump_json(load_document(path), path)
    doc = load_document(path)
    check_names(doc)
    assert doc._satellite_png == png.getvalue()
    with pytest.warns(UserWarning, match="Duplicate"), ZipFile(path, "a") as archive:
        archive.writestr(MEMBER, json.dumps(names))
    with pytest.raises(ValueError, match="Duplicate"):
        MapDocument.from_json(path)


@pytest.mark.parametrize("fault", ["missing", "undeclared", "version", "duplicate", "unknown", "kind", "empty", "source"])
def test_invalid_attachment(tmp_path, fault):
    city, names = example()
    if fault == "missing":
        names = None
    elif fault == "undeclared":
        del city["an_road_names"]
    elif fault == "version":
        names["version"] = 2
    elif fault == "duplicate":
        names["roads"][0]["segments"].append(2)
    elif fault == "unknown":
        names["roads"][0]["segments"].append(99)
    elif fault == "kind":
        city["networks"][0]["kind"] = "RAIL"
    elif fault == "empty":
        names["roads"][0]["name"] = " "
    elif fault == "source":
        names["roads"][0]["source"] = "unknown"
    with pytest.raises(ValueError, match=MEMBER):
        MapDocument.from_json(package(tmp_path / "broken.cmm", city, names))
