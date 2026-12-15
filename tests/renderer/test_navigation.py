import json
import subprocess
from pathlib import Path

import pytest

from csmodernmap.cmm import MapDocument
from csmodernmap.services.navigation import compile_navigation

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
    target = tmp_path_factory.mktemp("navigation-node")
    setup = r"""
const fs = require('node:fs'), path = require('node:path'), {pathToFileURL} = require('node:url');
const viewer = process.argv[1], output = process.argv[2];
const ts = require(path.join(viewer, 'node_modules/typescript'));
const modules = {'ngraph.graph': 'ngraph.graph/index.js', 'ngraph.path': 'ngraph.path/dist/ngraph.path.es.js', 'flatbush': 'flatbush/index.js', 'flatqueue': 'flatqueue/index.js'};
for (const name of ['types', 'geometry', 'itinerary', 'candidates', 'line-timing', 'journey-timing', 'time-planner', 'router']) {
  const source = fs.readFileSync(path.join(viewer, 'src/routing', name+'.ts'), 'utf8');
  let code = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022}}).outputText;
  code = code.replace(/from ['"]\.\/([\w-]+)['"]/g, "from './$1.mjs'");
  for (const [key, value] of Object.entries(modules)) code = code.replaceAll("'"+key+"'", JSON.stringify(pathToFileURL(path.join(viewer, 'node_modules', value)).href));
  fs.writeFileSync(path.join(output, name+'.mjs'), code);
}
"""
    subprocess.run(["node", "-e", setup, str(VIEWER), str(target)], check=True)
    driver = target / "query.mjs"
    driver.write_text("""
import fs from 'node:fs';
import {Router} from './router.mjs';
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const router = new Router(input.package);
const results = [];
for (const query of input.queries) {
  try {
    const snap = value => Array.isArray(value) ? {geometryRef: String(value[0]), fraction: value[1], distanceM: 0} : value;
    const {preferences} = query;
    if (query.snap) results.push(router.snap(query.snap, query.profile, query.target, preferences));
    else results.push(router.route(snap(query.origin), snap(query.destination), query.knownRulesOnly, query.profile,
      query.costConfigId, undefined, undefined, false, preferences));
  } catch(error) {
    results.push({status: 'error', code: error.code, detail: error.message});
  }
}
process.stdout.write(JSON.stringify({results}));
""", encoding="utf-8")
    def run(package, queries):
        result = subprocess.run(["node", str(driver)], input=json.dumps({"package": package, "queries": queries}),
                                text=True, encoding="utf-8", stdout=subprocess.PIPE, check=True, timeout=15)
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


def test_oneway_detour_and_disconnected_crossing(node_router):
    package = compile_navigation(document([(11, 1, 2, False), (12, 2, 3, False), (13, 3, 4, False), (14, 4, 1, False)]))
    result = node_router(package, [query([11, .8], [11, .2])])["results"][0]
    assert result["distanceM"] == pytest.approx(340)
    assert result["edgeIds"] == ["road:11:f", "road:12:f", "road:13:f", "road:14:f", "road:11:f"]
    package = compile_navigation(document([(11, 1, 3, True), (12, 2, 4, True)]))
    assert node_router(package, [query([11, .2], [12, .8])])["results"][0]["code"] == "NO_PATH"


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


def test_loop_wrap_keeps_one_boarding(node_router):
    source = transit_document()
    source.routes = source.routes[:1]
    source.routes[0].stop_ids = [21, 22, 23, 21]
    source.routes[0].is_closed = True
    package = compile_navigation(source)
    result = plan(node_router, package, (5980, 0, 0), (20, 0, 0))
    assert result["boardings"] == 1


def test_unconnected_road_crossing_is_not_a_transfer(node_router):
    source = document([(11, 1, 2, True), (12, 3, 4, True)],
                      {1: [-1000, 0, 0], 2: [1000, 0, 0], 3: [0, 0, -1000], 4: [0, 0, 1000]})
    package = compile_navigation(source)
    result = plan(node_router, package, (-800, 0, 0), (0, 0, 800))
    assert result['code'] == 'NO_PATH'
