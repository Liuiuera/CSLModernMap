"""建筑名称开关只决定标注，搜索与卡片始终使用完整的场所信息。"""
import pytest

from csmodernmap.building_names import BuildingNames
from csmodernmap.cmm import DocumentSession, MapDocument
from csmodernmap.poi_color import POIColorResolver
from csmodernmap.preview_scene import _building_features


def scene(game, **fields):
    building = dict(id=1, role="COMMERCIAL", category_id="shop", category_name="商业",
                    category_locale="zh-CN", display_name="商业",
                    footprint=[[0, 0], [8, 0], [8, 8], [0, 8]])
    building.update(fields)
    doc = MapDocument.from_dict(dict(
        metadata={"origin": {"game": game}}, buildings=[building],
        networks=[dict(id=7, kind="ROAD", display_name="西门路", game_name="旧路")],
        districts=[dict(id=2, name="东湖区"),
                   dict(id=-3, kind="PARK_ZONE", zone_kind="CAMPUS", name="北岸大学")]))
    return DocumentSession(MapDocument.from_dict(doc.to_dict()))


def properties(session, enabled=False):
    names = BuildingNames(session.document.buildings, enabled)
    return _building_features(session, {}, names, POIColorResolver({}))[0]["properties"]


def test_cs1_uses_only_linked_street_and_exported_areas():
    session = scene("cs1", display_name="润发超市", access_segment_id=7, district_id=2, area_id=-3)
    p = properties(session)
    assert (p["name"], p["placeName"]) == ("商业", "润发超市")
    assert (p["districtName"], p["areaName"], p["address"]) == ("东湖区", "北岸大学", "西门路")
    session.document.network(7).display_name = ""
    assert properties(session)["address"] == "旧路"
    assert "address" not in properties(scene("cs1", access_segment_id=8))
    assert "address" not in properties(scene("cs1"))


@pytest.mark.parametrize("role,display,title", [
    ("COMMERCIAL", "商业", "湖滨商行"),
    ("OFFICE", {"source": "custom", "text": "东岸总部"}, "东岸总部"),
    ("RESIDENTIAL", "住宅", "128 解放大道"),
    ("RESIDENTIAL", "群星公寓", "群星公寓"),
])
def test_cs2_labels_and_place_names(role, display, title):
    category = "住宅" if role == "RESIDENTIAL" else "商业"
    session = scene("cs2", role=role, display_name=display, category_name=category,
                    brand_name="湖滨商行", address="128 解放大道")
    off, on = properties(session), properties(session, True)
    assert off["placeName"] == on["placeName"] == on["name"] == title
    assert off["name"] == (title if role == "OFFICE" else category)
    assert off["address"] == on["address"] == "128 解放大道"
    anonymous = session.document.anonymize().buildings[0]
    assert not anonymous.brand_name and not anonymous.address



def test_cs2_meshes_keep_own_geometry_but_share_the_building_address():
    document = MapDocument.from_dict({
        "metadata": {"origin": {"game": "cs2"}},
        "buildings": [
            {"id": 10, "role": "COMMERCIAL", "geometry_source": "cs2:structure-container",
             "child_ids": [1, 2], "brand_name": "West Market", "address": "32 West Street"},
            {"id": 1, "parent_id": 10, "geometry_source": "cs2:mesh-bounds",
             "footprint": [[0, 0], [10, 0], [10, 10], [0, 10]]},
            {"id": 2, "parent_id": 10, "geometry_source": "cs2:mesh-bounds",
             "footprint": [[1, 1], [3, 1], [3, 3], [1, 3]]},
        ],
    })
    session = DocumentSession(document)
    names = BuildingNames(document.buildings, use_game_names=True)
    features = _building_features(session, {}, names, POIColorResolver({}))
    assert {part["properties"]["buildingId"] for part in features} == {1, 2}
    assert features[0]["geometry"] != features[1]["geometry"]
    for part in features:
        props = part["properties"]
        assert (props["placeBuildingId"], props["placeName"], props["address"]) == (
            10, "West Market", "32 West Street")
