"""Display geometry must keep topology, search data and precise output independent."""
from copy import deepcopy
from types import SimpleNamespace
from shapely.geometry import shape

from csmodernmap.export_clip import clip_collection
from csmodernmap.map_lod import _shared_paths, overview_roads
from csmodernmap.road_hierarchy import RoadLevel
from csmodernmap.web_tiles import EXTENT, _TileLayer


def test_preserve_connectors_without_promoting_dead_ends():
    def edge(i, a, b, level=RoadLevel.BRANCH, length=1):
        return SimpleNamespace(id=i, start_node_id=a, end_node_id=b, length=length, level=level)

    roads = [edge(1, 1, 2, RoadLevel.MAIN), edge(2, 4, 5, RoadLevel.HIGHWAY),
             edge(3, 2, 3), edge(4, 3, 4), edge(5, 3, 6), edge(6, 2, 4, length=20)]
    assert overview_roads(roads) == {1, 2, 3, 4}


def test_opposite_shared_edges_simplify_together_and_clip():
    path = [[0, 0], [1, .01], [2, 0], [3, .01], [4, 0]]
    features = [{"geometry": {"type": "Polygon", "coordinates": [
        line + [[line[-1][0], side], [line[0][0], side], line[0]]]}, "lod": {}}
        for line, side in [(path, 1), (path[::-1], -1)]]
    full = deepcopy(features)
    _shared_paths(features, .1)
    assert [f["geometry"] for f in features] == [f["geometry"] for f in full]
    a, b = [f["lod"]["middle"]["coordinates"][0] for f in features]
    assert a[:2] == [(0, 0), (4, 0)] == b[:2][::-1]
    features[0]["lod"]["district"] = {"type": "LineString", "coordinates": path}
    clip_collection({"type": "FeatureCollection", "features": features}, [[1, -2], [3, 2]])
    for tier in features[0]["lod"].values():
        assert shape(tier).bounds[::2] == (1, 3)


def test_vector_tile_clipping_keeps_junction_edges_on_the_same_grid():
    import mapbox_vector_tile
    from shapely import LineString

    features = [
        ({"type": "Polygon", "coordinates": [[(-.001, -.001), (.001, -.001), (.001, .001),
                                              (-.001, .001), (-.001, -.001)]]},
         {"featureId": "road", "geometryRole": "road-surface"}),
        ({"type": "LineString", "coordinates": [(-.001, .001), (.001, .001)]},
         {"featureId": "boundary", "geometryRole": "road-boundary"}),
    ]
    layer = _TileLayer(features, 192)
    size = 2 ** -16
    results = []
    for west, x in ((.5 - size, EXTENT), (.5, 0)):
        records = layer.features(west, .5 - size / 2, west + size, .5 + size / 2)
        tile = mapbox_vector_tile.encode({"name": "roads", "features": records},
                                       default_options={"extents": EXTENT, "check_winding_order": False})
        road, boundary = mapbox_vector_tile.decode(tile)["roads"]["features"]
        assert [road["properties"]["featureId"], boundary["properties"]["featureId"]] == ["road", "boundary"]
        seam = LineString([(x, 0), (x, EXTENT)])
        edge = shape(boundary["geometry"]).intersection(seam).y
        assert shape(road["geometry"]).intersection(seam).bounds[-1] == edge
        results.append(edge)
    assert results[0] == results[1]
