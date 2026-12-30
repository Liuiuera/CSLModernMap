"""Display detail must not change object data or routing topology."""
from copy import deepcopy

from csmodernmap.display_distance import tag_detail


def test_building_detail_protects_named_places_and_early_icons():
    ring = [[0, 0], [0, .00001], [.00001, .00001], [.00001, 0], [0, 0]]
    buildings = []
    for i, changes in enumerate(({}, {"height_m": 31}, {"height_m": 46}, {"height_m": 61},
                                 {"nameSource": "custom"}, {"height_m": None}, {}, {"innerDepth": 1},
                                 {"categoryId": "Assets.NAME[EU Residential Low]", "role": "RESIDENTIAL"},
                                 {"categoryId": "Assets.NAME[Hospital]", "role": "OTHER"})):
        props = dict(categoryId="ZONEDBUILDING_TITLE[Office]", category="office", buildingId=i,
                     nameSource="category", semanticLevel="BUILDING", role="OFFICE", parentPoiId="", height_m=10)
        buildings.append({"properties": {**props, **changes}, "geometry": {"type": "Polygon", "coordinates": [ring]}})
    icon = {"properties": {"sourceKind": "building", "sourceId": 6, "visibleZooms": [14, 15]}}
    sources = {"buildings.geojson": {"features": buildings}, "pois.geojson": {"features": [icon]}}
    original = deepcopy(sources)
    assert tag_detail(sources, road_detail=False)
    assert [f["properties"].pop("minDisplayZoom", 0) for f in buildings] == [15, 14, 13, 0, 0, 0, 0, 0, 15, 0]
    assert sources == original


def test_only_whole_isolated_paths_are_deferred_with_their_traffic():
    def road(i, x, name=""):
        ring = [[x, 0], [x, .001], [x+.001, .001], [x+.001, 0], [x, 0]]
        return {"id": str(i), "geometry": {"type": "Polygon", "coordinates": [ring]},
                "properties": dict(roadId=i, geometryRole="road-surface", rank=0, name=name,
                                   physicalWidth=5, level="branch", mode="ground")}

    roads = [road(1, 0), road(2, .001, "Main"), road(3, .005)]
    traffic = [{"properties": {"segmentId": i}} for i in (1, 2, 3)]
    sources = {"roads.geojson": {"features": roads}, "traffic.geojson": {"features": traffic},
               "navigation.json": {"edges": [], "transit": {"edges": []}}}
    original = deepcopy(sources)
    assert not tag_detail(sources, road_detail=False)
    assert sources == original
    assert tag_detail(sources, road_detail=True)
    for layer in (roads, traffic):
        assert [f["properties"].pop("minDisplayZoom", 0) for f in layer] == [0, 0, 14]
    assert sources == original
