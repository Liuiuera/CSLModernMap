"""Place policies passed to compatibility images and standalone HTML."""
import io
import json
import time
from pathlib import Path

from PIL import Image
import pytest

from csmodernmap import gui_render_worker
from csmodernmap.cmm import DocumentSession
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.winui_engine import EngineServer, LoopScheduler
from test_surface_model import _document


@pytest.fixture
def engine(tmp_path):
    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    server.scheduler = scheduler
    events = []
    server.event = lambda name, payload: events.append((name, payload))
    try:
        yield server, backend, scheduler, events
    finally:
        backend.close()
        server._preview_files.cleanup()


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
    backend.document = _document()
    backend.session = DocumentSession(backend.document)
    backend.source_file = str(tmp_path / "city.cmm.gz")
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
    backend.document = _document()
    backend.session = DocumentSession(backend.document)
    backend.source_file = str(tmp_path / "city.cmm.gz")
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
    backend.document = _document()
    backend.session = DocumentSession(backend.document)
    backend.source_file = str(tmp_path / "city.cmm.gz")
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
    backend.document = _document()
    backend.session = DocumentSession(backend.document)
    backend.source_file = str(tmp_path / "city.cmm.gz")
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
