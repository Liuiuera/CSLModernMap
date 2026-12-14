import os

import pytest

from csmodernmap.cmm import (MapDocument, Metadata, NetworkKind, NetworkNode,
    NetworkSegment, Origin, Polyline, RoadLevel, SegmentMode, Terrain, TransitKind,
    Vec3, load_document)
from csmodernmap.cmm.document_view import MapDocumentView
from csmodernmap.services.transit.geometry import resolve_route_geometry


@pytest.mark.parametrize('game', ['cs1', 'cs2'])
@pytest.mark.parametrize('kind', [TransitKind.BUS, TransitKind.TROLLEYBUS, TransitKind.TRAM, TransitKind.SHIP])
def test_game_paths_can_reference_roads(game, kind):
    points = (Vec3(0, 0, 0), Vec3(10, 0, 0))
    document = MapDocument(metadata=Metadata(Origin(game, 'test', 'test')),
        sea_level=0, nodes=[NetworkNode(1, points[0]), NetworkNode(2, points[1])],
        networks=[NetworkSegment(10, NetworkKind.ROAD, 1, 2,
            Polyline(points), SegmentMode.GROUND, 12,
            level=RoadLevel.BRANCH),
            NetworkSegment(11, NetworkKind.STOP_LINE, 1, 2,
                Polyline(points), SegmentMode.GROUND, 0, transit_for=kind,
                path_segment_ids=[10])], buildings=[], districts=[],
        stops=[], transit_lines=[], routes=[], terrain=Terrain())
    errors = [issue.code for issue in document.validate() if issue.severity == 'error']
    assert not errors


def test_shared_road_keeps_all_track_types_and_one_growth_stage():
    from csmodernmap.layers.railway_layer import RailwayLayer

    doc = MapDocument.from_dict({
        "metadata": {"origin": {"game": "cs2"}},
        "networks": [{"id": 10, "kind": "ROAD", "level": "BRANCH", "start_id": 1, "end_id": 2,
                      "geometry": [[0, 0, 0], [20, 0, 0]], "track_kinds": ["TRAM", "RAIL"]}],
    })
    restored = MapDocument.from_dict(doc.to_dict())
    chains = RailwayLayer().dated_chains(restored, {10: 27})
    assert len(restored.networks) == 1
    assert [(stage, level) for stage, _, _, level in chains["tram"]] == [(27, None), (27, "branch")]
    assert [(stage, list(points)) for stage, points, _, _ in chains["train"]] == [
        (27, list(restored.networks[0].geometry.points))]


def test_production_cs1_transit_paths_roundtrip():
    path = os.environ.get('CS1_TRANSIT_FIXTURE')
    if not path:
        pytest.skip('set CS1_TRANSIT_FIXTURE to the C# harness output')
    document = load_document(path)
    assert not [issue for issue in document.validate() if issue.severity == 'error']
    assert document.network(111).path_segment_ids == [30, 10]
    view = MapDocumentView(document)
    expected = {'bus': (10, 20, 40), 'tram': (10, 30, 30),
                'trolleybus': (10, 20, 40)}
    for transport in view.transports:
        geometry = resolve_route_geometry(view, transport)
        assert geometry.kind.value == 'path_chain'
        assert geometry.path_segment_ids == expected[transport.type.casefold()]
        assert len(geometry.points) > len(transport.stops)
