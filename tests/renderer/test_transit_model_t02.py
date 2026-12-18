"""T02 coverage for the transit/station side-channel model."""
from __future__ import annotations

import copy
import json

from csmodernmap.cmm import (
    DisplayName,
    JobParams,
    StationMergeParams,
    Stop,
    StopKind,
    TransitKind,
    TransitLine,
    Vec3,
)
from csmodernmap.cmm import MapDocument
from csmodernmap.services.station import group_stations, validate_station_invariants
from csmodernmap.services.transit import (
    build_transit_model,
    effective_sequence,
    resolve_route_geometry,
)


def _fixture() -> MapDocument:
    points = [(0, 0), (100, 0), (100, 100), (0, 100), (0, 0), (100, 0),
              (300, 0), (400, 0), (500, 0)]
    nodes = [dict(id=i, pos=[x, 0, z]) for i, (x, z) in enumerate(points, 1)]
    networks = []
    for index, (a, b) in enumerate(((1, 2), (2, 3), (3, 4), (4, 1)), 101):
        segment = dict(start_id=a, end_id=b, geometry=[nodes[a-1]["pos"], nodes[b-1]["pos"]])
        networks.extend([
            dict(segment, id=index, kind="STOP_LINE", name="Metro Line", path_segment_ids=[index + 100]),
            dict(segment, id=index + 100, kind="METRO", name="Metro Track"),
        ])
    sequences = [(1, 2, 3, 4, 1), (1, 4, 3, 2, 1), (5, 6), (7, 8, 9), (7, 8, 7)]
    names = ["Circle", "Circle", "Bus loop", "Branch", "Return"]
    return MapDocument.from_dict(dict(
        metadata={"origin": {"game": "cs1"}}, nodes=nodes, networks=networks,
        buildings=[dict(id=50, display_name=dict(text="Central Station", source="custom"),
                        icls="Train Station", footprint=[[-5, -5], [5, -5], [5, 5]])],
        stops=[dict(id=i, network_node_id=i, kind="BUS" if i in (5, 6) else "METRO", position=n["pos"])
               for i, n in enumerate(nodes, 1)],
        transit_lines=[dict(id=i, name=name, kind="BUS" if i == 3 else "METRO",
                            user_color=[20, 30, 40, 255] if i == 4 else None)
                       for i, name in enumerate(names, 1)],
        routes=[dict(id=i*2+1, line_id=i, stop_ids=seq) for i, seq in enumerate(sequences, 1)]))


def _projection(model):
    return {
        "lines": [(item.id, item.name, item.kind.value, item.user_color) for item in model.lines],
        "groups": [(item.id, item.member_line_ids, tuple(sorted(item.overlay_ids))) for item in model.groups],
        "routes": [(item.id, item.line_id, item.direction.value, tuple(item.stop_ids),
                    item.is_closed, item.geometry_kind.value, tuple(item.path_segment_ids), item.group_id)
                   for item in model.routes],
        "stops": [(item.stop_key, tuple(item.serving_line_ids), item.name.text) for item in model.stops],
        "stations": [(str(item.id), tuple(item.member_stop_keys), tuple(item.serving_group_ids), item.name.text)
                     for item in model.stations],
        "colors": sorted(model.auto_colors.items()),
    }


def test_loop_round_trip_grouping_and_deterministic_model():
    data = _fixture()
    params = JobParams(enabled_types=(TransitKind.METRO, TransitKind.BUS), view_all=False)
    first = build_transit_model(data, params)
    second = build_transit_model(data, params)

    assert _projection(first) == _projection(second)
    assert not validate_station_invariants(first.stations, first.job_params.station_merge)
    circle_group = next(group for group in first.groups if group.member_line_ids == (1, 2))
    circle_route = next(route for route in first.routes if route.group_id == circle_group.id)
    assert len([route for route in first.routes if route.group_id == circle_group.id]) == 1
    assert circle_route.direction.value == "loop"
    assert circle_route.is_closed
    assert circle_route.geometry_kind.value == "path_chain"
    assert effective_sequence(next(route for route in first.routes if route.line_id == 4)) == (7, 8, 9)
    assert data.transit_lines[0].user_color is None


def test_line_allow_list_filters_lines_routes_and_stations_together():
    model = build_transit_model(
        _fixture(),
        JobParams(enabled_types=(TransitKind.METRO, TransitKind.BUS),
                  enabled_line_ids=(3, 4), view_all=False),
    )

    assert [line.id for line in model.lines] == [3, 4]
    assert {route.line_id for route in model.routes} == {3, 4}
    assert {line_id for stop in model.stops for line_id in stop.serving_line_ids} == {3, 4}
    assert model.job_params.enabled_line_ids == (3, 4)


def test_stop_key_keeps_same_node_different_modes_apart_and_transfer_is_group_based():
    data = _fixture()
    model = build_transit_model(data, JobParams(view_all=True))
    keys = {item.stop_key for item in model.stops}
    assert "1:Metro" in keys and "5:Bus" in keys
    # Node 1 and node 5 are colocated, but their kinds must not merge.
    assert len([station for station in model.stations if "1:Metro" in station.member_stop_keys]) == 1
    assert len([station for station in model.stations if "5:Bus" in station.member_stop_keys]) == 1
    circle = next(station for station in model.stations if "1:Metro" in station.member_stop_keys)
    assert len(circle.serving_group_ids) == 1
    assert not model.is_transfer(circle)

    metro_a = Stop(1, 1, StopKind.METRO, DisplayName(), Vec3(0, 0, 0), serving_line_ids=[11])
    metro_b = Stop(2, 2, StopKind.METRO, DisplayName(), Vec3(1, 0, 0), serving_line_ids=[12])
    line_a = TransitLine(11, "A", TransitKind.METRO)
    line_b = TransitLine(12, "B", TransitKind.METRO)
    from csmodernmap.cmm import LineGroup
    groups = {11: LineGroup(101, line_a), 12: LineGroup(102, line_b)}
    station = group_stations((metro_a, metro_b), groups, StationMergeParams(merge_range=48))
    assert len(station) == 1
    assert station[0].serving_group_ids == [101, 102]


def test_names_facilities_and_geometry_are_equivalent_without_side_effects():
    data = _fixture()
    before = copy.deepcopy(data)
    model = build_transit_model(data, JobParams(enabled_types=(TransitKind.METRO,), view_all=False))
    central = next(station for station in model.stations if "1:Metro" in station.member_stop_keys)
    assert central.name.text == "Central Station"
    assert central.facilities
    assert central.facilities[0].kind.value == "OTHER" or central.facilities[0].kind.value == "RAIL"
    assert data.to_dict() == before.to_dict()
    assert not hasattr(data, "_transit_line_index_cache")

    geometry = resolve_route_geometry(data, data.transit_lines[0], TransitKind.METRO)
    assert geometry.path_segment_ids == (201, 202, 203, 204)
    assert geometry.kind.value == "path_chain"


def test_json_projection_and_effective_color_are_stable():
    data = _fixture()
    model = build_transit_model(data, JobParams(view_all=True))
    encoded = json.dumps(_projection(model), sort_keys=True, default=str)
    assert json.loads(encoded) == json.loads(json.dumps(_projection(model), sort_keys=True, default=str))
    assert model.effective_color(1) == model.auto_colors[1]
    assert model.effective_color(4) == (20, 30, 40)


def test_native_grouping_and_constraints_are_shared(monkeypatch):
    from cs2_native_transit_fixture import native_document
    from csmodernmap.cmm import DocumentSession
    from csmodernmap.services.transit import model, native
    from unittest.mock import Mock

    document = native_document()
    for stop in document.stops:
        stop.station_group = {"source": "Owner", "entity_id": stop.id}
    session = DocumentSession(document)
    normalize = Mock(wraps=model.normalize_transit)
    constraints = Mock(wraps=native.station_constraints)
    monkeypatch.setattr(model, "normalize_transit", normalize)
    monkeypatch.setattr(native, "station_constraints", constraints)
    forbidden = Mock(side_effect=AssertionError("unused derivation"))
    monkeypatch.setattr(model, "match_facilities", forbidden)
    monkeypatch.setattr(session, "station_name_index", forbidden)
    result = session.transit_model()
    assert session.transit_model() is result
    assert normalize.call_count == constraints.call_count == 1
    assert not validate_station_invariants(result.stations, result.job_params.station_merge)
    assert len(result.stations) == 3
    assert len({id(station.merge_params["blocked_pairs"]) for station in result.stations}) == 1
    assert len({id(station.merge_params) for station in result.stations}) == 3
    assert all(station.serving_group_ids == [result.groups[0].id] for station in result.stations)


def test_transit_pois_skip_building_identity_and_geometry(monkeypatch):
    from cs2_native_transit_fixture import native_document
    from csmodernmap.cmm import DocumentSession
    from csmodernmap.services.poi import POIJobParams, service

    def unexpected(*args):
        raise AssertionError("No building POIs in transit view")

    monkeypatch.setattr(service, "resolve_identities", unexpected)
    monkeypatch.setattr(service, "BlockGeometry", unexpected)
    session = DocumentSession(native_document())
    assert len(session.poi_catalog(POIJobParams(scope="transit")).pois) == 3


def test_line_stop_and_network_share_input_aliases_and_preserve_unknown_names():
    from csmodernmap.transit import normalize_type

    doc = MapDocument.from_dict(dict(
        transit_lines=[dict(id=1, kind='Blimp'), dict(id=2, kind='future-service')],
        stops=[dict(id=3, kind='Plane', position=[0, 0, 0])],
        nodes=[dict(id=4, pos=[0, 0, 0], station_service=' cable car ')],
        networks=[dict(id=5, transit_for='Blimp', start_id=4, end_id=4)]))
    assert doc.transit_lines[0].kind is doc.stops[0].kind is doc.networks[0].transit_for is TransitKind.AIRPLANE
    assert doc.nodes[0].station_service is TransitKind.CABLECAR
    assert normalize_type(doc.stops[0].kind) == 'Airplane'
    assert doc.transit_lines[1].kind is TransitKind.OTHER
    assert doc.transit_lines[1].source_raw == 'future-service'
    assert StopKind is TransitKind


def test_visible_facility_override_scans_source_once_and_keeps_default(monkeypatch):
    from unittest.mock import Mock
    from csmodernmap.services.transit import facility
    from csmodernmap.transit_context import build_transit_view

    document = _fixture()
    classify = Mock(wraps=facility._facility_kind)
    monkeypatch.setattr(facility, "_facility_kind", classify)
    # The visible pass has a very small radius. The full network match must survive.
    config = {"station": {"facilities": {"distances": {"rail": 0.1}}}}
    model = build_transit_view(document, config, ["Metro"], facilities=True)
    assert classify.call_count == len(document.buildings)
    central = next(station for station in model.stations if "1:Metro" in station.member_stop_keys)
    assert central.facilities[0].building_ids == [50]
    assert central.facilities[0].distance > .1


def test_line_selection_for_both_games():
    from cs2_native_transit_fixture import native_document

    for source, ident in ((_fixture(), 1), (native_document(), 10)):
        for params, expected in [
            (JobParams(enabled_types=()), set()),
            (JobParams(view_all=False), set()),
            (JobParams(enabled_line_ids=()), set()),
            (JobParams(enabled_types=('Bus',), enabled_line_ids=(ident,)), set()),
            (JobParams(enabled_types=('Metro',), enabled_line_ids=(ident,)), {ident}),
        ]:
            assert params.selected_line_ids(source.transit_lines) == expected
            model = build_transit_model(source, params)
            assert {line.id for line in model.lines} == expected
            assert {route.line_id for route in model.routes} == expected
