import io
import json
import os
import time
import gzip
from zipfile import ZipFile
from pathlib import Path
from types import SimpleNamespace

from browser_support import browser_page, load, screenshot
from PIL import Image, ImageChops, ImageSequence
import pytest
from test_preview_3d_browser import expose_map

from csmodernmap.city_growth import GROWTH_LAYERS, GrowthIndex, validate_stage
from csmodernmap.cmm import DocumentSession, MapDocument, dump_json, load_document
from csmodernmap.gui_render_worker import run_render_task
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.growth_replay import GrowthReplay, compile_replay
from csmodernmap.preview_scene import PreviewSceneCompiler, PreviewSceneServer, preview_source_signatures
from csmodernmap.ui_contracts import ContextMode
from csmodernmap.winui_engine import EngineServer, LoopScheduler


@pytest.fixture
def city(tmp_path):
    data = json.loads((Path(__file__).parents[1] / "fixtures/tiny-city.cmm").read_bytes())
    data["metadata"]["origin"]["game"] = "cs1"
    building = data["buildings"][0]
    building["build_index"] = 10
    building["footprint"] = [[30, 30], [70, 30], [70, 65], [30, 65]]
    data["buildings"].extend([{**building, "id": 101, "parent_id": 100, "build_index": 30},
                              {**building, "id": 102, "build_index": None}])
    old, new = data["networks"]
    old.update(growth_initial=True, build_index=250)
    new["build_index"] = 20
    data["networks"].append({**new, "id": 21, "kind": "RAIL", "build_index": 20})
    path = tmp_path / "city.cmm"
    path.write_text(json.dumps(data), encoding="utf8")
    return path, DocumentSession(MapDocument.from_dict(data))


@pytest.mark.parametrize(("game", "source_version", "saved_version"), [
    ("cs1", "cmm-v1", "cmm1.2"), ("cs2", "cmm1.2", "cmm1.2"),
])
def test_archive_export_version_by_game(city, tmp_path, game, source_version, saved_version):
    _, session = city
    session.document.metadata.origin.game = game
    session.document.schema_version = source_version
    archive = tmp_path / 'export.cmm'
    dump_json(session.document, archive)
    document = load_document(archive)
    assert document.schema_version == saved_version
    assert GrowthIndex.build(document) == GrowthIndex.for_session(session)


def test_shared_percentiles_and_unknowns(city):
    _, session = city
    index = GrowthIndex.for_session(session)
    assert index is GrowthIndex.for_session(session)
    assert index is GrowthIndex.for_session(session.for_background_render())
    assert index.buildings == {100: 1, 101: 1}
    assert index.segments == {10: 0, 20: 34, 21: 34}
    assert index.poi_stage("building", 100) == 1
    assert index.poi_stage("segment", 20) == 34
    assert index.poi_stage("park", 100) == 100
    assert len(session.document.buildings) == 3
    for invalid in (-1, True, 2.3, 101):
        with pytest.raises(ValueError):
            validate_stage(invalid)


def test_original_family_with_zero_build_index(city):
    _, session = city
    raw = session.document.to_dict()
    root, child = raw["buildings"][:2]
    root["growth_initial"] = True
    child["build_index"] = 0
    assert GrowthIndex.build(MapDocument.from_dict(raw)).buildings == {100: 0, 101: 0}
    child["build_index"] = None
    assert GrowthIndex.build(MapDocument.from_dict(raw)).buildings == {}


@pytest.mark.parametrize("game", ["cs1", "cs2"])
def test_legacy_has_no_growth(city, game):
    _, session = city
    raw = session.document.to_dict()
    raw["metadata"]["origin"]["game"] = game
    for record in raw["buildings"] + raw["networks"]:
        record.pop("build_index", None)
        record.pop("growth_initial", None)
    assert not GrowthIndex.build(MapDocument.from_dict(raw)).available
    raw["networks"][0]["build_index"] = -1
    with pytest.raises(ValueError, match="build_index"):
        MapDocument.from_dict(raw)


def test_archive_keeps_geometry_with_invalid_growth_fields(city, tmp_path):
    _, session = city
    raw = session.document.to_dict()
    raw["schema_version"] = "cmm1.2"
    road = raw["networks"][1]
    building = raw["buildings"][0]
    road["build_index"] = -1
    building["growth_initial"] = "unknown"
    path = tmp_path / "invalid-growth.cmm"
    with ZipFile(path, "w") as archive:
        archive.writestr("city.json", json.dumps(raw))

    document = load_document(path)
    assert document.network(road["id"]).geometry == session.document.network(road["id"]).geometry
    assert document.building(building["id"]).footprint == session.document.building(building["id"]).footprint
    index = GrowthIndex.build(document)
    assert road["id"] not in index.segments and building["id"] not in index.buildings
    assert index.segments[21] > 0
    issues = [issue for issue in document.issues if issue.code == "READ_GROWTH_UNKNOWN"]
    assert {(issue.refs[0].kind, issue.refs[0].id) for issue in issues} == {
        ("network", road["id"]), ("building", building["id"])}


def test_preparation_cancel_retry_and_session_reuse(city, monkeypatch):
    from threading import Event
    _, session = city
    replay = GrowthReplay()
    started, resume, finished = Event(), Event(), Event()
    compiled = []
    def compile_assets(_session, _progress, check):
        compiled.append(_session)
        if len(compiled) == 1:
            started.set()
            resume.wait(5)
            try:
                check()
            finally:
                finished.set()
        return b"compressed line data"

    monkeypatch.setattr("csmodernmap.growth_replay.compile_replay", compile_assets)
    def complete():
        job = replay.prepare(session)
        for _ in range(100):
            status = replay.status(job, "http://localhost")
            if status["progress"] == 100:
                return job, status["assets"]
            time.sleep(.01)
        pytest.fail("Preparation did not complete")

    cancelled = replay.prepare(session)
    assert started.wait(5)
    replay.cancel(cancelled)
    resume.set()
    assert finished.wait(5)
    assert replay.status(cancelled, "") == {"cancelled": True}
    job, assets = complete()
    assert complete() == (job, assets)
    assert len(compiled) == 2
    replay.reset()
    assert replay.status(job, "") == {"cancelled": True}
    assert replay.asset(assets["lines"].split("/")[-1]) is None


def test_preview_only_compiles_the_present(city, modern_style):
    _, session = city
    full = PreviewSceneCompiler.compile_full(session, modern_style, 1, options={"growthStage": 100})
    try:
        assert {"growthStage", "growthLayers"}.isdisjoint(full.manifest)
        assert "transit" in full.manifest["sources"]
        with pytest.raises(ValueError, match="growthStage"):
            preview_source_signatures(modern_style, {"growthStage": 0})
        with pytest.raises(ValueError, match="growthStage"):
            PreviewSceneCompiler.compile_full(session, modern_style, 2, previous=full,
                options={"growthStage": 99, "sourceSignatures": full.manifest["sourceSignatures"]})
    finally:
        full.close()


@pytest.fixture
def mixed_date_session(city):
    _, session = city
    raw = session.document.to_dict()
    raw["nodes"] = [{"id": i + 1, "pos": [i * 120, 0, 0]} for i in range(3)]
    original = {**raw["networks"][0], "start_id": 1, "end_id": 2,
                "geometry": [[0, 0, 0], [120, 0, 0]], "custom_name": "River Road"}
    extension = {**original, "id": 11, "start_id": 2, "end_id": 3,
                 "geometry": [[120, 0, 0], [240, 0, 0]], "growth_initial": False, "build_index": 20}
    raw["networks"] = [original, extension, {**original, "id": 30, "kind": "RAIL"},
                       {**extension, "id": 31, "kind": "RAIL"}]
    return DocumentSession(MapDocument.from_dict(raw))


def test_html_omits_replay_data_without_changing_preview(mixed_date_session, modern_style, tmp_path):
    from csmodernmap.preview_geojson import world_to_geo
    from csmodernmap.web_export_v2 import export_preview_bundle

    bundle = PreviewSceneCompiler.compile_full(mixed_date_session, modern_style, 1)
    try:
        original = {path: path.read_bytes() for path in bundle.root.glob("*.geojson")}
        assert b'"growthParts"' in original[bundle.root / "roads.geojson"]
        assert b'"growthStart"' in original[bundle.root / "buildings.geojson"]
        for region, xs in ((None, [0, 120, 240]), ([5, -10, 80, 70], [5, 80])):
            target = tmp_path / ("crop.html" if region else "full.html")
            export_preview_bundle(bundle, "Test", target, region=region)
            html = target.read_text(encoding="utf-8")
            payload, _ = json.JSONDecoder().raw_decode(html.split("<script>window.__CSL_SCENE__=", 1)[1])
            sources = payload["embedded"]["sources"]
            road, = sources["roads.geojson"]["features"]
            assert road["geometry"]["coordinates"] == [world_to_geo(x, 0) for x in xs]
            assert sources["buildings.geojson"]["features"]
            for name in ("roads", "buildings", "pois"):
                for feature in sources[f"{name}.geojson"]["features"]:
                    assert "growthStart" not in feature and "growthParts" not in feature
            assert all(path.read_bytes() == data for path, data in original.items())
    finally:
        bundle.close()


def test_mixed_date_lines_keep_the_extension_hidden(mixed_date_session, modern_style):
    session = mixed_date_session
    full = PreviewSceneCompiler.compile_full(session, modern_style, 1)
    try:
        def features(key):
            return json.loads((full.root / f"{key}.geojson").read_bytes())["features"]
        merged, = features("roads")
        assert [p["properties"]["roadId"] for p in merged["growthParts"]] == [10, 11]
        rail, = features("railway")
        assert len(rail["geometry"]["coordinates"]) == 3
        lines = json.loads(gzip.decompress(compile_replay(session, lambda *_: None, lambda: None)))
        for parts in (merged["growthParts"], lines["railway"], lines["labels"]):
            assert [part["growthStart"] for part in parts] == [0, 34]
            assert all(len(part["geometry"]["coordinates"]) == 2 for part in parts)

        # Feature counts from the original historical scenes for this city.
        tracks = (merged["growthParts"], features("buildings"), lines["railway"], lines["labels"], features("pois"))
        for stage, expected in ((0, (1, 0, 1, 1, 0)), (1, (1, 2, 1, 1, 1)), (34, (2, 2, 2, 2, 1))):
            assert tuple(sum(f["growthStart"] <= stage for f in track) for track in tracks) == expected
    finally:
        full.close()


@pytest.mark.parametrize("game", ["cs1", "cs2"])
def test_native_protocol_and_stage_png(city, tmp_path, monkeypatch, game):
    path, session = city
    session.document.metadata.origin.game = game
    session.document.schema_version = "cmm1.2"
    dump_json(session.document, path)
    session = DocumentSession(load_document(path))
    scheduler = SimpleNamespace(call_soon=lambda *_: 1, call_later=lambda *_: 1, cancel=lambda *_: None)
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    backend.document, backend.session, backend.source_file = session.document, session, str(path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    backend.layer_visibility.update(building=True, road=True, railway=True)
    try:
        assert server.dispatch("getCityGrowth", {"documentEpoch": 0}) == {"available": True}
        with pytest.raises(RuntimeError):
            server.dispatch("getCityGrowth", {"documentEpoch": 1})
        backend._preview_server.start()
        prepared = server.dispatch("prepareCityGrowth", {"documentEpoch": 0})
        job = prepared["job"]
        for _ in range(200):
            state = server.dispatch("cityGrowthProgress", {"documentEpoch": 0, "job": job})
            if state["progress"] == 100:
                break
            time.sleep(0.05)
        assert state["progress"] == 100
        assert server.dispatch("prepareCityGrowth", {"documentEpoch": 0})["job"] == job
        replay = backend._preview_server.growth_replay
        token = state["assets"]["lines"].split("/")[-1]
        lines = json.loads(gzip.decompress(replay.asset(token)[0]))
        assert set(lines) == {"railway", "labels"}
        assert any(f["growthStart"] == 34 for f in lines["railway"])
        historical = server.dispatch("getExportProfile", {"context": "normal", "growthStage": 0})
        assert historical["formats"] == ["PNG", "GIF"]
        with pytest.raises(ValueError, match="growth stage"):
            server.dispatch("getExportProfile", {"context": "normal", "growthStage": -1})

        def render(stage):
            params = {"output": {"size": 512}, "region": {"bounds": [-150, -150, 150, 150], "source": "custom"}}
            if stage is not None:
                params["growthStage"] = stage
            job, _, layers = server._capture_output_snapshot(ContextMode.NORMAL, "PNG", params)
            if stage == 0:
                assert not layers["built_area"] and layers["road"]
            return run_render_task(job, session=session.for_background_render())["image"]
        from csmodernmap.layers.road_layer import RoadLayer
        visible_roads = []
        original_junctions = RoadLayer._junctions
        def capture(layer, order, visible, bounds):
            visible_roads.append((set(layer.scene.roads_by_id), {road.id for road in visible}))
            return original_junctions(layer, order, visible, bounds)
        monkeypatch.setattr(RoadLayer, "_junctions", capture)
        present = render(None)
        assert present.tobytes() == render(100).tobytes()
        assert present.tobytes() != render(0).tobytes()
        assert visible_roads[-1] == ({10, 20}, {10})

        legacy = session.document.to_dict()
        for record in legacy["buildings"] + legacy["networks"]:
            record.pop("build_index", None)
            record.pop("growth_initial", None)
        backend.document = MapDocument.from_dict(legacy)
        backend.session = DocumentSession(backend.document)
        assert server.dispatch("getCityGrowth", {"documentEpoch": 0}) == {"available": False}
        with pytest.raises(ValueError, match="construction order"):
            server.dispatch("prepareCityGrowth", {"documentEpoch": 0})
        backend.leave_document()
        assert replay.asset(token) is None
    finally:
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.parametrize(("playback", "stages_expected", "duration_ms"), [
    (None, list(range(0, 101, 5)), 3000),
    ({"start": 17, "end": 63, "durationMs": 3700}, [*range(17, 63, 5), 63], 3700),
])
def test_growth_gif_exports_selected_region_and_can_retry_after_cancel(
    city, tmp_path, monkeypatch, playback, stages_expected, duration_ms,
):
    path, session = city
    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    backend.document, backend.session, backend.source_file = session.document, session, str(path)
    output = io.StringIO()
    server = EngineServer(io.StringIO(), output, backend)
    backend.layer_visibility.update(building=True, road=True, railway=True)
    target = tmp_path / "growth.gif"
    request = {
        "format": "GIF", "context": "normal", "growthStage": 40, "documentEpoch": 0,
        "target": str(target), "output": {"size": 512},
        "region": {"bounds": [-140, -70, 140, 70], "source": "custom"},
    }
    if playback is not None:
        request["growthPlayback"] = playback
    stages = []

    def record_frame(job, **kwargs):
        stages.append(job["growthStage"])
        assert set(job["layers"]) <= GROWTH_LAYERS
        return run_render_task(job, **kwargs)

    monkeypatch.setattr("csmodernmap.gui_render_worker.run_render_task", record_frame)

    def events_for(request_id):
        deadline = time.monotonic() + 20
        while backend.busy and time.monotonic() < deadline:
            scheduler.pump()
            time.sleep(.01)
        scheduler.pump()
        assert not backend.busy
        events = map(json.loads, output.getvalue().splitlines())
        return [event for event in events if event.get("payload", {}).get("requestId") == request_id]

    try:
        assert server.dispatch("getExportProfile", {"context": "normal"})["formats"] == ["PNG", "HTML"]
        profile = server.dispatch("getExportProfile", {"context": "normal", "growthStage": 40})
        assert profile["formats"] == ["PNG", "GIF"]
        assert profile["formatCapabilities"]["GIF"]["defaultSize"] == 1024
        with pytest.raises(ValueError, match="unsupported export format"):
            server.dispatch("export", {key: value for key, value in request.items() if key != "growthStage"})
        with pytest.raises(ValueError, match="GIF size"):
            server.dispatch("export", {**request, "output": {"size": 4096}})
        for invalid, message in [
            ({"start": 60, "end": 60, "durationMs": 3000}, "start must be before end"),
            ({"start": 10, "end": 60, "durationMs": 550}, "duration"),
            ({"start": 10, "end": 101, "durationMs": 3000}, "between 0 and 100"),
        ]:
            with pytest.raises(ValueError, match=message):
                server.dispatch("export", {**request, "growthPlayback": invalid})

        target.write_bytes(b"previous export")
        assert server.dispatch("export", {**request, "requestId": "cancel"})["started"]
        assert server.dispatch("cancel", {"exportRequestId": "cancel"})["cancelRequested"]
        assert events_for("cancel")[-1]["event"] == "exportCancelled"
        assert target.read_bytes() == b"previous export"
        assert not list(tmp_path.glob(".csl-gif-*"))

        stages.clear()
        assert server.dispatch("export", {**request, "requestId": "retry"})["started"]
        events = events_for("retry")
        assert events[-1]["event"] == "exportDone"
        assert stages == [stages_expected[-1], *stages_expected[:-1]]
        percentages = [event["payload"]["percent"] for event in events if event["event"] == "progress"]
        assert percentages == sorted(percentages) and percentages[-1] == 90
        with Image.open(target) as gif:
            assert gif.format == "GIF" and gif.n_frames > 1 and gif.info["loop"] == 0
            assert sorted(gif.size) == [256, 512]
            first = gif.convert("RGB")
            assert sum(frame.info["duration"] for frame in ImageSequence.Iterator(gif)) == duration_ms
            assert ImageChops.difference(first, gif.convert("RGB")).getbbox()
        assert not list(tmp_path.glob(".csl-gif-*"))
    finally:
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.skipif(os.environ.get("CSL_PREVIEW_BROWSER_TEST") != "1", reason="opt-in Chromium WebGL integration")
def test_stage_change_keeps_zoom_and_viewport(city, modern_style, browser_page):
    _, session = city
    expose_map(browser_page)
    modern_style.data["buildings"]["border"] = "#ff00ff"
    viewer = Path(__file__).parents[2] / "dev/CSLModernMapRenderer/viewer/dist"
    server = PreviewSceneServer(viewer)
    camera = "() => [...__testMap.getCenter().toArray(), __testMap.getZoom(), __testMap.getBearing()]"
    try:
        server.replace_bundle(PreviewSceneCompiler.compile_full(session, modern_style, 1,
            visibility={"built_area": False, "road": True, "building": True, "railway": False}))
        load(browser_page, server, 1)
        overview = browser_page.evaluate(camera)
        browser_page.evaluate("""() => window.cslPreview.dispatch({type: 'setSelection', locate: true,
            worldBounds: [-133.434, -133.434, 133.434, 133.434]})""")
        assert browser_page.locator("#selection").is_visible()
        browser_page.evaluate("() => window.cslPreview.dispatch({type: 'clearSelection'})")
        frame = browser_page.evaluate(camera)
        assert frame[2] > overview[2]
        replay = server.growth_replay
        building_states = """() => __testMap.querySourceFeatures('buildings')
            .map(({id}) => __testMap.getFeatureState({source: 'buildings', id}).growthHidden)"""

        def building_outline_pixels(stage):
            image = screenshot(browser_page, f"growth-outline-{stage}")
            colors = image.getcolors(image.width * image.height)
            return sum(count for count, (r, g, b) in colors
                       if min(r, b) > 200 and min(r, b) - g > 25 and abs(r - b) < 25)

        job = replay.prepare(session)
        for _ in range(200):
            state = replay.status(job, server.base_url)
            if state["progress"] == 100:
                break
            time.sleep(.02)
        request = {"type": "prepareGrowth", "job": "test", "assets": state["assets"],
                   "growthLayers": sorted(GROWTH_LAYERS), "stage": 100}
        browser_page.evaluate("""() => {
            const loaded = __testMap.isSourceLoaded.bind(__testMap);
            __testMap.isSourceLoaded = id => !['labels', 'map-pois-displaced', 'railway'].includes(id) && loaded(id);
        }""")
        browser_page.evaluate("c => window.cslPreview.dispatch(c)", request)
        browser_page.wait_for_function("() => events.some(e => e.type === 'growthReady')")
        assert False in browser_page.evaluate(building_states)
        assert building_outline_pixels("start") > 0
        for stage in (0, 34, 99, 100):
            browser_page.evaluate("c => window.cslPreview.dispatch(c)",
                                  {"type": "seekGrowth", "job": "test", "stage": stage})
            browser_page.wait_for_function("s => events.some(e => e.type === 'growthPresented' && e.stage === s)", arg=stage)
            assert browser_page.evaluate(camera) == pytest.approx(frame)
            if stage == 0:
                states = browser_page.evaluate(building_states)
                assert states and all(state is True for state in states)
                assert building_outline_pixels(stage) == 0
            if stage == 100:
                assert False in browser_page.evaluate(building_states)
                assert building_outline_pixels(stage) > 0
        browser_page.evaluate("() => window.cslPreview.dispatch({type:'closeGrowth'})")
        downloads = "() => performance.getEntriesByType('resource').filter(e => new URL(e.name).pathname.includes('/growth/')).length"
        before = browser_page.evaluate(downloads)
        assert before > 0
        browser_page.evaluate("c => window.cslPreview.dispatch(c)", request)
        browser_page.wait_for_function("() => events.filter(e => e.type === 'growthReady').length === 2")
        assert browser_page.evaluate(downloads) == before
        assert not browser_page.evaluate("events.filter(e => ['renderError','growthError'].includes(e.type))")

        browser_page.evaluate("""() => {
            const loaded = __testMap.isSourceLoaded.bind(__testMap);
            const timeout = window.setTimeout.bind(window);
            window.restoreGrowthReadiness = () => {
                __testMap.isSourceLoaded = loaded;
                window.setTimeout = timeout;
            };
            __testMap.isSourceLoaded = id => id !== 'roads' && loaded(id);
            window.setTimeout = (callback, delay, ...args) =>
                timeout(callback, delay === 30000 ? 50 : delay, ...args);
        }""")
        browser_page.evaluate("() => window.cslPreview.dispatch({type:'seekGrowth', job:'test', stage:25})")
        browser_page.wait_for_function("() => events.some(e => e.type === 'growthError' && e.job === 'test')")
        assert not browser_page.evaluate("events.some(e => e.type === 'growthPresented' && e.stage === 25)")

        browser_page.evaluate("""async () => {
            restoreGrowthReadiness();
            await window.cslPreview.dispatch({type:'closeGrowth'});
        }""")
        assert False in browser_page.evaluate(building_states)
        browser_page.evaluate("c => window.cslPreview.dispatch(c)", request)
        browser_page.wait_for_function("() => events.filter(e => e.type === 'growthReady').length === 3")
        # Transit replaces replay geometry while previously requested tiles may still arrive.
        browser_page.evaluate("""async () => {
            const map = window.__testMap;
            const manager = map.style.tileManagers.buildings;
            const tiles = manager._inViewTiles.getAllTiles().filter(t => t.buckets?.buildings)
                .map(t => Object.assign(Object.create(t), {
                    buckets: {...t.buckets}, latestFeatureIndex: t.latestFeatureIndex, featureStateRevision: -1
                }));
            if (!tiles.length) throw Error('Missing replay tiles');
            const state = Object.assign(Object.create(manager._state), {state: structuredClone(manager._state.state)});
            await window.cslPreview.dispatch({type: 'setContextMode', mode: 'transit'});
            await map.once('idle');
            for (const tile of tiles) {
                state.initializeTileState(tile, map.style);
            }
            await window.cslPreview.dispatch({type: 'setLayerVisibility', layer: 'building', visible: false});
            await window.cslPreview.dispatch({type: 'setLayerVisibility', layer: 'building', visible: true});
            await window.cslPreview.dispatch({type: 'setContextMode', mode: 'map'});
        }""")
        browser_page.wait_for_function("() => __testMap.loaded() || events.some(e => e.type === 'renderError')")
        assert building_outline_pixels("restored") > 0
        assert not browser_page.evaluate("events.filter(e => e.type === 'renderError')")
    finally:
        server.close()
