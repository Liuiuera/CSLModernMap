from __future__ import annotations

import copy
import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from csmodernmap.cmm import DocumentSession, MapDocument, RoadLevel
from csmodernmap.services.navigation import clip_navigation, compile_navigation

ROOT = Path(__file__).resolve().parents[2]
VIEWER = ROOT / "dev/CSLModernMapRenderer/viewer"


def document(roads, nodes=None):
    nodes = nodes or {1: [0, 0, 0], 2: [100, 0, 0], 3: [100, 0, 100], 4: [0, 0, 100]}
    return MapDocument.from_dict({
        "schema_version": "cmm-v1", "metadata": {"origin": {"game": "cs1", "source_name": "routing"}},
        "nodes": [{"id": key, "pos": value} for key, value in nodes.items()],
        "networks": [{"id": road[0], "kind": "ROAD", "start_id": road[1], "end_id": road[2],
            "mode": "GROUND", "width": 12, "level": "BRANCH",
            "geometry": {"points": road[4] if len(road) > 4 else [nodes[road[1]], nodes[road[2]]]},
            "car_access": {"forward": "allowed", "backward": "allowed" if road[3] else "forbidden",
                           "source": "fixture-native-lanes"}} for road in roads]})


@pytest.fixture(scope="module")
def node_router(tmp_path_factory):
    if not shutil.which("node") or not (VIEWER / "node_modules/typescript").exists():
        pytest.skip("Viewer Node dependencies are required")
    target = tmp_path_factory.mktemp("navigation-node")
    setup = r"""
const fs = require('node:fs'), path = require('node:path'), {pathToFileURL} = require('node:url');
const viewer = process.argv[1], output = process.argv[2];
const ts = require(path.join(viewer, 'node_modules/typescript'));
const modules = {'@noble/hashes/sha2': '@noble/hashes/esm/sha2.js', 'polygon-clipping': 'polygon-clipping/dist/polygon-clipping.cjs.js', 'ngraph.graph': 'ngraph.graph/index.js', 'ngraph.path': 'ngraph.path/dist/ngraph.path.es.js', 'flatbush': 'flatbush/index.js', 'flatqueue': 'flatqueue/index.js'};
for (const name of ['types', 'geometry', 'itinerary', 'candidates', 'line-timing', 'journey-timing', 'time-planner',
    'router', 'worker', 'line-inspection', 'turn-arrows', 'route-geometry', 'route-stroke', '../traffic-paint']) {
  const source = fs.readFileSync(path.join(viewer, 'src/routing', name+'.ts'), 'utf8');
  let code = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022}}).outputText;
  code = code.replace(/from ['"]\.\/([\w-]+)['"]/g, "from './$1.mjs'");
  for (const [key, value] of Object.entries(modules)) code = code.replaceAll("'"+key+"'", JSON.stringify(pathToFileURL(path.join(viewer, 'node_modules', value)).href));
  code = code.replace("'../traffic-paint'", "'./traffic-paint.mjs'");
  fs.writeFileSync(path.join(output, path.basename(name)+'.mjs'), code);
}
const poiAnchors = fs.readFileSync(path.join(viewer, 'src/poi-anchors.ts'), 'utf8');
fs.writeFileSync(path.join(output, 'poi-anchors.mjs'), ts.transpileModule(poiAnchors,
  {compilerOptions: {module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022}}).outputText);
"""
    subprocess.run(["node", "-e", setup, str(VIEWER), str(target)], check=True, capture_output=True, text=True)
    driver = target / "query.mjs"
    driver.write_text("""
import fs from 'node:fs';
import {pathToFileURL} from 'node:url';
import path from 'node:path';
import {Router} from './router.mjs';
import {transitCandidates} from './candidates.mjs';
import {inspectLineDirections} from './line-inspection.mjs';
import {ridePoiFilter, ridePoiVisible, stationStopIds} from './poi-anchors.mjs';
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
let router, handleWorkerMessage, workerReply;
const results = [];
for (const query of input.queries) {
  results.push(await (async () => {
  try {
    if (query.combine) return await transitCandidates(query.combine, input.package.graphRevision,
      new Map(input.package.transit.edges.map(edge=>[edge.id,edge])), input.package.transit.costModel.preferences.balanced);
    if (query.inspectTime) return inspectLineDirections(input.package.transit, query.inspectTime)
      .map(direction => direction.elapsedSeconds);
    if (query.inspectLine) return inspectLineDirections(input.package.transit, query.inspectLine)
      .map(direction => direction.edges.map(edge => edge.fromStopIndex));
    if (query.ridePois) {
      const styleSpec = path.join(process.argv[2], 'node_modules/@maplibre/maplibre-gl-style-spec/dist/index.mjs');
      const {featureFilter} = await import(pathToFileURL(styleSpec).href);
      const stops = new Set(query.rideStopIds), lines = new Set(query.rideLineIds);
      const buildings = new Set(query.rideBuildingIds);
      const {filter} = featureFilter(ridePoiFilter(stops, lines, buildings), 'layers[0].filter');
      return query.ridePois.map(properties => [filter({zoom: 14}, {type: 1, properties}),
        ridePoiVisible(properties, stops, lines, buildings), stationStopIds(properties)]);
    }
    const snap = value => Array.isArray(value) ? {geometryRef: String(value[0]), fraction: value[1], distanceM: 0} : value;
    if (query.worker) {
      if (!handleWorkerMessage) {
        globalThis.self = {addEventListener: (_type, handler) => { handleWorkerMessage = handler; },
          postMessage: message => { workerReply = message; }};
        await import('./worker.mjs');
      }
      const {snapshotId, graphRevision, costRevision} = input.package;
      const identity = {snapshotId, graphRevision, costRevision, documentEpoch: 1};
      await handleWorkerMessage({data: {...identity, type: 'routingInit', requestId: 1, data: input.package}});
      if (workerReply.status !== 'ok') return workerReply;
      await handleWorkerMessage({data: {...identity, type: 'drivingCandidatesQuery', requestId: 2,
        origin: snap(query.origin), destination: snap(query.destination), ...query.preferences}});
      if (query.prepare && workerReply.status === 'ok') {
        const paints = new Map(input.package.edges.map(edge => [edge.id, {properties: {physicalWidth: 12}, width: 6}]));
        await handleWorkerMessage({data: {...identity, type: 'prepareDrivingRoutes', requestId: 3,
          candidates: workerReply.result, paints}});
      }
      return workerReply;
    }
    router ??= new Router(input.package);
    const {preferences} = query;
    if (query.snap) return router.snap(query.snap, query.profile, query.target, preferences);
    if (query.drivingCandidates) return router.drivingCandidates(snap(query.origin), snap(query.destination), preferences);
    if (query.candidates) return await router.candidates(snap(query.origin), snap(query.destination));
    return router.route(snap(query.origin), snap(query.destination), query.knownRulesOnly, query.profile,
      query.costConfigId, undefined, undefined, false, preferences);
  } catch(error) { return {status: 'error', code: error.code, detail: error.message}; }
  })());
}
process.stdout.write(JSON.stringify({results, nodes: router?.graph.getNodesCount(), links: router?.graph.getLinksCount()}));
""", encoding="utf-8")
    def run(package, queries):
        result = subprocess.run(["node", str(driver), str(VIEWER)], input=json.dumps({"package": package, "queries": queries}),
                                text=True, encoding="utf-8", capture_output=True, check=True, timeout=15)
        return json.loads(result.stdout)
    return run


def query(origin, destination):
    return {"origin": origin, "destination": destination}


def test_access_roundtrip_and_old_map_has_no_invented_access():
    source = document([(11, 1, 2, True)])
    assert MapDocument.from_dict(source.to_dict()).networks[0].car_access == source.networks[0].car_access
    source.networks[0].car_access = None
    package = compile_navigation(source)
    assert package["edges"] == []
    assert package["diagnostics"]["excluded"] == {"car_access_unknown": 1}
    assert package["capabilities"]["carAccess"] == "missing"


def test_graph_revision_ignores_road_name_and_theme_cache():
    source = document([(11, 1, 2, True)])
    first = compile_navigation(source)
    source.networks[0].display_name = "人民路"
    second = compile_navigation(source)
    assert first["graphRevision"] == second["graphRevision"]
    assert first["snapshotId"] != second["snapshotId"]
    session = DocumentSession(source)
    assert session.navigation() is session.navigation()


def test_same_segment_partial_and_reverse(node_router):
    package = compile_navigation(document([(11, 1, 2, True)]))
    results = node_router(package, [query([11, .2], [11, .8]), query([11, .8], [11, .2]), query([11, .5], [11, .5])])
    assert [r["distanceM"] for r in results["results"]] == pytest.approx([60, 60, 0])
    assert results["results"][0]["edgeIds"] == ["road:11:f"]
    assert results["results"][1]["edgeIds"] == ["road:11:b"]
    assert results["nodes"] == 2
    assert results["links"] == 0


def test_highway_avoidance_accepts_clicked_road_chain_member(node_router):
    source = document([(11, 1, 2, True), (12, 2, 3, True), (13, 3, 4, True)],
                      {1: [0, 0, 0], 2: [800, 0, 0], 3: [1600, 0, 0], 4: [2400, 0, 0]})
    source.networks[2].level = RoadLevel.HIGHWAY
    package = compile_navigation(source)
    start, end, highway = [1400, 0, 0], [1500, 0, 0], [1600, 0, 0]
    chain = {"roadIds": ["11", "12"]}
    preferences = {"avoidHighways": True}
    a, b, blocked, invalid = node_router(package, [
        {"snap": start, "target": chain, "preferences": preferences},
        {"snap": end, "target": chain, "preferences": preferences},
        {"snap": highway, "target": {"roadId": "13"}, "preferences": preferences},
        {"snap": start, "preferences": True},
    ])["results"]
    assert a[0]["geometryRef"] == b[0]["geometryRef"] == "12"
    assert blocked["code"] == "EXCLUDED_ROAD_ENDPOINT"
    assert invalid["code"] == "INVALID_QUERY"
    result = node_router(package, [{**query(a[0], b[0]), "preferences": preferences}])["results"][0]
    assert result["distanceM"] == pytest.approx(100)


def test_oneway_detour_and_disconnected_crossing(node_router):
    package = compile_navigation(document([(11, 1, 2, False), (12, 2, 3, False), (13, 3, 4, False), (14, 4, 1, False)]))
    result = node_router(package, [query([11, .8], [11, .2])])["results"][0]
    assert result["distanceM"] == pytest.approx(340)
    assert result["edgeIds"] == ["road:11:f", "road:12:f", "road:13:f", "road:14:f", "road:11:f"]
    package = compile_navigation(document([(11, 1, 3, True), (12, 2, 4, True)]))
    assert node_router(package, [query([11, .2], [12, .8])])["results"][0]["code"] == "NO_PATH"


def test_parallel_edge_identity_and_curve_length(node_router):
    source = document([(11, 1, 2, False), (12, 1, 2, False, [[0, 0, 0], [50, 0, 50], [100, 0, 0]]),
                       (13, 4, 1, False), (14, 2, 3, False)])
    package = compile_navigation(source)
    result = node_router(package, [query([13, .5], [14, .5]), query([12, .25], [12, .75])])["results"]
    assert result[0]["edgeIds"] == ["road:13:f", "road:11:f", "road:14:f"]
    assert result[0]["distanceM"] == pytest.approx(200)
    assert result[1]["distanceM"] == pytest.approx(math.sqrt(5000))


def test_exact_junction_and_snap_candidates(node_router):
    source = document([(11, 1, 2, True), (12, 2, 3, False)])
    package = compile_navigation(source)
    results = node_router(package, [query([11, 1], [12, 0]), query([11, 1], [12, .5]), {"snap": [50, 0, 2]},
                                   {**query([11, .2], [12, .8]), "knownRulesOnly": True}, query([12, 0], [11, 1])])["results"]
    assert results[0]["distanceM"] == 0
    assert results[0]["geometry"] == [[100, 0, 0], [100, 0, 0]]
    assert results[1]["distanceM"] == pytest.approx(50)
    assert results[2][0]["fraction"] == pytest.approx(.5)
    assert results[2][0]["distanceM"] == pytest.approx(2)
    assert results[3]["code"] == "RULE_COVERAGE_INCOMPLETE"
    assert results[4]["distanceM"] == 0


def test_clipping_preserves_height_and_boundary_identity(node_router):
    source = document([(11, 1, 2, True)], {1: [0, 0, 0], 2: [100, 100, 0]})
    package = clip_navigation(compile_navigation(source), [20, -20, 80, 20])
    points = next(iter(package["geometries"].values()))
    assert points == [[20, 20, 0], [80, 80, 0]]
    assert len(package["nodes"]) == 2
    assert all(key.startswith("boundary:") for key in package["nodes"])
    ref = package["edges"][0]["geometryRef"]
    result = node_router(package, [query([ref, .2], [ref, .8])])["results"][0]
    assert result["distanceM"] == pytest.approx(math.sqrt(60**2*2)*.6)
    assert "RANGE_LIMITED" in result["warningCodes"]


def test_invalid_optional_access_is_reported_without_breaking_the_map():
    source = document([(11, 1, 2, True)])
    source.networks[0].car_access["forward"] = []
    assert compile_navigation(source)["diagnostics"]["excluded"] == {"invalid_car_access": 1}


def test_oneway_loop_uses_occurrence_distance_and_shared_endpoint(node_router):
    source = document([(11, 1, 1, False, [[0, 0, 0], [100, 0, 0], [100, 0, 100], [0, 0, 0]])])
    package = compile_navigation(source)
    result = node_router(package, [query([11, 0], [11, 1]), query([11, .8], [11, .2])])["results"]
    assert result[0]["distanceM"] == 0
    assert result[1]["distanceM"] == pytest.approx(package["edges"][0]["lengthM"]*.4)


def test_export_embeds_navigation_and_escapes_road_names(tmp_path):
    from html.parser import HTMLParser
    from csmodernmap.preview_scene import PreviewSceneBundle
    from csmodernmap.web_export_v2 import payload_from_preview_bundle, render_export_html

    source = document([(11, 1, 2, True)])
    source.networks[0].display_name = '</SCRIPT><script>alert("road")</script>'
    session = DocumentSession(source)
    bundle_path = tmp_path / "scene"; bundle_path.mkdir()
    bundle = PreviewSceneBundle(bundle_path, "snapshot", 1,
        {"sources": {}, "navigation": {"schemaVersion": 1, "url": "navigation.json"}}, navigation_session=session)
    payload = payload_from_preview_bundle(bundle)
    assert payload["embedded"]["sources"]["navigation.json"]["edges"][0]["name"] == source.networks[0].display_name
    viewer = tmp_path / "viewer"; assets = viewer / "assets"; assets.mkdir(parents=True)
    (viewer / "index.html").write_text('<script src="./assets/index-test.js"></script><link href="./assets/index-test.css">', encoding="utf8")
    for name in ("index-test.js", "index-test.css", "maplibre-gl-csp-worker.js"):
        (assets / name).write_text("", encoding="utf8")
    (viewer / "preview-errors.js").write_text("", encoding="utf8")
    payload["manifest"]["watermark"] = {"text": '</SCRIPT><script>alert("wm")</script>'}
    class Parser(HTMLParser):
        scripts = []
        def handle_starttag(self, tag, attrs):
            if tag == "script":
                self.scripts.append(dict(attrs))
    html_out = render_export_html(payload, viewer, city='</SCRIPT><script>alert("city")</script>')
    parser = Parser(); parser.feed(html_out)
    assert "<script>alert(" not in html_out
    assert [s.get("type") for s in parser.scripts] == [
        "application/json", None, None, "application/json", "application/octet-stream", "module",
    ]
    assert parser.scripts[4].get("data-cmm-chunk") == "source:navigation.json"


@pytest.mark.parametrize("region", [None, [30, -10, 90, 10]])
def test_html_retains_network_but_drops_selected_route(tmp_path, region):
    from types import SimpleNamespace
    from csmodernmap.preview_scene import PreviewSceneBundle
    from csmodernmap.web_export_v2 import payload_from_preview_bundle
    package = compile_navigation(document([(11, 1, 2, True)]))
    bundle = PreviewSceneBundle(tmp_path, 'scene', 1, {'sources': {},
        'navigation': {'schemaVersion': 1, 'url': 'navigation.json'},
        'navigationRoute': {'includeInExports': True}, 'navigationRouteOmitted': 'old-warning'},
        navigation_session=SimpleNamespace(navigation=lambda: package))
    payload = payload_from_preview_bundle(bundle, region=region)
    exported = payload['embedded']['sources']['navigation.json']
    if region is None:
        assert exported == package
    else:
        assert exported['geometries']['11:clip:0'] == [[30, 0, 0], [90, 0, 0]]
    assert payload['manifest']['navigation']['schemaVersion'] == 1
    for key in ('navigationRoute', 'navigationRouteOmitted'):
        assert key not in payload['manifest'] and key not in payload


def test_export_can_omit_navigation_without_preparing_the_graph(tmp_path):
    from types import SimpleNamespace
    from csmodernmap.preview_scene import PreviewSceneBundle
    from csmodernmap.web_export_v2 import payload_from_preview_bundle

    def unexpected_compile():
        raise AssertionError("Navigation was disabled for this export")
    bundle = PreviewSceneBundle(tmp_path, "scene", 1, {
        "sources": {}, "navigation": {"schemaVersion": 1, "url": "navigation.json"}},
        navigation_session=SimpleNamespace(navigation=unexpected_compile))
    payload = payload_from_preview_bundle(bundle, navigation_enabled=False)
    assert "navigation" not in payload["manifest"]
    assert "navigation.json" not in payload["embedded"]["sources"]


def driving_document(roads, nodes=None):
    source = document(roads, nodes)
    for road in source.networks:
        road.car_speed = {"forward": 20.0, "backward": 20.0, "unit": "m/s", "source": "fixture-effective"}
    source.traffic = {"schemaVersion": "1.2", "segments": [
        {"segmentId": road.id, "lanes": [
            {"laneType": "Vehicle", "vehicleType": "Car", "width": 3.0,
             "laneDirection": direction, "congestion": 0.0, "maxSpeed": 1.0}
            for direction in ("Forward", "Backward")]} for road in source.networks]}
    return source


def test_driving_facts_roundtrip_and_cost_revision_excludes_topology():
    source = driving_document([(11, 1, 2, True)])
    assert MapDocument.from_dict(source.to_dict()).networks[0].car_speed == source.networks[0].car_speed
    first = compile_navigation(source)
    source.traffic["segments"][0]["lanes"][0]["congestion"] = .9
    second = compile_navigation(source)
    assert first["graphRevision"] == second["graphRevision"]
    assert first["costRevision"] != second["costRevision"]
    assert first["snapshotId"] != second["snapshotId"]
    assert second["edges"][0]["recommendedCostPerMeter"] > first["edges"][0]["recommendedCostPerMeter"]


@pytest.mark.parametrize("preference", ["traffic", "speed", "level"])
def test_recommended_route_uses_traffic_speed_and_class(node_router, preference):
    nodes = {1: [0, 0, 0], 2: [100, 0, 0], 3: [100, 0, 100], 4: [0, 0, 110]}
    source = driving_document([(11, 1, 2, True), (12, 2, 3, True), (13, 1, 4, True), (14, 4, 3, True)], nodes)
    for road in source.networks:
        road.level = "MAIN"
        if preference == "level":
            road.level = "BRANCH" if road.id in (11, 12) else "HIGHWAY"
        if preference == "speed" and road.id in (11, 12):
            road.car_speed.update(forward=10.0, backward=10.0)
    if preference == "traffic":
        for segment in source.traffic["segments"][:2]:
            for lane in segment["lanes"]:
                lane["congestion"] = .9
    package = compile_navigation(source)
    results = node_router(package, [query([11, 0], [12, 1]),
        {**query([11, 0], [12, 1]), "profile": "car-balanced"}])["results"]
    assert results[0]["edgeIds"] == ["road:11:f", "road:12:f"]
    assert results[0]["distanceM"] == pytest.approx(200)
    assert results[1]["edgeIds"] == ["road:13:f", "road:14:f"]
    assert results[1]["distanceM"] > results[0]["distanceM"]
    assert results[1]["durationSeconds"] == pytest.approx((110 + math.hypot(100, 10)) / 20 * 1.3)


@pytest.mark.parametrize("profile", ["car-balanced", "car-fastest"])
def test_directional_partial_cost_and_clipping(node_router, profile):
    source = driving_document([(11, 1, 2, True)])
    source.networks[0].car_speed.update(forward=30, backward=10)
    source.traffic["segments"][0]["lanes"][1]["congestion"] = .9
    package = compile_navigation(source)
    queries = [{**query([11, a], [11, b]), "profile": profile} for a, b in ((.2, .8), (.8, .2))]
    results = node_router(package, queries)["results"]
    clipped = clip_navigation(package, [10, -10, 90, 10])
    assert clipped["graphRevision"] != package["graphRevision"]
    a, b = (snaps[0] for snaps in node_router(clipped, [{"snap": [20, 0, 0]}, {"snap": [80, 0, 0]}])["results"])
    assert a["geometryRef"] == b["geometryRef"] == "11:clip:0"
    assert (a["fraction"], b["fraction"]) == pytest.approx((.125, .875))
    local = node_router(clipped, [{**query(start, end), "profile": profile}
                                  for start, end in ((a, b), (b, a))])["results"]
    for result, recalculated, edge in zip(results, local, package["edges"], strict=True):
        assert result["distanceM"] == pytest.approx(60)
        expected_cost = 60*edge["recommendedCostPerMeter"] if profile == "car-balanced" else result["durationSeconds"]
        assert result["cost"] == pytest.approx(expected_cost)
        assert recalculated["edgeIds"] == [f"{edge['id']}:clip:0"]
        assert recalculated["traversals"][0]["fromFraction"] == pytest.approx(.125)
        assert recalculated["traversals"][0]["toFraction"] == pytest.approx(.875)
        assert recalculated["cost"] == pytest.approx(result["cost"])
        assert recalculated["durationSeconds"] == pytest.approx(result["durationSeconds"])
    assert results[1]["cost"] > results[0]["cost"]


def test_driving_candidates_merge_paths_and_preserve_highway_preference(node_router):
    nodes = {1: [-20, 0, 0], 2: [0, 0, 0], 3: [100, 0, 0], 4: [120, 0, 0]}
    source = driving_document([
        (10, 1, 2, False), (20, 2, 3, False), (21, 2, 3, False, [nodes[2], [50, 0, 30], nodes[3]]),
        (22, 2, 3, False, [nodes[2], [50, 0, 60], nodes[3]]), (30, 3, 4, False)], nodes)
    for road, (level, speed) in zip(source.networks[1:4], [('HIGHWAY', 5), ('MAIN', 15), ('BRANCH', 21)]):
        road.level = level
        road.car_speed.update(forward=speed)
    package = compile_navigation(source)
    departure, arrival = {'snap': [-10, 0, 0]}, {'snap': [110, 0, 0]}
    origin, destination = (snaps[0] for snaps in node_router(package, [departure, arrival])['results'])
    options = {**query(origin, destination), 'drivingCandidates': True}
    all_routes, local_routes = node_router(package, [options, {**options, 'preferences': {'avoidHighways': True}}])['results']
    assert [candidate['route']['edgeIds'][1] for candidate in all_routes] == ['road:21:f', 'road:20:f', 'road:22:f']
    assert [candidate['profiles'] for candidate in local_routes] == [['car-balanced', 'car-shortest'], ['car-fastest']]
    for candidates, avoid in ((all_routes, False), (local_routes, True)):
        for candidate in candidates:
            assert candidate['route'].get('avoidHighways', False) is avoid


def test_worker_prepares_distinct_driving_routes_without_simulation_cuts(node_router):
    source = driving_alternatives((20, 'BRANCH', None), (21, 'HIGHWAY', [50, 0, 30]))
    source.networks[1].car_speed.update(forward=5)
    source.networks[2].car_speed.update(forward=30)
    package = compile_navigation(source)
    options = {**query([10, .5], [30, .5]), 'worker': True}
    candidates, prepared = node_router(package, [options, {**options, 'prepare': True}])['results']
    assert prepared['status'] == 'ok' and prepared['requestId'] == 3
    assert len(prepared['result']) == 2
    for candidate, drawing in zip(candidates['result'], prepared['result'], strict=True):
        route = candidate['route']
        assert drawing['profile'] == route['costProfile']
        assert [part['edge']['id'] for part in drawing['parts']] == route['edgeIds']
        assert len(drawing['strokes']) == 3
        assert drawing['strokes'][-1]['properties']['routeEnd'] == pytest.approx(route['distanceM'])
        assert all(f['properties']['routeProfile'] == drawing['profile'] for f in drawing['strokes'] + drawing['arrows'])


def test_driving_overview_simplifies_across_traffic_boundary(node_router):
    nodes = {1: [0, 0, 0], 2: [50, 0, 5], 3: [100, 0, 0], 4: [100, 0, 100]}
    source = driving_document([(11, 1, 2, True), (12, 2, 3, True), (13, 3, 4, True)], nodes)
    source.traffic['segments'][0]['lanes'][0]['congestion'] = .9
    options = {**query([11, 0], [13, 1]), 'worker': True, 'prepare': True}
    route = node_router(compile_navigation(source), [options])['results'][0]['result'][0]
    first, second = route['overview']
    a, b = first['geometry']['coordinates'], second['geometry']['coordinates']
    assert [first['properties']['congestion'], second['properties']['congestion']] == [.9, 0]
    assert a[-1] == b[0] and a[-1][0] == 0
    assert b[-2][0] == 0 and b[-1][0] < 0  # 保留直角转弯
    assert route['parts'][0]['points'][-1] == nodes[2]


def driving_alternatives(*roads):
    nodes = {1: [-20, 0, 0], 2: [0, 0, 0], 3: [100, 0, 0], 4: [120, 0, 0]}
    source = driving_document([(10, 1, 2, True), *(
        (road_id, 2, 3, True, [nodes[2], midpoint, nodes[3]] if midpoint else [nodes[2], nodes[3]])
        for road_id, _, midpoint in roads), (30, 3, 4, True)], nodes)
    for road, (_, level, _) in zip(source.networks[1:], roads):
        road.level = level
    return source


@pytest.mark.parametrize('highway_midpoint, preferred_edge', [
    ([50, 0, 27], 'road:21:f'), (None, 'road:20:f'), ([-25, 0, 5], 'road:20:f'),
], ids=['short-detour', 'local-only', 'long-backtrack'])
def test_highway_preference_keeps_local_access(node_router, highway_midpoint, preferred_edge):
    roads = [(20, 'MAIN', None)]
    if highway_midpoint:
        roads.append((21, 'HIGHWAY', highway_midpoint))
    package = compile_navigation(driving_alternatives(*roads))
    options = {**query([10, .5], [30, .5]), 'profile': 'car-balanced'}
    default, preferred = node_router(package, [options,
        {**options, 'preferences': {'preferHighways': True}}])['results']
    assert default['edgeIds'] == ['road:10:f', 'road:20:f', 'road:30:f']
    assert preferred['edgeIds'] == ['road:10:f', preferred_edge, 'road:30:f']
    assert preferred['preferHighways'] is True


def test_highway_preference_lower_bound_keeps_a_star_optimal(node_router):
    nodes = {1: [0, 0, -20], 2: [0, 0, 0], 3: [1000, 0, 0], 4: [1000, 0, 20], 5: [-30, 0, 0]}
    source = driving_document([(10, 1, 2, False), (20, 2, 3, False), (21, 2, 5, False),
                               (22, 5, 3, False), (30, 3, 4, False)], nodes)
    for road in source.networks:
        road.level = 'HIGHWAY' if road.id == 22 else 'MAIN'
        road.car_speed.update(forward=50/3.6)
    package = compile_navigation(source)
    options = {**query([10, .5], [30, .5]), 'profile': 'car-balanced'}
    default, preferred = node_router(package, [options,
        {**options, 'preferences': {'preferHighways': True}}])['results']
    assert default['edgeIds'][1:-1] == ['road:20:f']
    assert preferred['edgeIds'][1:-1] == ['road:21:f', 'road:22:f']
    assert preferred['cost'] == pytest.approx(50*1.05 + 1030*.9)


def test_worker_main_road_preference_combines_with_highway_exclusion(node_router):
    package = compile_navigation(driving_alternatives(
        (20, 'BRANCH', None), (21, 'MAIN', [50, 0, 30]), (22, 'HIGHWAY', [50, 0, 25])))
    options = query([10, .5], [30, .5])
    combined = {'avoidHighways': True, 'preferHighways': True, 'preferMainRoads': True, 'avoidCongestion': True}
    default, main, combined_reply, invalid = node_router(package, [
        {**options, 'profile': 'car-balanced'},
        {**options, 'profile': 'car-balanced', 'preferences': {'preferMainRoads': True}},
        {**options, 'worker': True, 'preferences': combined},
        {**options, 'worker': True, 'preferences': {'avoidCongestion': 'true'}},
    ])['results']
    assert default['edgeIds'][1] == 'road:22:f'
    assert main['edgeIds'] == ['road:10:f', 'road:21:f', 'road:30:f']
    assert combined_reply['status'] == 'ok' and combined_reply['costRevision'] == package['costRevision']
    assert invalid['code'] == 'INVALID_QUERY'
    candidates = combined_reply['result']
    assert [candidate['profiles'] for candidate in candidates] == [['car-balanced'], ['car-shortest', 'car-fastest']]
    assert candidates[0]['route']['edgeIds'] == main['edgeIds']
    shortest = candidates[1]['route']
    assert shortest['edgeIds'][1] == 'road:20:f'
    assert shortest['cost'] == shortest['distanceM']
    for candidate in candidates:
        route = candidate['route']
        assert 'preferHighways' not in route
        assert route['avoidHighways'] and route['preferMainRoads'] and route['avoidCongestion']


def test_avoid_congestion_uses_direction_and_leaves_missing_directions_neutral(node_router):
    source = driving_alternatives((20, 'BRANCH', None), (21, 'BRANCH', [50, 0, 30]))
    source.traffic['segments'] = [segment for segment in source.traffic['segments'] if segment['segmentId'] != 21]
    source.traffic['segments'][1]['lanes'][0]['congestion'] = .15
    package = compile_navigation(source)
    assert package['capabilities']['directionalTraffic'] == 'available'
    assert package['diagnostics']['trafficDirections'] == 6
    options = {**query([10, .5], [30, .5]), 'profile': 'car-balanced'}
    reverse = {**options, **query(options['destination'], options['origin'])}
    avoid = {'avoidCongestion': True}
    forward, detour, backward, backward_avoid = node_router(package, [options,
        {**options, 'preferences': avoid}, reverse, {**reverse, 'preferences': avoid}])['results']
    assert forward['edgeIds'][1] == 'road:20:f'
    assert detour['edgeIds'][1] == 'road:21:f'
    assert detour['cost'] == pytest.approx(detour['distanceM']*(50/3.6)/20*1.15)
    assert 'TRAFFIC_MISSING' in detour['warningCodes']
    assert backward['edgeIds'][1] == 'road:20:b'
    for field in ('edgeIds', 'distanceM', 'durationSeconds', 'cost'):
        assert backward[field] == backward_avoid[field]

    source.traffic = None
    missing = compile_navigation(source)
    assert missing['capabilities']['directionalTraffic'] == 'missing'
    assert missing['diagnostics']['trafficDirections'] == 0
    ordinary, avoid_unavailable = node_router(missing, [options, {**options, 'preferences': avoid}])['results']
    assert ordinary == avoid_unavailable


def test_severe_congestion_replaces_base_weight_and_keeps_only_road_passable(node_router):
    source = driving_document([(11, 1, 2, True)])
    source.networks[0].level = 'HIGHWAY'
    source.traffic['segments'][0]['lanes'][0]['congestion'] = 1
    package = compile_navigation(source)
    options = {**query([11, .2], [11, .8]), 'profile': 'car-balanced'}
    default, preferred = node_router(package, [options, {**options, 'preferences': {
        'avoidCongestion': True, 'preferHighways': True}}])['results']
    for field in ('edgeIds', 'distanceM', 'durationSeconds'):
        assert default[field] == preferred[field]
    assert preferred['cost'] == pytest.approx(60*(50/3.6)/20*.9*11)


def test_local_html_recalculates_capabilities_from_retained_drivable_edges(node_router):
    from csmodernmap.export_clip import clip_scene_payload

    nodes = {1: [0, 0, 0], 2: [100, 0, 0], 3: [200, 0, 0], 4: [300, 0, 0]}
    source = driving_document([(11, 1, 2, False), (12, 3, 4, False)], nodes)
    source.networks[0].level = None
    source.traffic['segments'][0]['lanes'].pop(0)  # Only the forbidden direction has traffic here.
    package = compile_navigation(source)
    options = {**query([11, .2], [11, .8]), 'profile': 'car-balanced',
               'preferences': {'preferMainRoads': True, 'avoidCongestion': True}}
    route = node_router(package, [options])['results'][0]
    payload = {'manifest': {}, 'embedded': {'sources': {'navigation.json': package}, 'images': {}}}
    clipped_payload = clip_scene_payload(payload, [10, -10, 90, 10])
    local = clipped_payload['embedded']['sources']['navigation.json']
    assert len(local['edges']) == 1
    assert local['diagnostics']['trafficDirections'] == 0
    for capability in ('roadLevels', 'avoidHighways', 'directionalTraffic'):
        assert package['capabilities'][capability] == 'available'
        assert local['capabilities'][capability] == 'missing'
    recalculated = node_router(local, [{**options, 'origin': ['11:clip:0', .125],
                                       'destination': ['11:clip:0', .875]}])['results'][0]
    assert recalculated['edgeIds'] == ['road:11:f:clip:0']
    assert recalculated['cost'] == pytest.approx(route['cost'])
    assert 'preferMainRoads' not in recalculated and 'avoidCongestion' not in recalculated
    other = clip_navigation(package, [210, -10, 290, 10])
    assert other['capabilities']['roadLevels'] == other['capabilities']['directionalTraffic'] == 'available'
    assert other['diagnostics']['trafficDirections'] == 1


def test_driving_preference_model_changes_cost_revision_and_preserves_legacy_packages(node_router, monkeypatch):
    from csmodernmap.services.navigation import COST_MODEL

    source = driving_document([(11, 1, 2, True), (12, 1, 2, True)])
    first = copy.deepcopy(compile_navigation(source))
    monkeypatch.setitem(COST_MODEL['drivingPreferences'], 'mainRoadFactor', .85)
    second = compile_navigation(source)
    assert first['graphRevision'] == second['graphRevision']
    assert first['costRevision'] != second['costRevision']
    options = {**query([11, .2], [11, .8]), 'profile': 'car-balanced'}
    first['costModel'].pop('drivingPreferences')
    del first['capabilities']['roadLevels'], first['capabilities']['directionalTraffic']
    default, requested = node_router(first, [options,
        {**options, 'preferences': {'preferHighways': True, 'avoidCongestion': True}}])['results']
    assert default == requested


@pytest.mark.parametrize("schema", ["1.1", "1.2", "2.0"])
def test_legacy_prefab_units_and_explicit_missing_speed(schema):
    source = driving_document([(11, 1, 2, True)])
    source.traffic["schemaVersion"] = schema
    source.networks[0].car_speed = None
    legacy = compile_navigation(source)
    assert legacy["edges"][0]["speedLimitMps"] == pytest.approx(50/3.6)
    assert legacy["edges"][0]["speedSource"] == "cs1-prefab-legacy"
    source.networks[0].car_speed = {"forward": None, "backward": 12, "unit": "m/s", "source": "native"}
    current = compile_navigation(source)
    assert current["edges"][0]["speedLimitMps"] is None
    assert current["edges"][0]["recommendedCostPerMeter"] == pytest.approx(1.15)
    assert current["edges"][1]["speedLimitMps"] == 12


@pytest.mark.parametrize("game", ["cs1", "cs2"])
def test_duration_uses_directional_speed_and_partial_distance(node_router, game):
    source = driving_document([(11, 1, 2, True)])
    source.metadata.origin.game = game
    source.networks[0].car_speed.update(forward=20, backward=10)
    source.traffic['segments'][0]['lanes'][0]['congestion'] = .5
    package = compile_navigation(source)
    queries = [{**query([11, a], [11, b]), 'profile': profile}
               for profile in ('car-shortest', 'car-balanced') for a, b in ((.2, .8), (.8, .2), (.5, .5))]
    results = node_router(package, queries)['results']
    assert [result['durationSeconds'] for result in results] == pytest.approx([7.8, 7.8, 0, 7.8, 7.8, 0])
    assert all(result['durationModel'] == 'car-speed-traffic-v2' for result in results)
    assert results[0]['cost'] != results[3]['cost']


def test_duration_missing_limit_uses_assumed_60_kmh(node_router):
    source = driving_document([(11, 1, 2, True), (12, 2, 3, True)])
    source.networks[1].car_speed.update(forward=None, backward=None)
    package = compile_navigation(source)
    results = node_router(package, [query([11, .2], [11, .8]), query([11, .2], [12, .8])])['results']
    assert results[0]['durationSeconds'] == pytest.approx(3.9)
    assert results[1]['durationSeconds'] == pytest.approx(11.44)
    assert 'SPEED_LIMIT_MISSING' in results[1]['warningCodes']
    package.pop('durationModel')
    old = node_router(package, [query([11, .2], [11, .8])])['results'][0]
    assert old['durationSeconds'] == pytest.approx(3.9)
    assert old['durationModel'] == 'car-speed-traffic-v2'


@pytest.mark.parametrize('model, congestion, limit, seconds', [
    ('car-speed-traffic-v2', .5, 20, 7.8),
    ('car-speed-traffic-v2', None, 30, 4.68),
    ('car-speed-traffic-v2', None, 10, 7.8),
    ('car-speed-traffic-v2', 1, 20, 56.16),
    ('car-speed-traffic-v2', .9999, 20, 56.16),
    ('car-speed-traffic-v2', 1, 1, 78),
    ('car-speed-traffic-v2', .5, None, 9.36),
    ('car-speed-traffic-v2', None, None, 4.68),
    ('car-speed-traffic-v2', 0, 20, 3.9),
    (None, 1, 20, 56.16),
])
def test_duration_handles_traffic_limits_and_missing_model(node_router, model, congestion, limit, seconds):
    package = compile_navigation(driving_document([(11, 1, 2, True)]))
    if model is None:
        package.pop('durationModel')
    else:
        package['durationModel'] = model
    for edge in package['edges']:
        edge.update(congestion=congestion, speedLimitMps=limit)
    route = node_router(package, [query([11, .2], [11, .8])])['results'][0]
    assert route['durationSeconds'] == pytest.approx(seconds)
    assert 'TRAFFIC_BLOCKED' not in route['warningCodes']


def test_worker_rejects_retired_duration_model(node_router):
    package = compile_navigation(driving_document([(11, 1, 2, True)]))
    package['durationModel'] = 'car-speed-limit-v1'
    reply = node_router(package, [{**query([11, .2], [11, .8]), 'worker': True}])['results'][0]
    assert reply['requestId'] == 1
    assert reply['status'] == 'error' and reply['code'] == 'DATA_INCOMPLETE'


def test_duration_uses_explicit_legacy_limit(node_router):
    source = driving_document([(11, 1, 2, True)])
    source.networks[0].car_speed = None
    package = compile_navigation(source)
    route = node_router(package, [query([11, .1], [11, .9])])['results'][0]
    assert route['durationSeconds'] == pytest.approx(80/(50/3.6)*1.3)
    assert 'PREFAB_SPEED_LIMIT' in route['warningCodes']


def test_continue_only_at_native_junctions(node_router):
    nodes = {1: [0, 0, 0], 2: [100, 0, 0], 3: [200, 0, 0], 4: [300, 0, 0],
             5: [100, 0, 100], 6: [200, 0, -100]}
    roads = [(11, 1, 2, True), (12, 2, 3, True), (13, 3, 4, True)]
    source = driving_document(roads, nodes)
    for index, road in enumerate(source.networks):
        road.display_name = f'名称{index}'
        road.level = 'HIGHWAY'
    result = node_router(compile_navigation(source), [query([11, 0], [13, 1])])['results'][0]
    assert [step['kind'] for step in result['maneuvers']] == ['depart', 'arrive']
    assert result['maneuvers'][0]['distanceM'] == pytest.approx(300)
    assert result['roadNames'] == ['名称0', '名称1', '名称2']
    # 同名直行道路经过两个实际路口，保留两个继续提示。
    source = driving_document(roads + [(14, 2, 5, True), (15, 6, 3, False)], nodes)
    for road in source.networks:
        road.display_name = '同一条道路'
    result = node_router(compile_navigation(source), [query([11, 0], [13, 1])])['results'][0]
    assert [step['kind'] for step in result['maneuvers']] == ['depart', 'continue', 'continue', 'arrive']
    assert sum(step['distanceM'] for step in result['maneuvers']) == pytest.approx(300)


def test_curves_and_projected_crossings_are_not_turn_instructions(node_router):
    nodes = {1: [0, 0, 0], 2: [100, 0, 0], 3: [100, 0, 100],
             4: [50, 20, -50], 5: [150, 20, 50], 6: [100, 0, -100]}
    roads = [(11, 1, 2, True), (12, 2, 3, True), (13, 4, 5, True)]
    result = node_router(compile_navigation(driving_document(roads, nodes)), [query([11, 0], [12, 1])])['results'][0]
    assert [step['kind'] for step in result['maneuvers']] == ['depart', 'arrive']
    source = driving_document(roads + [(14, 2, 6, True)], nodes)
    result = node_router(compile_navigation(source), [query([11, 0], [12, 1])])['results'][0]
    assert [step['kind'] for step in result['maneuvers']] == ['depart', 'left', 'arrive']
