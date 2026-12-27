"""Place policies passed to compatibility images and standalone HTML."""
import io
import json
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageOps
import pytest

from csmodernmap import gui_render_worker
from csmodernmap.cmm import DocumentSession, load_document
from csmodernmap.ui_contracts import ContextMode
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.preview_server import poi_atlas
from csmodernmap.winui_engine import EngineServer, LoopScheduler


@pytest.mark.parametrize("appearance", ["light", "dark"])
def test_preview_and_html_keep_original_icon_outline(appearance):
    directory, index = poi_atlas(appearance)
    library = directory.parents[1]
    if appearance == "dark":
        library /= "dark"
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


def _assert_html_preview_policies(path):
    html = path.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    payload, _ = json.JSONDecoder().raw_decode(html.split("<script>window.__CSL_SCENE__=", 1)[1])
    assert set(payload) == {"manifest", "embedded"}
    poi = payload["manifest"]["theme"]["poi"]
    assert poi["overlapAvoidance"] is False
    assert poi["transitOverlapAvoidance"] is True


@pytest.mark.parametrize("context", ["normal", "transit"])
def test_html_exports_without_preview_server_or_bundle(engine, tmp_path, context):
    server, backend, scheduler, events = engine
    _set_opposite_overlap_policies(server)
    target = tmp_path / "map.html"
    assert server.dispatch("export", {"documentEpoch": 0, "requestId": "html-no-viewer",
        "context": context, "format": "HTML", "target": str(target)})["started"]
    assert not backend.local_render_active
    backend._file_job.thread.join(15)
    scheduler.pump()
    assert not backend._preview_server._server
    assert getattr(backend, "_preview_bundle", None) is None
    _assert_html_preview_policies(target)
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


@pytest.mark.parametrize("context", ["normal", "transit"])
def test_browser_preview_generates_snapshot_without_changing_export_directory(engine, tmp_path, context):
    server, backend, scheduler, events = engine
    _set_opposite_overlap_policies(server)
    original = backend.output_dir
    assert server.dispatch("openBrowserPreview", {
        "documentEpoch": 0, "requestId": "browser", "context": context})["started"]
    assert not backend.local_render_active
    backend._file_job.thread.join(15)
    scheduler.pump()
    completed = [p for n, p in events if n == "exportDone" and p["requestId"] == "browser"]
    assert len(completed) == 1, events
    html = Path(completed[0]["path"])
    assert html.parent == Path(server._preview_files.name)
    _assert_html_preview_policies(html)
    assert backend.output_dir == original
    assert backend._preview_server._server is None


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
