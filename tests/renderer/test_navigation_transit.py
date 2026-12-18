from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from csmodernmap.cmm import MapDocument, RoadLevel
from csmodernmap.services.navigation import clip_navigation, compile_navigation
from test_navigation import document, node_router


@pytest.mark.parametrize("anchor", [None, 1])
@pytest.mark.parametrize("same_name", [False, True])
def test_cs2_navigation_uses_stop_identity_without_mutating_source(anchor, same_name):
    from cs2_native_transit_fixture import native_document

    source = native_document()
    for stop in source.stops:
        stop.network_node_id = anchor
        if same_name:
            stop.name = replace(stop.name, text="同名站")
    before = copy.deepcopy(source.to_dict())
    package = compile_navigation(source)
    transit = package["transit"]
    assert {key for key in transit["nodes"] if key.startswith("stop:")} == {
        "stop:101", "stop:102", "stop:103"}
    rides = [edge for edge in transit["edges"] if edge["mode"] == "RIDE"]
    assert [(edge["fromNode"], edge["toNode"]) for edge in rides] == [
        ("stop:101", "stop:102"), ("stop:102", "stop:103"),
        ("stop:103", "stop:102"), ("stop:102", "stop:101")]
    assert all(not edge["schematic"] for edge in rides)
    assert source.to_dict() == before
    assert all(stop._identity_space == "" for stop in source.stops)


def test_cs2_navigation_keeps_unresolved_native_stop_name_empty():
    from cs2_native_transit_fixture import native_document

    source = native_document()
    source.stops[0].network_node_id = None
    source.stops[0].name = replace(source.stops[0].name, source="game")
    source.stops[0].name_kind = "template"
    package = compile_navigation(source)
    ride = next(edge for edge in package["transit"]["edges"] if edge["mode"] == "RIDE")
    assert ride["fromStop"] == ""


def transit_document():
    source = document([(11, 1, 2, False), (12, 2, 3, False)],
                      {1: [0, 0, 0], 2: [3000, 0, 0], 3: [6000, 0, 0]}).to_dict()
    source["stops"] = [{"id": i, "network_node_id": i, "kind": "BUS",
                        "name": {"text": f"站{i}"}, "position": [x, 0, 10]}
                       for i, x in [(21, 100), (22, 3000), (23, 5900)]]
    source["transit_lines"] = [{"id": 1, "name": "一号线", "kind": "BUS"},
                               {"id": 2, "name": "二号线", "kind": "METRO"}]
    source["routes"] = [{"id": i, "line_id": i, "stop_ids": stops, "is_closed": False,
                         "direction": "outbound", "geometry_kind": "STOP_DIRECT"}
                        for i, stops in [(1, [21, 22]), (2, [22, 23])]]
    return MapDocument.from_dict(source)


def plan(node_router, package, start=(20, 0, 0), end=(5980, 0, 0), config=None):
    snaps = node_router(package, [{"snap": start, "profile": "transit"},
                                  {"snap": end, "profile": "transit"}])["results"]
    a, b = snaps[0][0], snaps[1][0]
    return node_router(package, [{"origin": a, "destination": b, "profile": "transit",
                                  **({'costConfigId': config} if config is not None else {})}])["results"][0]


def test_walk_only_skips_station_lookup(node_router, monkeypatch):
    source = transit_document()
    source.routes.clear()

    def unexpected(*args, **kwargs):
        pytest.fail("A walking-only network has no stops to resolve or project")

    monkeypatch.setattr("csmodernmap.services.navigation.transit.STRtree", unexpected)
    monkeypatch.setattr("csmodernmap.services.transit.name.resolve_stop_names", unexpected)
    package = compile_navigation(source)
    assert package["transit"]["stationObjects"] == {}
    assert {edge["mode"] for edge in package["transit"]["edges"]} == {"WALK"}
    result = plan(node_router, package)
    assert result["walkingDistanceM"] == pytest.approx(5960)
    assert result["roadNames"] == result["maneuvers"] == []


def test_transit_transfer(node_router):
    package = compile_navigation(transit_document())
    result = plan(node_router, package)
    assert result["status"] == "ok"
    assert result["boardings"] == 2
    assert [leg["name"] for leg in result["legs"] if leg["mode"] == "ride"] == ["一号线", "二号线"]
    assert result["walkingDistanceM"] == pytest.approx(180)
    assert result["durationSeconds"] == pytest.approx(result["cost"])
    assert result["costUnit"] == "seconds"
    assert "TRANSIT_SCHEMATIC" in result["warningCodes"]
    assert result["distanceM"] == pytest.approx(5980)


def test_transit_obeys_direction_but_walking_ignores_car_oneway(node_router):
    package = compile_navigation(transit_document())
    result = plan(node_router, package, (5980, 0, 0), (20, 0, 0))
    assert result["boardings"] == 0
    assert result["walkingDistanceM"] == pytest.approx(5960)
    assert result["distanceM"] == pytest.approx(5960)


def test_transit_walks_without_car_access_and_preserves_stop_order(node_router):
    source = transit_document()
    for road in source.networks:
        road.car_access = None
    source.routes[0].stop_ids = [21, 22, 23]
    source.routes = source.routes[:1]
    package = compile_navigation(source)
    result = plan(node_router, package)
    assert not package["edges"]
    assert result["boardings"] == 1
    assert [leg["stops"] for leg in result["legs"] if leg["mode"] == "ride"] == [2]


@pytest.mark.parametrize("has_street", [True, False])
def test_highway_is_driveable_but_excluded_from_walking_and_station_access(has_street):
    source = transit_document()
    overpass = document([(13, 4, 5, True)], {4: [0, 12, 10], 5: [6000, 12, 10]})
    overpass.networks[0].level = RoadLevel.HIGHWAY
    source.nodes.extend(overpass.nodes)
    source.networks = (source.networks if has_street else []) + overpass.networks

    package = compile_navigation(source)
    assert {edge["id"] for edge in package["edges"] if edge["sourceSegmentId"] == "13"} == {
        "road:13:f", "road:13:b"}
    geometries = package["transit"]["geometries"]
    assert not any(ref.startswith("walk:13:") for ref in geometries)
    if has_street:
        assert geometries["access:21"] == [[100, 0, 0], [100, 0, 10]]
    else:
        assert not any(ref.startswith("access:") for ref in geometries)


def test_clipped_transit_route_and_outside_network(node_router):
    package = compile_navigation(transit_document())
    route = plan(node_router, package)
    clipped = clip_navigation(package, [10, -20, 5990, 20])
    recalculated = plan(node_router, clipped)
    assert "RANGE_LIMITED" in recalculated["warningCodes"]
    assert set(recalculated["edgeIds"]) <= {edge["id"] for edge in clipped["transit"]["edges"]}
    assert recalculated["boardings"] == route["boardings"] == 2
    assert recalculated["distanceM"] == pytest.approx(route["distanceM"])
    small = clip_navigation(package, [0, -20, 2000, 20])
    assert not any(edge["mode"] == "RIDE" for edge in small["transit"]["edges"])
    assert all(0 <= p[0] <= 2000 for points in small["transit"]["geometries"].values() for p in points)


def test_same_road_multiple_stops_do_not_require_walk_detour(node_router):
    source = transit_document()
    package = compile_navigation(source)
    result = plan(node_router, package, (200, 0, 0), (400, 0, 0))
    assert result["distanceM"] == pytest.approx(200)


def test_walk_reuses_projection_and_preserves_coincident_platforms():
    source = transit_document()
    point = type(source.stops[0].position)
    # 两个站台投影到同一处，另一个恰好落在道路起点。
    for stop, x in zip(source.stops, (100, 100, 0)):
        stop.position = point(x, 0, 10)
    transit = compile_navigation(source)["transit"]
    paths = transit["geometries"]
    assert paths["access:21"][0] == paths["access:22"][0] == [100, 0, 0]
    assert paths["walk:11:1"] == [[0, 0, 0], [100, 0, 0]]
    link = next(e for e in transit["edges"] if e["id"] == "walk:11:2:f")
    assert (link["fromNode"], link["toNode"], link["lengthM"]) == ("access:21", "access:22", 0)
    assert paths["walk:11:3"] == [[100, 0, 0], [3000, 0, 0]]


def test_ride_trim_keeps_interior_points_and_caps_endpoint_search():
    from csmodernmap.services.navigation.transit import _trim_ride
    path = [[x, 0, 0] for x in (0, 100, 200, 250, 500, 750, 800, 900, 1000)]
    start, end = [300, 0, 10], [700, 0, 10]
    assert _trim_ride(path, start, end) == [start, *path[3:6], end]
    assert _trim_ride(path[:3], end, start) == [end, *path[:3], start]


def test_loop_wrap_keeps_one_boarding(node_router):
    source = transit_document()
    source.routes = source.routes[:1]
    source.routes[0].stop_ids = [21, 22, 23, 21]
    source.routes[0].is_closed = True
    package = compile_navigation(source)
    result = plan(node_router, package, (5980, 0, 0), (20, 0, 0))
    assert result["boardings"] == 1


@pytest.mark.parametrize("kind,stop_ids,return_name,can_return", [
    ("METRO", [21, 22, 23], "Workshop METRO Line Elevated", True),
    ("MONORAIL", [21, 22, 23], "Monorail Line", True),
    ("METRO", [21, 22], "Metro Line", True),
    ("METRO", [21, 22], None, False),
    ("METRO", [21, 22], "Train Line", False),
    ("BUS", [21, 22], "Trolleybus Line", False),
    ("METRO", [21, 22, 21], None, True),
])
def test_cs1_transit_uses_directed_return_segment(node_router, kind, stop_ids, return_name, can_return):
    data = transit_document().to_dict()
    for node_id, stop in enumerate(data["stops"], start=1):
        stop.update(network_node_id=node_id, kind=kind)
    data["transit_lines"] = [dict(data["transit_lines"][0], kind=kind)]
    data["routes"] = [dict(data["routes"][0], stop_ids=stop_ids)]
    node_for = {stop["id"]: stop["network_node_id"] for stop in data["stops"]}
    pairs = list(zip(stop_ids, stop_ids[1:]))
    segments = [(a, b, kind.title() + " Line") for a, b in pairs]
    if return_name:
        segments.append((stop_ids[-1], stop_ids[0], return_name))
    for ident, (a, b, name) in enumerate(segments, start=31):
        data["networks"].append(dict(id=ident, name=name, kind="STOP_LINE", mode="GROUND",
                                     start_id=node_for[a], end_id=node_for[b], width=0,
                                     geometry={"points": []}))

    package = compile_navigation(MapDocument.from_dict(data))
    rides = [edge for edge in package["transit"]["edges"] if edge["mode"] == "RIDE"]
    if can_return and stop_ids[0] != stop_ids[-1]:
        pairs.append((stop_ids[-1], stop_ids[0]))
    assert [(edge["fromNode"], edge["toNode"]) for edge in rides] == [
        (f"stop:{a}", f"stop:{b}") for a, b in pairs]
    last_x = 5980 if 23 in stop_ids else 2980
    result = plan(node_router, package, (last_x, 0, 0), (20, 0, 0))
    assert result["boardings"] == int(can_return)


def test_unconnected_road_crossing_is_not_a_transfer(node_router):
    source = document([(11, 1, 2, True), (12, 3, 4, True)],
                      {1: [-1000, 0, 0], 2: [1000, 0, 0], 3: [0, 0, -1000], 4: [0, 0, 1000]})
    package = compile_navigation(source)
    result = plan(node_router, package, (-800, 0, 0), (0, 0, 800))
    assert result['code'] == 'NO_PATH'


def test_crop_endpoint_at_stop_retains_road_snap(node_router):
    package = compile_navigation(transit_document())
    clipped = clip_navigation(package, [50, -20, 5950, 20])
    ref = node_router(clipped, [{"snap": [100, 0, 10], "profile": "transit"}])["results"][0][0]["geometryRef"]
    assert ref.startswith('walk:') and ref in clipped['transit']['geometries']


def test_crop_missing_station_center_keeps_other_navigation(node_router):
    package = compile_navigation(transit_document())
    transit = package["transit"]
    owner = next(iter(transit["stationObjects"]))
    del transit["nodes"]["facility:" + owner]

    clipped = clip_navigation(package, [10, -20, 5990, 20])
    remaining = clipped["transit"]
    assert clipped["diagnostics"]["missingClipEdges"] > 0
    assert clipped["edges"]
    assert owner not in remaining["stationObjects"]
    assert not any(edge.get("stationObject") == owner for edge in remaining["edges"])
    assert {edge["id"] for edge in remaining["edges"] if edge["mode"] == "RIDE"} == {
        edge["id"] for edge in transit["edges"] if edge["mode"] == "RIDE"}
    assert plan(node_router, clipped)["boardings"] == 2


@pytest.mark.parametrize("game", ["cs1", "cs2"])
def test_directed_leg_geometry_is_used(node_router, game):
    source = transit_document().to_dict()
    source['metadata']['origin']['game'] = game
    source['networks'].append({'id': 51, 'kind': 'TRANSIT', 'start_id': 21, 'end_id': 22,
                               'geometry': {'points': [[100, 0, 10], [1500, 0, 200], [3000, 0, 10]]}})
    source['routes'][0]['legs'] = [{'from_stop_index': 0, 'to_stop_index': 1, 'path_segment_ids': [51]}]
    package = compile_navigation(MapDocument.from_dict(source))
    ride = next(e for e in package['transit']['edges'] if e['mode'] == 'RIDE')
    assert ride['schematic'] is False
    assert [1500, 0, 200] in package['transit']['geometries'][ride['geometryRef']]
    assert [1500, 0, 200] in plan(node_router, package)['geometry']


def test_itinerary_ranges_stop_occurrences_and_walk_roles(node_router):
    package = compile_navigation(transit_document())
    result = plan(node_router, package)
    assert result['itineraryVersion'] == 1
    assert [(leg['traversalStart'], leg['traversalEnd']) for leg in result['legs']] == [
        (0, 2), (2, 3), (3, 4), (4, 6)]
    rides = [leg for leg in result['legs'] if leg['mode'] == 'ride']
    assert [[stop['stopId'] for stop in leg['stopSequence']] for leg in rides] == [['21', '22'], ['22', '23']]
    assert rides[0]['lineId'] == '1' and rides[1]['routeId'] == '2'
    assert result['legs'][0]['walkKind'] == 'access'
    assert result['legs'][-1]['walkKind'] == 'egress'
    assert result['legs'][0]['toStopRef'] == rides[0]['stopSequence'][0]


@pytest.mark.parametrize("version", [1, 2])
def test_rejects_retired_transit_cost_models(node_router, version):
    package = compile_navigation(transit_document())
    transit = package["transit"]
    model = transit["costModel"]
    del model["timeModel"]
    model["id"] = f"transit-roads-v{version}"
    if version == 1:
        model.update(model.pop("preferences")["balanced"])
    result = node_router(package, [{"snap": [20, 0, 7], "profile": "transit"}])["results"][0]
    assert result["status"] == "error" and result["code"] == "DATA_INCOMPLETE"


@pytest.mark.parametrize("timed", [True, False])
def test_transit_candidates_handle_unsupported_timing(node_router, timed):
    package = compile_navigation(transit_document())
    assert package["transit"]["costModel"]["id"] == "transit-roads-v3"
    if not timed:
        for edge in package["transit"]["edges"]:
            if edge["mode"] == "RIDE":
                edge["transitKind"] = "FERRY"
    start, end = [20, 0, 7], [5980, 0, 13]
    a, b = [snaps[0] for snaps in node_router(package, [
        {"snap": point, "profile": "transit"} for point in (start, end)])['results']]
    candidates = node_router(package, [{"origin": a, "destination": b, "candidates": True}])["results"][0]
    route = next(candidate for candidate in candidates if candidate["boardings"])
    assert route["durationModel"] == ("cs1-transit-time-v1" if timed else None)
    assert route["costUnit"] == ("seconds" if timed else "preference-meter")
    if timed:
        assert route["durationSeconds"] > 0
        assert route["walkingDistanceM"] == pytest.approx(200)
    else:
        assert route["durationSeconds"] is None


@pytest.mark.parametrize("evidence", ["name", "facility", "track"])
def test_line_directions_require_identity_or_reversed_track(node_router, evidence):
    source = transit_document()
    source.routes[0].stop_ids = [21, 22, 23]
    source.stops[2].position = replace(source.stops[0].position, x=180)
    source.stops[2].name = source.stops[0].name
    if evidence == "facility":
        for index in (0, 2):
            source.stops[index].station_group = {"entity_id": 400, "source": "Owner"}
    package = compile_navigation(source)
    if evidence == "track":
        for edge in package["transit"]["edges"]:
            if edge.get("lineId") == "1":
                edge["schematic"] = False
    directions = node_router(package, [{"inspectLine": "1"}])["results"][0]
    assert directions == ([[0, 1]] if evidence == "name" else [[0], [1]])


def test_line_timing_compatibility_is_limited_to_old_snapshots(node_router):
    package = compile_navigation(transit_document())
    transit = package["transit"]

    def inspect():
        return node_router(package, [{"inspectTime": "1"}])["results"][0]

    original = inspect()
    assert original[0][-1] > 0
    timing = transit["costModel"]["timeModel"]
    timing["walkSecondsPerMeter"] = 0
    assert inspect()["code"] == "DATA_INCOMPLETE"
    del transit["costModel"]["timeModel"]
    assert inspect()["code"] == "DATA_INCOMPLETE"
    del transit["costModel"]
    assert inspect() == original


def test_visual_station_members_use_nearest_facility_and_exact_platform(node_router):
    package = compile_navigation(transit_document())
    start, end = [2990, 0, 10], [5900, 0, 10]
    a, b, exact = [snaps[0] for snaps in node_router(package, [
        {"snap": point, "profile": "transit", "target": {"stopIds": ids}}
        for point, ids in [(start, ["21", "22"]), (end, ["23"]), (start, ["21"])]
    ])['results']]
    assert (a["platformId"], a["fraction"], a["mode"]) == ("22", 0, "ACCESS")
    assert (exact["platformId"], exact["fraction"]) == ("21", 1)
    route = node_router(package, [{"origin": a, "destination": b, "profile": "transit"}])["results"][0]
    assert route["legs"][0]["lineId"] == "2"


def test_ride_only_filters_station_icons_and_names_together(node_router):
    package = compile_navigation(transit_document())
    stop = {"sourceKind": "stop", "servingLineIds": [1], "lineRelated": True}
    merged = {**stop, "sourceId": 23, "memberStopIds": ["22", "23"]}
    icons = [{**stop, "sourceId": 21}, {**stop, "sourceId": 24}, merged,
             {"sourceKind": "building", "lineRelated": True, "servingLineIds": [2]},
             {"sourceKind": "building", "lineRelated": False},
             {"sourceKind": "building", "sourceId": 90, "stationBuilding": True},
             {"sourceKind": "building", "sourceId": 91, "stationBuilding": True}]
    result = node_router(package, [{"ridePois": icons, "rideStopIds": ["21", "22"], "rideLineIds": [1],
                                    "rideBuildingIds": ["90"]}])["results"][0]
    assert result == [[True, True, ["21"]], [False, False, ["24"]], [True, True, ["22", "23"]],
                      [False, False, []], [True, True, []], [True, True, []], [False, False, []]]


def test_zero_length_access_retains_traversal_and_boarding(node_router):
    source = transit_document()
    for stop in source.stops:
        stop.position = type(stop.position)(stop.position.x, 0, 0)
    package = compile_navigation(source)
    result = plan(node_router, package)
    assert result['boardings'] == 2
    access_ids = {edge['id'] for edge in package['transit']['edges'] if edge['mode'] == 'ACCESS'}
    assert any(part['edgeId'] in access_ids for part in result['traversals'])


def test_current_transit_requires_positive_boarding_cost(node_router):
    package = compile_navigation(transit_document())
    package['transit']['costModel']['preferences']['balanced']['boardingCost'] = 0
    result = node_router(package, [{"snap": [20, 0, 7], "profile": "transit"}])["results"][0]
    assert result["code"] == "DATA_INCOMPLETE"


@pytest.mark.parametrize('cost', [0.01, 1000])
def test_boarding_event_does_not_depend_on_price(node_router, cost):
    package = compile_navigation(transit_document())
    package['transit']['costModel']['preferences']['balanced']['boardingCost'] = cost
    route = plan(node_router, package)
    assert route['boardings'] == 2
    assert len([leg for leg in route['legs'] if leg['mode'] == 'ride']) == 2


def test_empty_transit_itinerary_and_pure_walk(node_router):
    package = compile_navigation(transit_document())
    empty = plan(node_router, package, (20, 0, 0), (20, 0, 0))
    assert empty['legs'] == [] and empty['boardings'] == 0
    walk = plan(node_router, package, (200, 0, 0), (400, 0, 0))
    assert len(walk['legs']) == 1 and walk['legs'][0]['walkKind'] == 'walking-only'


def test_walk_transfer_has_distinct_stop_identity_and_distance(node_router):
    source = transit_document().to_dict()
    source['stops'][1]['position'] = [2500, 0, 10]
    source['stops'][2]['position'] = [3500, 0, 10]
    source['stops'].append({**source['stops'][2], 'id': 24, 'position': [5900, 0, 10]})
    source['routes'][1]['stop_ids'] = [23, 24]
    for stop in source['stops']:
        stop['name'] = {'text': '同名站'}
    package = compile_navigation(MapDocument.from_dict(source))
    route = plan(node_router, package)
    transfer = next(leg for leg in route['legs'] if leg.get('walkKind') == 'transfer')
    assert transfer['distanceM'] == pytest.approx(1020)
    assert transfer['fromStopRef']['stopId'] == '22' and transfer['toStopRef']['stopId'] == '23'
