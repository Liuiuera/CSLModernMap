"""公交地理走廊聚类与 LOOM 平行分道的单元测试。"""
import json
from types import SimpleNamespace

from csmodernmap._paths import resource_dir
from csmodernmap.carrier import build_bus_corridors, bus_corridors, order_corridors
from csmodernmap.carrier.bus_corridors import BusCorridor
from csmodernmap.cmm import DocumentSession, GeomKind, MapDocument
from csmodernmap.preview_scene import PreviewSceneCompiler
from csmodernmap.style import load_metro_style
from csmodernmap.transit_context import build_transit_context


def _make_bus_document():
    return MapDocument.from_dict({
        "schema_version": "cmm-v1",
        "metadata": {"origin": {"game": "cs2", "city_name": "BusTest"}},
        "nodes": [
            {"id": 1, "pos": [0, 0, 0]},
            {"id": 2, "pos": [200, 0, 0]},
            {"id": 3, "pos": [400, 0, 0]},
            {"id": 4, "pos": [200, 0, 120]},
        ],
        "networks": [
            {"id": 10, "kind": "ROAD", "level": "BRANCH", "mode": "GROUND", "start_id": 1, "end_id": 2,
             "geometry": {"points": [[0, 0, 0], [200, 0, 0]]}},
            {"id": 11, "kind": "ROAD", "level": "BRANCH", "mode": "GROUND", "start_id": 2, "end_id": 3,
             "geometry": {"points": [[200, 0, 0], [400, 0, 0]]}},
            {"id": 12, "kind": "ROAD", "level": "BRANCH", "mode": "GROUND", "start_id": 3, "end_id": 4,
             "geometry": {"points": [[400, 0, 0], [200, 0, 120]]}},
            {"id": 13, "kind": "ROAD", "level": "BRANCH", "mode": "GROUND", "start_id": 4, "end_id": 1,
             "geometry": {"points": [[200, 0, 120], [0, 0, 0]]}},
            {"id": -1, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 1, "end_id": 2,
             "geometry": {"points": [[0, 0, 0], [200, 0, 0]]}},
            {"id": -2, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 2, "end_id": 3,
             "geometry": {"points": [[200, 0, 0], [400, 0, 0]]}},
            {"id": -3, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 3, "end_id": 2,
             "geometry": {"points": [[400, 0, 0], [200, 0, 0]]}},
            {"id": -4, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 2, "end_id": 1,
             "geometry": {"points": [[200, 0, 0], [0, 0, 0]]}},
            {"id": -5, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 3, "end_id": 4,
             "geometry": {"points": [[400, 0, 0], [200, 0, 120]]}},
            {"id": -6, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 4, "end_id": 1,
             "geometry": {"points": [[200, 0, 120], [0, 0, 0]]}},
        ],
        "stops": [
            {"id": 1, "kind": "Bus", "position": [0, 0, 0], "name": {"text": "A", "source": "custom"}, "network_node_id": 1},
            {"id": 2, "kind": "Bus", "position": [200, 0, 0], "name": {"text": "B", "source": "custom"}, "network_node_id": 2},
            {"id": 3, "kind": "Bus", "position": [400, 0, 0], "name": {"text": "C", "source": "custom"}, "network_node_id": 3},
            {"id": 4, "kind": "Bus", "position": [200, 0, 120], "name": {"text": "D", "source": "custom"}, "network_node_id": 4},
        ],
        "transit_lines": [
            {"id": 101, "kind": "Bus", "name": "B1", "user_color": [255, 0, 0, 255]},
            {"id": 102, "kind": "Bus", "name": "B2", "user_color": [0, 128, 255, 255]},
        ],
        "routes": [
            {
                "id": 1001, "line_id": 101, "stop_ids": [1, 2, 3, 2], "is_closed": True,
                "geometry_kind": "path_chain",
                "path_segment_ids": [-1, -2, -3, -4],
                "legs": [
                    {"from_stop_index": 0, "to_stop_index": 1, "path_segment_ids": [-1]},
                    {"from_stop_index": 1, "to_stop_index": 2, "path_segment_ids": [-2]},
                    {"from_stop_index": 2, "to_stop_index": 3, "path_segment_ids": [-3]},
                    {"from_stop_index": 3, "to_stop_index": 0, "path_segment_ids": [-4]},
                ],
            },
            {
                "id": 1002, "line_id": 102, "stop_ids": [1, 2, 3, 4], "is_closed": True,
                "geometry_kind": "path_chain",
                "path_segment_ids": [-1, -2, -5, -6],
                "legs": [
                    {"from_stop_index": 0, "to_stop_index": 1, "path_segment_ids": [-1]},
                    {"from_stop_index": 1, "to_stop_index": 2, "path_segment_ids": [-2]},
                    {"from_stop_index": 2, "to_stop_index": 3, "path_segment_ids": [-5]},
                    {"from_stop_index": 3, "to_stop_index": 0, "path_segment_ids": [-6]},
                ],
            },
        ],
    })


def test_order_corridors_reduces_or_preserves_crossings():
    edges = [
        BusCorridor("A", "X", None, ((0.0, 0.0), (100.0, 0.0)), (1, 2)),
        BusCorridor("X", "B", None, ((100.0, 0.0), (200.0, 50.0)), (2, 1)),
        BusCorridor("X", "C", None, ((100.0, 0.0), (200.0, -50.0)), (1,)),
    ]
    joins = {"X": {(1, 0, 1), (2, 0, 1), (1, 0, 2)}}
    before, after = order_corridors(edges, joins)
    assert after[0] <= before[0]


def test_build_bus_corridors_merges_shared_corridor_and_preserves_asymmetric_detour():
    doc = _make_bus_document()
    cfg = load_metro_style(str(resource_dir("styles"))).data["transports"]
    model, _, _ = build_transit_context(DocumentSession(doc)._legacy_view(), cfg, ["Bus"], facilities=False)

    layout = build_bus_corridors(doc, model)
    assert layout.corridors
    assert len(layout.routes) == 2
    assert any(len(c.order) == 2 for c in layout.corridors)
    assert all(leg.path and not leg.reason for route in layout.routes for leg in route.legs)

    geometries = layout.line_geometries(gap=8.0)
    assert set(geometries) == {101, 102}
    assert all(g.kind == GeomKind.PATH_CHAIN and g.parts for g in geometries.values())


def test_build_bus_corridors_returns_empty_when_no_bus_enabled():
    model = SimpleNamespace(lines=[], stations=[])
    layout = build_bus_corridors(_make_bus_document(), model)
    assert layout.corridors == []
    assert layout.line_geometries() == {}


def test_preview_keeps_original_line_when_a_bus_leg_is_unresolved(modern_style, monkeypatch):
    session = DocumentSession(_make_bus_document())
    trace_of = bus_corridors.trace_of

    def trace_with_unresolved_leg(document, refs, kind):
        if refs == (-5,):
            raise bus_corridors.Unresolved("gap_in_source_trace")
        return trace_of(document, refs, kind)

    monkeypatch.setattr(bus_corridors, "trace_of", trace_with_unresolved_leg)

    def preview_lines(composite):
        modern_style.data["transports"]["transit_view"]["composite_corridors"] = composite
        bundle = PreviewSceneCompiler.compile_full(session, modern_style, 1)
        try:
            data = json.loads((bundle.root / "transit.geojson").read_text(encoding="utf-8"))
            return {feature["properties"]["lineId"]: feature["geometry"] for feature in data["features"]}
        finally:
            bundle.close()

    original = preview_lines(False)
    composite = preview_lines(True)
    assert composite[102] == original[102]
    assert composite[101] != original[101]
