"""Place policies passed to compatibility images and standalone HTML."""
import base64
import gzip
import re
from urllib.parse import urljoin
from urllib.request import Request, urlopen
import io
import json
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageOps
import pytest
import yaml

from csmodernmap import gui_render_worker
from csmodernmap.cmm import DocumentSession, load_document
from csmodernmap.ui_contracts import ContextMode
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.preview_server import poi_atlas
from csmodernmap.winui_engine import EngineServer, LoopScheduler


def test_incremental_poi_replacement_keeps_symbol_properties_in_tiles():
    viewer = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer/viewer"
    if not shutil.which("node") or not (viewer / "node_modules/@maplibre/geojson-vt").is_dir():
        pytest.skip("Viewer Node dependencies are required")
    script = """
import assert from 'node:assert/strict';
import {GeoJSONVT} from '@maplibre/geojson-vt';
import {syncPoiSource} from './src/poi-anchors.ts';

const options = {promoteId: 'featureId', updateable: true};
let index;
const source = {
  setData: data => { index = new GeoJSONVT(data, options); },
  updateData: diff => index.updateData(diff),
};
const before = {
  type: 'Feature', geometry: {type: 'Point', coordinates: [10, 10]},
  properties: {featureId: 'poi:test', minZoom: 8, visibleZooms: [10], iconImage: 'old', stationAnchor: true},
};
const after = {
  ...before, properties: {featureId: 'poi:test', minZoom: 8, visibleZooms: [10], iconImage: 'new'},
};
syncPoiSource(source, [before]);
assert.equal(index.getTile(0, 0, 0).features[0].tags.iconImage, 'old');
syncPoiSource(source, [after]);
assert.deepEqual(index.getTile(0, 0, 0).features.map(feature => feature.tags), [after.properties]);
syncPoiSource(source, []);
assert.equal(index.getTile(0, 0, 0)?.features.length ?? 0, 0);
"""
    result = subprocess.run(["node", "--input-type=module", "-"], input=script, cwd=viewer,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("appearance", ["light", "dark", "line"])
def test_preview_and_html_keep_original_icon_outline(appearance):
    directory, index = poi_atlas(appearance)
    library = directory.parents[1]
    if appearance != "light":
        library /= appearance
    with Image.open(directory / "poi-sprite.png") as atlas:
        for filename, entry in index.items():
            x, y = entry["x"], entry["y"]
            assert (entry["width"], entry["height"], entry["pixelRatio"]) == (48, 48, 2)
            tile = atlas.crop((x, y, x + 48, y + 48))
            with Image.open(library / filename) as source:
                icon = ImageOps.contain(source.convert("RGBA"), (44, 44), Image.Resampling.LANCZOS)
            # The artwork already includes its rim. A second halo clips the four sides.
            alpha = Image.new("L", tile.size)
            alpha.paste(icon.getchannel("A"), ((48 - icon.width) // 2, (48 - icon.height) // 2))
            assert ImageChops.difference(tile.getchannel("A"), alpha).getextrema()[1] <= 1, filename


@pytest.fixture
def engine(tmp_path):
    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    source = Path(__file__).parents[1] / "fixtures/tiny-city.cmm"
    backend.document = load_document(source)
    backend.session = DocumentSession(backend.document)
    backend.source_file = str(source)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    server.scheduler = scheduler
    events = []
    server.event = lambda name, payload: events.append((name, payload))
    try:
        yield server, backend, scheduler, events
    finally:
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.parametrize("appearance", [None, "light", "dark", "line"])
def test_icon_theme_is_explicit_on_export_and_preserves_the_icon(engine, tmp_path, appearance):
    from csmodernmap.poi_color import POIColorResolver

    server, backend, *_ = engine
    data = backend.current_style_data()
    data["name"] = "Icon theme"
    icons = data["poi_icons"]
    if appearance is None:
        icons.pop("appearance")
    else:
        icons["appearance"] = appearance
    original = yaml.safe_dump(data).encode("utf-8")
    source = tmp_path / "original.yaml"
    source.write_bytes(original)

    draft = server.dispatch("importThemeDraft", {"path": str(source)})
    field = draft["fields"]["poi_icons.appearance"]
    assert field["label"] == "图标主题"
    assert [option["value"] for option in field["choices"]] == ["light", "dark", "line"]
    expected = appearance or "light"
    assert draft["data"]["poi_icons"]["appearance"] == expected

    exported = tmp_path / "exported.yaml"
    server.dispatch("exportThemeDraft", {"path": str(exported), "data": draft["data"]})
    written = yaml.safe_load(exported.read_bytes())
    assert written["poi_icons"]["appearance"] == expected
    restored = server.dispatch("importThemeDraft", {"path": str(exported)})
    assert restored["data"]["poi_icons"]["appearance"] == expected
    assert source.read_bytes() == original

    before = POIColorResolver(icons).icon_map.render_icon("mi-hospital.png")
    after = POIColorResolver(restored["data"]["poi_icons"]).icon_map.render_icon("mi-hospital.png")
    assert before.size == after.size
    assert before.tobytes() == after.tobytes()


def test_switching_map_theme_reloads_the_preview_icon_atlas(engine):
    server, backend, scheduler, events = engine
    backend.document.buildings[0].category_id = "Assets.NAME[Hospital01]"
    server.dispatch("startPreview", {})
    server.dispatch("setPreviewEnabled", {"enabled": True})

    for theme, appearance in (("modern", "light"), ("urban_white", "line"),
                              ("modern_dark", "dark"), ("modern", "light")):
        events.clear()
        selected = server.dispatch("setTheme", {"theme": theme})
        assert selected["snapshot"]["theme"] == theme
        assert server.dispatch("refreshPreview", {})["started"]

        deadline = time.monotonic() + 10
        complete = None
        while complete is None and time.monotonic() < deadline:
            scheduler.pump()
            errors = [payload for name, payload in events if name == "error"]
            assert not errors
            complete = next((payload for name, payload in events
                             if name == "sceneReady" and payload["completion"] == "complete"), None)
            if complete is None:
                time.sleep(0.01)
        assert complete is not None, f"Preview did not complete for {theme}"

        manifest_url = complete["manifestUrl"]
        with urlopen(manifest_url, timeout=4) as response:
            scene = json.load(response)
        assert "pois" in scene["sources"]
        atlas = scene["poiAtlas"]
        assert atlas["appearance"] == appearance
        with urlopen(urljoin(manifest_url, atlas["image"]), timeout=4) as response:
            assert response.read() == (poi_atlas(appearance)[0] / "poi-sprite.png").read_bytes()


def test_search_centerline_survives_html_crop_without_navigation(engine, modern_style):
    from csmodernmap.cmm.model import Polygon
    from csmodernmap.preview_scene import PreviewSceneCompiler, world_to_geo
    from csmodernmap.web_export_v2 import payload_from_preview_bundle

    doc = engine[1].document
    doc.network(10).footprint = Polygon(((-120, -10), (120, -10), (120, 10), (-120, 10)))
    bundle = PreviewSceneCompiler.compile_full(DocumentSession(doc), modern_style, 1)
    try:
        payload = payload_from_preview_bundle(bundle, region=(-60, -50, 60, 50), navigation_enabled=False)
        sources = payload["embedded"]["sources"]
        assert "navigation.json" not in sources
        roads = sources["roads.geojson"]["features"]
        line = next(f["searchLine"] for f in roads if f["properties"]["geometryRole"] == "road-surface")
        assert line["type"] == "LineString"
        assert list(map(list, line["coordinates"])) == [world_to_geo(-60, 0), world_to_geo(60, 0)]
    finally:
        bundle.close()


def test_legacy_font_paths_stay_out_of_shared_maps(engine, modern_style):
    from csmodernmap.preview_scene import PreviewSceneCompiler
    from csmodernmap.web_export_v2 import payload_from_preview_bundle

    labels = modern_style.data["labels"]
    labels["font"] = "/home/old-user/fonts/City.ttf"
    labels["road"]["font"] = r"C:\Users\old-user\City.ttc"
    labels["district"]["font"] = "Arial"
    bundle = PreviewSceneCompiler.compile_full(engine[1].session, modern_style, 1)
    try:
        payload = payload_from_preview_bundle(bundle)
        shared = json.dumps(payload)
        assert "old-user" not in shared and "data:font/" not in shared
        assert payload["manifest"]["theme"]["label"]["fonts"]["district"] == "Arial"
    finally:
        bundle.close()


def test_area_coverage_field(engine):
    server, backend, *_ = engine
    key = "building.area_coverage"
    initial = server.snapshot()
    assert initial["fields"][key] == "standard"
    choices = server.dispatch("getThemeDraft", {})["fields"]["buildings.area_coverage"]["choices"]
    assert [choice["value"] for choice in choices] == ["low", "standard", "high"]
    server.dispatch("setField", {"key": key, "value": "high"})
    assert backend.current_style_data()["buildings"]["area_coverage"] == "high"
    assert server.snapshot()["fields"]["forest.coverage"] == initial["fields"]["forest.coverage"]
    with pytest.raises(ValueError, match="buildings.area_coverage"):
        server.dispatch("setField", {"key": key, "value": "invalid"})


def test_forest_coverage_and_layer_visibility(engine):
    from csmodernmap.services.forest import THRESHOLDS

    server, backend, *_ = engine
    initial = server.snapshot()
    assert initial["fields"]["forest.coverage"] == "standard"
    assert "forest" in backend._enabled_layers()
    draft = server.dispatch("getThemeDraft", {})
    choices = draft["fields"]["forest.coverage"]["choices"]
    assert [choice["value"] for choice in choices] == list(THRESHOLDS)
    server.dispatch("setField", {"key": "forest.coverage", "value": "high"})
    assert backend.theme_stem != initial["theme"]
    for visible in (False, True):
        server.dispatch("setLayerVisibility", {"key": "forest", "enabled": visible})
        assert ("forest" in backend._enabled_layers()) == visible
        assert server.snapshot()["fields"]["forest.coverage"] == "high"
    with pytest.raises(ValueError, match="forest.coverage"):
        server.dispatch("setField", {"key": "forest.coverage", "value": "invalid"})
    assert backend.current_style_data()["forest"]["coverage"] == "high"


def test_missing_file_clears_document_and_rejects_previous_edits(engine, tmp_path):
    server, backend, scheduler, events = engine
    assert server.dispatch("openDocument", {"path": str(tmp_path / "missing.cmm")})["started"]
    backend._open_thread.join(5)
    scheduler.pump()
    failure, = [payload for name, payload in events if name == "documentOpenFailed"]
    assert failure["operation"] == "open" and failure["category"] == "missing_file"
    assert failure["documentEpoch"] == 1 and not backend.has_document
    with pytest.raises(RuntimeError):
        server.dispatch("setOutputOption", {"documentEpoch": 0, "key": "rotationDelta", "value": 90})


def _set_opposite_overlap_policies(server):
    for side, normal, transit in (("preview", False, True), ("png", True, False)):
        for view, avoid in (("normal", normal), ("transit", transit)):
            server.dispatch("setPoiPolicy", {"documentEpoch": 0, "side": side, "view": view,
                "changes": {"overlap_avoidance": avoid}})


def _assert_html_preview_policies(path, *, paired=False):
    from tools.dualbay.export_html import read_export_html

    html = path.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    payload = read_export_html(html)
    assert set(payload) == ({"manifest", "embedded", "pairedTheme"} if paired else {"manifest", "embedded"})
    for entry in [payload, payload["pairedTheme"]] if paired else [payload]:
        poi = entry["manifest"]["theme"]["poi"]
        assert poi["overlapAvoidance"] is False
        assert poi["transitOverlapAvoidance"] is True


@pytest.mark.parametrize("context", ["normal", "transit"])
@pytest.mark.parametrize("quality", ["standard", "smooth", "fine"])
def test_html_exports_without_preview_server_or_bundle(engine, tmp_path, context, quality):
    server, backend, scheduler, events = engine
    _set_opposite_overlap_policies(server)
    target = tmp_path / "map.html"
    assert server.dispatch("export", {"documentEpoch": 0, "requestId": "html-no-viewer",
        "context": context, "format": "HTML", "target": str(target),
        "output": {"htmlQuality": quality}})["started"]
    assert not backend.local_render_active
    backend._file_job.thread.join(15)
    scheduler.pump()
    assert not backend._preview_server._server
    assert getattr(backend, "_preview_bundle", None) is None
    _assert_html_preview_policies(target, paired=True)
    _assert_mobile_tiles(target, quality=quality)
    assert not backend.busy
    assert any(name == "exportDone" for name, _ in events)


@pytest.mark.parametrize("cancel", [False, True])
def test_html_delivery_preserves_road_warning_and_honors_late_cancel(engine, tmp_path, monkeypatch, cancel):
    from csmodernmap import web_export_v2
    from csmodernmap.preview_road_order import road_warning

    server, backend, scheduler, events = engine
    target = tmp_path / "map.html"
    target.write_bytes(b"previous")
    report = {"flatGroups": 1}

    def write(scene, city, path, **kwargs):
        scene.manifest["roadOrder"] = report
        Path(path).write_bytes(b"new")

    monkeypatch.setattr(web_export_v2, "export_preview_bundle", write)
    assert server.dispatch("export", {"documentEpoch": 0, "requestId": "delivery",
        "context": "normal", "format": "HTML", "target": str(target)})["started"]
    task = backend._file_job
    task.thread.join(15)
    assert task.output.read_bytes() == b"new" and target.read_bytes() == b"previous"
    if cancel:
        assert server.dispatch("cancel", {"exportRequestId": "delivery"})["cancelRequested"]
    scheduler.pump()
    terminal = [(n, p) for n, p in events if n in {"exportDone", "exportCancelled", "error"}]
    assert len(terminal) == 1 and terminal[0][1]["requestId"] == "delivery"
    if cancel:
        assert terminal[0][0] == "exportCancelled" and target.read_bytes() == b"previous"
    else:
        assert terminal[0][0] == "exportDone" and target.read_bytes() == b"new"
        assert road_warning(report) in terminal[0][1]["warnings"]
    assert not backend.busy and not task.output.parent.exists()


@pytest.mark.parametrize("context,phone", [("normal", False), ("transit", False), ("normal", True)])
def test_browser_preview_generates_snapshot_without_changing_export_directory(engine, context, phone):
    server, backend, scheduler, events = engine
    _set_opposite_overlap_policies(server)
    original = backend.output_dir
    if phone:
        server.dispatch("openPhoneShare", {"documentEpoch": 0, "address": "127.0.0.1"})
    try:
        assert server.dispatch("openBrowserPreview", {
            "documentEpoch": 0, "requestId": "browser", "context": context})["started"]
        assert not backend.local_render_active
        backend._file_job.thread.join(15)
        scheduler.pump()
    finally:
        if phone:
            server.dispatch("stopPhoneShare", {"documentEpoch": 0})
    completed = [p for n, p in events if n == "exportDone" and p["requestId"] == "browser"]
    assert len(completed) == 1, events
    html = Path(completed[0]["path"])
    assert html.parent == Path(server._preview_files.name)
    _assert_html_preview_policies(html, paired=phone)
    _assert_mobile_tiles(html, phone)
    assert backend.output_dir == original
    assert backend._preview_server._server is None


def _assert_mobile_tiles(path, phone=False, *, quality=None):
    import mapbox_vector_tile
    from tools.dualbay.export_html import read_export_html

    html = path.read_text("utf-8")
    manifest = read_export_html(html)["manifest"]
    assert manifest["htmlQuality"] == (quality or ("smooth" if phone else "standard"))
    chunks = [base64.b64decode(data) for data in re.findall(r'data-cmm-chunk="tile:[0-9]+">([^<]+)', html)]
    road_zooms = set()
    for key, (index, offset, size) in manifest["vectorTiles"]["blocks"].items():
        tile = gzip.decompress(chunks[index][offset:offset + size])
        if mapbox_vector_tile.decode(tile).get("roads", {}).get("features"):
            road_zooms.add(int(key.split("/")[0]))
    assert min(road_zooms) < 16 <= max(road_zooms)


def test_phone_from_export_result_keeps_desktop_file(engine, tmp_path):
    server, backend, scheduler, events = engine
    target = tmp_path / "desktop.html"
    assert server.dispatch("export", {"documentEpoch": 0, "requestId": "desktop",
        "context": "transit", "format": "HTML", "target": str(target)})["started"]
    backend._file_job.thread.join(15)
    scheduler.pump()
    original = target.read_bytes()
    _assert_mobile_tiles(target, False)
    welcome = server.dispatch("openPhoneShare", {"documentEpoch": 0, "address": "127.0.0.1"})
    try:
        assert server.dispatch("openBrowserPreview", {"documentEpoch": 0, "requestId": "mobile",
            "context": "normal", "sourcePath": str(target)})["started"]
        backend._file_job.thread.join(15)
        scheduler.pump()
        result, = [p for n, p in events if n == "exportDone" and p["requestId"] == "mobile"]
        assert result["context"] == "transit"
        _assert_mobile_tiles(Path(result["path"]), True)
        state = server.dispatch("startPhoneShare", {"documentEpoch": 0, "path": result["path"]})
        assert len(state["code"]) == 6
        origin = welcome["url"].removesuffix("/install")
        with urlopen(Request(origin + "/map", method="POST", headers={"Origin": origin}), timeout=5) as response:
            assert response.read() == Path(result["path"]).read_bytes()
        assert target.read_bytes() == original
    finally:
        server.dispatch("stopPhoneShare", {"documentEpoch": 0})


@pytest.mark.parametrize("context,worker", [("normal", "run_render_task"), ("transit", "run_transit_task")])
def test_compatibility_image_uses_preview_policy(engine, monkeypatch, tmp_path, context, worker):
    server, backend, scheduler, events = engine
    saved = server.dispatch("setPoiPolicy", {"documentEpoch": 0, "side": "preview", "view": context,
                                             "changes": {"density_tier": "very_dense"}})["profile"]
    jobs = []

    def render(job, **kwargs):
        jobs.append(job)
        return {"image": Image.new("RGB", (32, 32), "red")}

    monkeypatch.setattr(gui_render_worker, worker, render)
    request_id = "compatibility-image"
    events.clear()
    assert server.dispatch("renderCompatibilityPreview", {
        "documentEpoch": 0, "requestId": request_id, "context": context})["started"]
    deadline = time.monotonic() + 10
    while not events and time.monotonic() < deadline:
        scheduler.pump()
        if not events:
            time.sleep(0.01)
    assert any(name == "compatibilityPreviewReady" for name, _ in events), events
    assert len(jobs) == 1
    assert jobs[0]["poi_profile"] == saved
    assert jobs[0]["ui"]["poi_profile"] == {**saved, "view": context, "target": "preview"}
    path = server._compatibility_files[request_id]
    assert server.dispatch("releaseCompatibilityPreview", {"requestId": request_id})["released"]
    assert not path.exists()


@pytest.mark.parametrize('value', [{'viewport': [1280, 720], 'radius': 4}, None, {}])
def test_viewport_measurements_are_rejected_at_export_boundary(engine, value):
    server = engine[0]
    with pytest.raises(ValueError, match='retired'):
        server._capture_output_snapshot(ContextMode.TRANSIT, 'PNG', {'previewSizing': value})
    assert 'transport.fit_preview' not in server.snapshot()['fields']


def test_export_captures_explicit_scale_without_browser_measurements(engine):
    request = {'output': {'size': 8192, 'elementScale': .75}}
    job, _, _ = engine[0]._capture_output_snapshot(ContextMode.TRANSIT, 'PNG', request)
    request['output']['elementScale'] = 3
    assert job['ui']['elementScale'] == .75
    assert 'preview_sizing' not in job['ui']
    assert 'station_size' not in job['opts']


def test_outline_style_uses_the_same_icon_in_preview_and_html(engine):
    from csmodernmap.building_catalog import BuildingCatalog
    from csmodernmap.preview_scene import PreviewSceneCompiler
    from csmodernmap.web_export_v2 import payload_from_preview_bundle

    server, backend, *_ = engine
    backend.document.buildings[0].category_id = "Assets.NAME[Hospital01]"
    server.dispatch("setField", {"key": "poi.set", "value": "line"})
    snapshot = server.snapshot()
    assert snapshot["fields"]["poi.set"] == "line"
    assert {"value": "line", "label": "线条"} in snapshot["fieldSchema"]["poi.set"]["choices"]
    style = backend.current_style_data()
    filename = "mi-hospital.png"
    [building] = BuildingCatalog(backend.document).rows(style)
    assert building["iconPath"].endswith(f"/cn_icons/line/{filename}")

    bundle = PreviewSceneCompiler.compile_full(DocumentSession(backend.document), style, 1)
    try:
        atlas = bundle.manifest["poiAtlas"]
        assert atlas["appearance"] == "line"
        backend._preview_server.start()
        image_url = backend._preview_server.base_url + "/" + atlas["image"].removeprefix("../../")
        with urlopen(image_url, timeout=5) as response:
            preview_png = response.read()

        embedded = payload_from_preview_bundle(bundle)["embedded"]
        assert filename in embedded["poiAtlasIndex"]["poi-sprite.json"]
        _, data = embedded["images"]["poi-sprite.png"].split(",", 1)
        assert base64.b64decode(data) == preview_png == (poi_atlas("line")[0] / "poi-sprite.png").read_bytes()
    finally:
        bundle.close()


@pytest.mark.parametrize("phase", ["base", "complete"])
def test_draft_suspends_only_unfinished_preview_work(engine, phase):
    _, backend, scheduler, _ = engine
    backend.start_preview_server()
    backend.preview_enabled = True
    published = []

    def scene_ready(bundle, _url):
        completion = bundle.manifest.get("completion", "complete")
        published.append(completion)
        if completion == phase:
            # Starting an artwork job synchronously suspends the map compiler.
            backend.suspend_preview_compile()

    assert backend.compile_preview_scene({"scene_ready": scene_ready})
    backend._preview_compile_thread.join(10)
    scheduler.pump()
    assert published == (["base"] if phase == "base" else ["base", "complete"])
    assert (backend._pending_preview is not None) == (phase == "base")
