"""Display geometry must keep topology, search data and precise output independent."""
from copy import deepcopy
from types import SimpleNamespace
from shapely.geometry import shape

from csmodernmap.export_clip import clip_collection
from csmodernmap.map_lod import compile_road_axes, overview_roads
from csmodernmap.preview_geojson import world_to_geo
from csmodernmap.road_hierarchy import ROAD_LEVEL_RANK, RoadLevel
from csmodernmap.web_tiles import EXTENT, _TileLayer


def test_preserve_connectors_without_promoting_dead_ends():
    def edge(i, a, b, level=RoadLevel.BRANCH, length=1):
        return SimpleNamespace(id=i, start_node_id=a, end_node_id=b, length=length, level=level)

    roads = [edge(1, 1, 2, RoadLevel.MAIN), edge(2, 4, 5, RoadLevel.HIGHWAY),
             edge(3, 2, 3), edge(4, 3, 4), edge(5, 3, 6), edge(6, 2, 4, length=20)]
    assert overview_roads(roads) == {1, 2, 3, 4}


def test_browsing_axes_use_full_source_road_across_order_fragments():
    points = [SimpleNamespace(x=x, z=z) for x, z in ((0, 0), (50, 3), (100, 0))]
    road = SimpleNamespace(id=1, start_node_id=10, end_node_id=11, length=100,
                           level=RoadLevel.HIGHWAY, mode="elevated", points=points, width=24)
    fragments = [{"properties": {"geometryRole": "road-surface", "featureId": f"fragment:{rank}",
                                  "roadId": road.id, "rank": rank, "flatGroup": 1, "sortKey": rank * 1000},
                  "geometry": {"type": "LineString", "coordinates": [[0, 0], [0, rank]]}}
                 for rank in (1, 2)]
    originals = deepcopy(fragments)
    tiers = compile_road_axes(SimpleNamespace(roads=[road]), fragments)

    for tier, axes in tiers.items():
        [axis] = axes
        expected = points if tier == "middle" else (points[0], points[-1])
        assert axis["geometry"]["coordinates"] == [tuple(world_to_geo(p.x, p.z)) for p in expected]
        props = axis["properties"]
        assert props["featureId"] == "fragment:1"
        assert props["styleKey"] == "highway:elevated"
        assert {"rank", "flatGroup"}.isdisjoint(props)
        assert props["sortKey"] == ROAD_LEVEL_RANK[RoadLevel.HIGHWAY]
        assert props.get("physicalWidth") == (24 if tier == "middle" else None)
    assert fragments == originals

    axes = {"type": "FeatureCollection", "features": tiers["middle"]}
    clip_collection(axes, [[-.001, .0001], [.001, .0008]])
    assert shape(axes["features"][0]["geometry"]).bounds[1::2] == (.0001, .0008)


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
