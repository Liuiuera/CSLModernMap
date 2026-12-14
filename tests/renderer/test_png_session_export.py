import io
import logging
import threading

from PIL import Image
import pytest

from csmodernmap import gui_render_worker
from csmodernmap.cmm import DocumentSession
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.winui_engine import EngineServer, LoopScheduler
from test_surface_model import _document


def setup_engine(tmp_path):
    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    backend.document = _document()
    backend.session = DocumentSession(backend.document)
    backend.source_file = str(tmp_path / "city.cmm.gz")
    engine = EngineServer(io.StringIO(), io.StringIO(), backend)
    engine.scheduler = scheduler
    events = []
    engine.event = lambda name, payload: events.append((name, payload))
    return engine, events


def request(engine, target):
    return engine.dispatch("export", {"documentEpoch": engine._document_epoch,
        "requestId": "png-test", "context": "normal", "format": "PNG", "target": str(target)})


@pytest.mark.parametrize("stage", ["rendering", "encoding", "city", "error"])
def test_local_png_cancel_holds_busy_and_discards_output(tmp_path, monkeypatch, stage):
    engine, events = setup_engine(tmp_path)
    backend = engine.backend
    entered, release = threading.Event(), threading.Event()
    original = backend.session
    def render(job, *, session, progress, check_cancel):
        assert session is not original and session.document.nodes is original.document.nodes
        assert job["ui"]["accurate_intersections"] is True
        if stage != "encoding":
            entered.set()
            assert release.wait(10)
        if stage == "error":
            raise OSError("render failed")
        check_cancel()
        return {"image": Image.new("RGB", (32, 24)), "size": 32}
    monkeypatch.setattr(gui_render_worker, "run_render_task", render)
    original_export = __import__('csmodernmap.export', fromlist=['export_png']).export_png
    def encode(image, path):
        if stage == "encoding":
            entered.set()
            assert release.wait(10)
        return original_export(image, path)
    monkeypatch.setattr("csmodernmap.guir_backend.export_png", encode)
    target = tmp_path / "map.png"
    try:
        assert request(engine, target)["started"]
        assert entered.wait(5)
        if stage == "city":
            from pathlib import Path
            city = Path(__file__).parents[1] / "fixtures" / "tiny-city.cmm"
            assert engine.dispatch("openDocument", {"path": city})["started"]
            backend._open_thread.join(5)
            engine.scheduler.pump()
            assert backend.source_file == str(city)
        elif stage != "error":
            answer = engine.dispatch("cancel", {})
            assert answer["cancelRequested"] and not answer["cancelled"]
        assert backend.busy
        assert not request(engine, tmp_path / "second.png")["started"]
        release.set()
        thread = backend._local_render_thread
        thread.join(10)
        assert not thread.is_alive()
        engine.scheduler.pump()
        assert not backend.busy
        assert not target.exists()
        assert not list(tmp_path.glob(".csl-png-*"))
        assert any(name == ("error" if stage == "error" else "exportCancelled") for name, _ in events)
        assert not any(name == "exportDone" for name, _ in events)
    finally:
        release.set()
        backend.close()
        engine._preview_files.cleanup()


def test_session_png_export_can_be_repeated(tmp_path, monkeypatch):
    engine, events = setup_engine(tmp_path)
    backend = engine.backend
    def render(job, *, session, progress, check_cancel):
        assert session.document.nodes is backend.session.document.nodes
        return {"image": Image.new("RGB", (32, 24), "red"), "size": 32}
    monkeypatch.setattr(gui_render_worker, "run_render_task", render)
    try:
        for target in (tmp_path / "map.png", tmp_path / "again.png"):
            assert request(engine, target)["started"]
            thread = backend._local_render_thread
            thread.join(10)
            assert not thread.is_alive()
            engine.scheduler.pump()
            assert target.exists()
        assert [data["path"] for name, data in events if name == "exportDone"] == [
            str(tmp_path / "map.png"), str(tmp_path / "again.png")]
        assert not list(tmp_path.glob(".csl-png-*"))
    finally:
        backend.close()
        engine._preview_files.cleanup()


def test_cleanup_failure_does_not_break_cancel(tmp_path, monkeypatch, caplog):
    from csmodernmap import renderer as pipeline
    from style_fixtures import pixel_style

    monkeypatch.setattr(pipeline, "DISK_BACK_MIN_PIXELS", 0)
    monkeypatch.setattr(pipeline, "writable_dir", lambda: tmp_path)
    renderer = pipeline.Renderer(pixel_style({}), 64, 64)
    renderer.disk_backing = True
    renderer.tile_size = 32
    original_remove = pipeline.os.remove

    def denied(path, *args, **kwargs):
        if str(path).endswith(".bin"):
            raise PermissionError("locked")
        return original_remove(path, *args, **kwargs)

    def cancel():
        if renderer._disk_mm is not None:
            raise InterruptedError("cancelled")

    renderer.cancel_check = cancel
    monkeypatch.setattr(pipeline.os, "remove", denied)
    with caplog.at_level(logging.WARNING), pytest.raises(InterruptedError, match="cancelled"):
        renderer.render(_document())
    assert renderer._disk_mm is renderer._disk_path is None
    locked, = tmp_path.rglob("*.bin")
    assert str(locked) in caplog.text and "locked" in caplog.text
    original_remove(locked)


def test_tile_session_excludes_preview_caches_and_document_backlink():
    import pickle
    from csmodernmap.renderer import Renderer
    from style_fixtures import pixel_style
    from csmodernmap.preview_road_order import VERSION
    from csmodernmap.layers.road_layer import RoadLayer
    from csmodernmap.detail import resolve_detail_policy
    from test_png_export_labels import named_document
    session = DocumentSession(named_document("cs1"))
    session.document._session = session
    session.service_cache.put("preview_only", {}, lambda: None)
    renderer = Renderer(pixel_style({}), 64, 64)
    renderer._active_session = session
    session._prepare_style = renderer.style
    session._prepare_detail_policy = resolve_detail_policy(renderer.detail_mode, 1)
    layer = RoadLayer()
    layer.prepare(session, None)
    assert layer.order is session.road_order(accurate=True)
    restored, roads = pickle.loads(pickle.dumps((renderer._tile_session(), layer)))
    assert roads.order.pieces.keys() == layer.order.pieces.keys()
    assert restored.service_cache.get("preview_only", {}) is None
    assert not hasattr(restored.document, "_session")
    assert restored.service_cache.get("road_order", {"version": VERSION, "accurate": True}) is None


def test_auto_small_png_preserves_explicit_parallelism_and_memory_fallback(monkeypatch):
    from csmodernmap import renderer as pipeline
    from csmodernmap.renderer import Renderer
    from style_fixtures import pixel_style
    monkeypatch.setattr(pipeline.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(pipeline, "total_memory_gb", lambda: 32)
    renderer = Renderer(pixel_style({}), 4096, 4096)
    renderer.parallel_workers = 0
    assert renderer._resolve_parallel_workers() == 1
    renderer.parallel_workers = 4
    assert renderer._resolve_parallel_workers() == 4
    renderer.parallel_workers = 0
    renderer.tile_size = 1024
    assert renderer._resolve_parallel_workers() == 15
    large = Renderer(pixel_style({}), 8192, 8192)
    large.parallel_workers = 0
    assert large._resolve_parallel_workers() == 15
    small = Renderer(pixel_style({}), 64, 64)
    monkeypatch.setattr(pipeline, "SAFE_FULL_IMAGE_PEAK", 0)
    tiled = []
    def render_tiles(**kwargs):
        tiled.append(True)
        return Image.new("RGB", (64, 64))
    monkeypatch.setattr(small, "_render_tiled", render_tiles)
    small.render(_document(), aa_downsample=2)
    assert tiled == [True]


def test_transparent_late_pass_skips_blank_tiles(monkeypatch):
    from csmodernmap.layers.base import Layer
    from csmodernmap.renderer import Renderer
    from style_fixtures import pixel_style

    class Overlay(Layer):
        late = True

        def render(self, ctx, document):
            assert ctx.image.size == (37, 23)
            assert ctx.image.getbbox() is None
            ctx.draw.point((0, 0), fill="#123456")

    renderer = Renderer(pixel_style({}), 37, 23)
    renderer.transparent = True
    renderer.tile_size = 8
    renderer.add_layer(Overlay())
    monkeypatch.setattr(renderer, "_render_tiled", lambda **kwargs: pytest.fail("empty tile pass"))
    image = renderer.render(_document(), aa_downsample=2)
    assert image.mode == "RGBA"
    assert image.getpixel((0, 0)) == (18, 52, 86, 255)


def test_renderer_preserves_output_dimensions_and_parent_diagnostics():
    from csmodernmap.performance import PerformanceRecorder
    from csmodernmap.renderer import Renderer
    from style_fixtures import pixel_style

    renderer = Renderer(pixel_style({}), 79, 65)
    document = _document()
    # A former positional output size must never become a supersampling factor.
    with pytest.raises(TypeError):
        renderer.render(document, None, None, 2)
    with pytest.raises(TypeError):
        renderer.render(document, final_size=40)
    recorder = PerformanceRecorder()
    with recorder.span("export"):
        image = renderer.render(document, aa_downsample=2)
    assert image.size == (79, 65)
    assert {"render.total", "render.antialias_downsample"} <= recorder.spans.keys()


@pytest.mark.parametrize("workers", [1, 2])
def test_disk_canvas_matches_memory_and_releases_storage(tmp_path, monkeypatch, workers):
    from csmodernmap import renderer as pipeline
    from csmodernmap.layers.road_layer import RoadLayer
    from style_fixtures import pixel_style
    from test_png_export_labels import named_document

    monkeypatch.setattr(pipeline, "DISK_BACK_MIN_PIXELS", 0)
    monkeypatch.setattr(pipeline, "writable_dir", lambda: tmp_path)
    monkeypatch.setattr(pipeline, "PARALLEL_MIN_PIXELS", 0)
    renderer = pipeline.Renderer(pixel_style({}), 79, 65, detail_mode="detailed")
    renderer.tile_size = 32
    renderer.add_layer(RoadLayer())
    document = named_document("cs1")
    reference = renderer.render(document)
    assert len(reference.getcolors(10000)) > 1
    renderer.disk_backing = True
    renderer.parallel_workers = workers
    result = renderer.render(document)
    assert renderer.last_stats["disk_backing_active"]
    assert renderer.last_stats.get("parallel_workers", 1) == workers
    assert result.size == reference.size == (79, 65)
    assert result.tobytes() == reference.tobytes()
    assert renderer._disk_mm is None
    assert not list(tmp_path.rglob("*.bin"))


def test_label_layer_collects_street_chains_once(monkeypatch):
    from csmodernmap.labeling import road_paths
    from csmodernmap.layers.label_layer import LabelLayer
    from csmodernmap.renderer import Renderer
    from style_fixtures import pixel_style
    from test_png_export_labels import named_document

    calls = []
    original = road_paths.street_chains

    def chains(data):
        calls.append(data)
        return original(data)

    monkeypatch.setattr(road_paths, "street_chains", chains)
    renderer = Renderer(pixel_style({}), 512, 512, detail_mode="detailed")
    renderer.add_layer(LabelLayer(show_road_names=True))
    renderer.render(named_document("cs1"))
    assert len(calls) == 1
    assert renderer._render_shared["street_chains"]


def test_parallel_fallback_is_limited_to_custom_layers(monkeypatch):
    from csmodernmap import renderer as pipeline
    from csmodernmap.layers.base import Layer
    from style_fixtures import pixel_style

    monkeypatch.setattr(pipeline, "PARALLEL_MIN_PIXELS", 0)

    class LocalLayer(Layer):
        def render(self, ctx, document):
            ctx.image.paste("red", (0, 0, *ctx.image.size))

    renderer = pipeline.Renderer(pixel_style({}), 64, 64)
    renderer.tile_size = 32
    renderer.parallel_workers = 2
    renderer.add_layer(LocalLayer())
    image = renderer.render(_document())
    assert image.getpixel((0, 0)) == (255, 0, 0)
    assert "parallel_workers" not in renderer.last_stats

    renderer._layers = [Layer()]
    document = _document()
    document.extensions["bad"] = lambda: None
    with pytest.raises(AttributeError, match="local object"):
        renderer.render(document)
