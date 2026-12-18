"""Contract checks for the WinUI process boundary."""

from __future__ import annotations

import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

from csmodernmap import i18n
from csmodernmap.winui_engine import EngineServer, sanitize_theme_data
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.ui_contracts import ContextMode
from style_fixtures import pixel_style


class _Backend:
    def __init__(self) -> None:
        self.closed = False

    def start_preview_server(self) -> str:
        return "http://127.0.0.1:12345/"

    def close(self) -> None:
        self.closed = True


def test_open_announces_epoch_before_synchronous_load_failure(tmp_path):
    from csmodernmap.task_error import TaskFailure, capture_error
    backend = _guir_backend(tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    events = []
    server.event = lambda name, payload: events.append((name, payload))
    def fail_open(path, callbacks, *, on_read_error):
        diagnostic = capture_error(ValueError("catalog failed"), stage="openDocument")
        diagnostic["operation"] = "open"
        on_read_error(TaskFailure(diagnostic))
        return True
    backend.open_file = fail_open
    try:
        for epoch in (1, 2):
            events.clear()
            assert server.dispatch("openDocument", {"path": "city.cmm"})["started"]
            assert events[0] == ("documentOpening", {"documentEpoch": epoch})
            error = next(payload for name, payload in events if name == "documentOpenFailed")
            assert error["documentEpoch"] == epoch
            assert error["operation"] == "open"
    finally:
        backend.close()
        server._preview_files.cleanup()


def _guir_backend(settings_dir):
    scheduler = SimpleNamespace(call_soon=lambda *_: 1, call_later=lambda *_args: 1,
                                cancel=lambda *_args: None)
    return GuirBackend(scheduler, settings_dir=settings_dir)


@pytest.mark.parametrize("game,span,heights,available", [
    ("cs2", 57344, True, True), ("cs2", 14336, True, False),
    ("cs2", 57344, False, False), ("cs1", 57344, True, False),
])
def test_outside_terrain_preview(tmp_path, game, span, heights, available):
    import numpy as np

    from csmodernmap.cmm.model import Grid, Terrain, Vec2
    from csmodernmap.map_extent import document_city_bounds
    backend = _guir_backend(tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    backend.document = SimpleNamespace(metadata=SimpleNamespace(origin=SimpleNamespace(game=game)),
                                       buildings=(), networks=())
    try:
        origin = Vec2(-span / 2, -span / 2)
        grid = Grid(16, 16, origin, span / 16)
        if heights:
            grid.values = np.zeros((16, 16), dtype=np.float32)
        backend.document.terrain = Terrain(height=grid, origin=origin, cell=grid.cell, rows=16, cols=16)
        city = document_city_bounds(backend.document)
        assert backend.can_preview_outside_terrain() == available
        assert backend._preview_source_options()["bounds"] == city
        params = {"documentEpoch": server._document_epoch, "enabled": True}
        if not available:
            with pytest.raises(ValueError):
                server.dispatch("setPreviewOutsideTerrain", params)
            return
        with pytest.raises(RuntimeError):
            server.dispatch("setPreviewOutsideTerrain", {**params, "documentEpoch": -1})
        with pytest.raises(ValueError):
            server.dispatch("setPreviewOutsideTerrain", {**params, "enabled": "false"})
        server.dispatch("setPreviewOutsideTerrain", params)
        assert backend._preview_source_options()["bounds"] == backend.world_rect()
        for fmt in ("PNG", "HTML"):
            job, _, _ = server.output_settings.capture(ContextMode.NORMAL, fmt, {})
            assert job["region"] == city
            outside = {"region": {"bounds": backend.world_rect(), "source": "custom"}}
            job, _, _ = server.output_settings.capture(ContextMode.NORMAL, fmt, outside)
            assert job["region"] == backend.world_rect()
        server.dispatch("setPreviewOutsideTerrain", {**params, "enabled": False})
        assert backend._preview_source_options()["bounds"] == city
    finally:
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.parametrize("game", ["cs1", "cs2"])
def test_snapshot_identifies_loaded_game_for_facility_selection(tmp_path, game):
    from csmodernmap.cmm import MapDocument

    backend = _guir_backend(tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        assert server.snapshot()["sourceGame"] == ""
        backend.document = MapDocument.from_dict({"metadata": {"origin": {"game": "cs1"}}})
        backend.document.metadata.origin.game = game
        snapshot = server.snapshot()
        assert snapshot["hasDocument"] is True
        assert snapshot["sourceGame"] == game
        backend.document = None
        assert server.snapshot()["sourceGame"] == ""
    finally:
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.parametrize("cancelled", [False, True])
def test_file_worker_failure_or_cancel_releases_busy_without_publishing(tmp_path, monkeypatch, cancelled):
    from csmodernmap import gui_render_worker
    from csmodernmap.cmm import DocumentSession
    from csmodernmap.winui_engine import LoopScheduler
    from preview_fixtures import facility_document

    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    backend.session = DocumentSession(facility_document())
    events = []
    backend._callbacks = {"busy": lambda value: events.append(("busy", value))}
    entered, release = threading.Event(), threading.Event()

    def worker(job, *, check_cancel, **kwargs):
        entered.set()
        assert release.wait(5)
        check_cancel()
        raise OSError("image worker failed")

    monkeypatch.setattr(gui_render_worker, "run_render_task", worker)
    target = tmp_path / "map.png"
    target.write_bytes(b"original")
    try:
        assert backend._submit_image_file_job({}, target, {
            "error": lambda error: events.append(("error", str(error))),
            "cancelled": lambda: events.append(("cancelled", True)),
        })
        assert entered.wait(5)
        thread = backend._local_render_thread
        if cancelled:
            backend.cancel()
            assert backend._file_job.stop.is_set() and thread.is_alive()
        release.set()
        thread.join(5)
        assert not thread.is_alive()
        scheduler.pump()
        assert events == [("busy", True),
                          ("cancelled", True) if cancelled else ("error", "image worker failed"),
                          ("busy", False)]
        assert not backend.busy and backend._file_job is None
        assert target.read_bytes() == b"original"
    finally:
        release.set()
        backend.close()


def test_in_process_metro_cancel_suppresses_stale_result(monkeypatch, tmp_path):
    from csmodernmap import rmp_generation
    from csmodernmap.winui_engine import LoopScheduler

    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    backend.source_file = "city.cmm.gz"
    backend.document = object()
    completed = []
    backend._callbacks = {"rmp_done": lambda: completed.append(backend.last_rmp_snapshot)}

    entered = threading.Event()

    def render(document, options, *, session, progress, cancelled):
        assert document is backend.document
        entered.set()
        deadline = time.monotonic() + 3
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert cancelled()
        progress(0.5, "stopped")

    monkeypatch.setattr(rmp_generation, "generate_rmp", render)
    try:
        assert backend.generate_rmp_in_engine({"opts": {}})
        assert backend.busy
        assert entered.wait(2)
        pending = backend._rmp_future
        backend.cancel()
        pending.result(timeout=4)
        scheduler.pump()
        assert not backend.busy
        assert not backend.local_render_active
        assert completed == []
    finally:
        backend.close()


def test_rmp_cancel_allows_immediate_retry_with_new_transit_type(monkeypatch, tmp_path):
    from csmodernmap import rmp_generation
    from csmodernmap.cmm import DocumentSession, load_document
    from csmodernmap.winui_engine import LoopScheduler

    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    source = Path(__file__).parent / "fixtures/basan_rings.mmap"
    backend.source_file = str(source)
    backend.document = load_document(source)
    backend.session = DocumentSession(backend.document)
    backend.update_transit_options(True, {**backend.transit_options(True), "types": ["Metro"]})
    output = io.StringIO()
    server = EngineServer(io.StringIO(), output, backend)
    entered, release, retried = threading.Event(), threading.Event(), threading.Event()
    generate = rmp_generation.generate_rmp

    def render(document, options, *, session=None, progress, cancelled):
        if options["types"] == ["Metro"]:
            entered.set()
            assert release.wait(5)
            assert cancelled()
            progress(0.5, "stale progress")
            return {"diagnostics": {}, "stations": []}
        assert options["types"] == ["Train"]
        retried.set()
        return generate(document, options, session=session, progress=progress, cancelled=cancelled)

    monkeypatch.setattr(rmp_generation, "generate_rmp", render)
    try:
        assert server.dispatch("prepareRmpProject", {"requestId": "metro"})["started"]
        assert entered.wait(5)
        assert server.dispatch("cancel", {}) == {"cancelled": True}
        assert not backend.busy
        server.dispatch("setTransitType", {"metro": True, "key": "Metro", "enabled": False})
        assert server.dispatch("setTransitType", {"metro": True, "key": "Train", "enabled": True}) == {"types": ["Train"]}
        assert server.dispatch("prepareRmpProject", {"requestId": "train"})["started"]
        assert backend.busy and not retried.is_set()
        with pytest.raises(ValueError, match="当前正在生成地图"):
            server.dispatch("prepareRmpProject", {"requestId": "duplicate"})
        scheduler.pump()
        release.set()
        deadline = time.monotonic() + 5
        while backend.busy and time.monotonic() < deadline:
            scheduler.pump()
            time.sleep(0.01)
        scheduler.pump()
        assert retried.is_set() and not backend.busy and not backend.local_render_active
        frames = [json.loads(line) for line in output.getvalue().splitlines()]
        terminal = [f for f in frames if f["event"] in {"rmpProjectReady", "rmpProjectError"}]
        assert [(f["event"], f["payload"]["requestId"]) for f in terminal] == [
            ("rmpProjectError", "metro"), ("rmpProjectReady", "train")]
        assert not any(f["payload"].get("message") == "stale progress" for f in frames)
        assert [f["payload"]["value"] for f in frames if f["event"] == "busy"] == [True, False, True, False]
        lines = terminal[-1]["payload"]["draft"]["project"]["cmmDraft"]["lines"]
        train_ids = {line.id for line in backend.document.transit_lines if line.kind == "TRAIN"}
        assert lines and {line["source_line_id"] for line in lines} <= train_ids
    finally:
        release.set()
        backend.close()
        server._preview_files.cleanup()


def test_png_export_rejects_metro_even_with_render_snapshot():
    backend = GuirBackend.__new__(GuirBackend)
    request = SimpleNamespace(context="metro", render_snapshot={"file": "city"})
    with pytest.raises(ValueError):
        backend.render_png_export(request)
    with pytest.raises(ValueError):
        backend.capture_png_export_job("metro")


@pytest.mark.skipif(not os.environ.get("CSLMM_METRO_TEST_SAVE"), reason="real city not configured")
def test_real_city_metro_request_completes(tmp_path):
    from csmodernmap.cmm import DocumentSession, load_document
    from csmodernmap.winui_engine import LoopScheduler

    original = Path(os.environ["CSLMM_METRO_TEST_SAVE"])
    save = tmp_path / original.name
    save.write_bytes(original.read_bytes())
    output = io.StringIO()
    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    server = EngineServer(io.StringIO(), output, backend)
    server.scheduler = scheduler
    try:
        server.backend.document = load_document(str(save), validate=False)
        server.backend.session = DocumentSession(document=server.backend.document)
        server.backend.source_file = str(save)
        assert server.dispatch("prepareRmpProject", {"requestId": "real-city"})["started"]
        deadline = time.monotonic() + 90
        started_at = time.monotonic()
        last_progress = -1
        while time.monotonic() < deadline:
            server.scheduler.pump()
            frames = [json.loads(line) for line in output.getvalue().splitlines()]
            if os.environ.get("CSLMM_METRO_TRACE"):
                for frame in frames:
                    if frame.get("event") == "progress":
                        percent = int(frame["payload"]["percent"])
                        if percent // 10 > last_progress:
                            last_progress = percent // 10
                            print(f"{time.monotonic() - started_at:.1f}s {percent}% "
                                  f"{frame['payload']['message']}", flush=True)
            terminal = [frame for frame in frames if frame.get("event") in {"rmpProjectReady", "rmpProjectError", "error"}]
            if terminal:
                assert terminal[-1]["event"] == "rmpProjectReady", terminal[-1]
                assert terminal[-1]["payload"]["draft"]["project"]["cmmDraft"]["stations"]
                break
            time.sleep(0.05)
        else:
            pytest.fail("metro render did not reach a terminal event")
    finally:
        server.backend.close()
        server._preview_files.cleanup()


@pytest.mark.skipif(not os.environ.get("CSLMM_METRO_TEST_SAVE"), reason="real city not configured")
@pytest.mark.integration
def test_real_city_metro_over_winui_process_protocol(tmp_path):
    original = Path(os.environ["CSLMM_METRO_TEST_SAVE"])
    save = tmp_path / original.name
    save.write_bytes(original.read_bytes())
    root = (Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer")
    bootstrap = tmp_path / "isolated_engine.py"
    bootstrap.write_text(
        "import sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(root)!r})\n"
        "import csmodernmap._paths as paths\n"
        f"paths.writable_dir = lambda: Path({str(tmp_path)!r})\n"
        "if __name__ == '__main__':\n"
        "    from csmodernmap.winui_engine import main\n"
        "    raise SystemExit(main())\n", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-u", str(bootstrap)], cwd=root,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", bufsize=1,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    frames = queue.Queue()
    errors = []
    seen = []
    threading.Thread(target=lambda: [frames.put(json.loads(line)) for line in process.stdout], daemon=True).start()
    threading.Thread(target=lambda: [errors.append(line.rstrip()) for line in process.stderr], daemon=True).start()

    def send(request_id, method, params=None):
        process.stdin.write(json.dumps({"id": request_id, "method": method,
                                        "params": params or {}}, ensure_ascii=False) + "\n")
        process.stdin.flush()

    def until(predicate, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                frame = frames.get(timeout=min(1, deadline - time.monotonic()))
            except queue.Empty:
                continue
            if frame.get("event"):
                seen.append((frame["event"], frame.get("payload", {}).get("percent")))
            if os.environ.get("CSLMM_METRO_TRACE") and frame.get("event") in {"progress", "error", "rmpProjectReady"}:
                print(frame, flush=True)
            if predicate(frame):
                return frame
        pytest.fail(f"engine protocol timed out; events: {seen[-20:]}; stderr tail: {errors[-20:]}")

    try:
        send(0, "hello", {"protocolVersion": 1.1})
        assert until(lambda frame: frame.get("id") == 0, 30)["result"]["protocolVersion"] == 1.1
        send(10, "startPreview")
        assert until(lambda frame: frame.get("id") == 10, 30)["result"]["viewerUrl"]
        send(11, "setPreviewEnabled", {"enabled": True})
        until(lambda frame: frame.get("id") == 11, 30)
        send(1, "openDocument", {"path": str(save)})
        assert until(lambda frame: frame.get("id") == 1, 30)["result"]["started"]
        open_state = until(lambda frame: frame.get("event") in {"sceneReady", "sceneError"} or
                           (frame.get("event") == "progress" and
                            frame["payload"]["percent"] >= 70), 120)
        assert open_state.get("event") != "sceneError", open_state
        send(2, "prepareRmpProject", {"requestId": "pipe-city"})
        assert until(lambda frame: frame.get("id") == 2, 30)["result"]["started"]
        terminal = until(lambda frame: frame.get("event") in {"rmpProjectReady", "rmpProjectError", "error", "sceneError"}, 90)
        assert terminal["event"] == "rmpProjectReady", (terminal, errors[-20:])
        send(3, "cancel")
        assert until(lambda frame: frame.get("id") == 3, 15)["result"]["cancelled"]
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def test_rmp_busy_rejection_preserves_active_request(tmp_path):
    from test_rmp_engine_protocol import Backend, sample_scene
    source = tmp_path / "city.mmap"
    source.write_bytes(b"city")
    backend = Backend(source)
    output = io.StringIO()
    server = EngineServer(io.StringIO(), output, backend)
    try:
        assert server.dispatch("prepareRmpProject", {"requestId": "first"})["started"]
        backend.busy = True
        with pytest.raises(ValueError):
            server.dispatch("prepareRmpProject", {"requestId": "duplicate"})
        assert server._rmp_pending[2] == "first"
        backend.last_rmp_snapshot = sample_scene()
        server._rmp_done()
        ready = json.loads(output.getvalue())
        assert ready["event"] == "rmpProjectReady" and ready["payload"]["requestId"] == "first"
    finally:
        server._preview_files.cleanup()


@pytest.mark.parametrize("fmt", ["PNG", "RMP", "SVG", "HTML", "GIF"])
def test_metro_export_rejects_non_rmg_formats(fmt):
    server = EngineServer(io.StringIO(), io.StringIO(), _Backend())
    try:
        with pytest.raises(ValueError, match="unsupported export format"):
            server.dispatch("export", {"context": "metro", "format": fmt,
                                       "documentEpoch": server._document_epoch})
    finally:
        server._preview_files.cleanup()


def test_ui_metadata_uses_native_command_ids() -> None:
    server = EngineServer(io.StringIO(), io.StringIO(), _Backend())
    try:
        metadata = server.dispatch("getUiMetadata", {})
        assert "actions" not in metadata
        assert metadata["language"] in metadata["languages"]
        assert {"light", "dark"} <= metadata["appearancePalettes"].keys()
        commands = metadata["commands"]
        assert commands["map.refresh_preview"]["shortcut"] == "Ctrl+P"
        assert commands["view.metro.refresh"]["label"]
        assert not {"map.copy_image", "map.fit", "view.transit.refresh", "lines_layer",
                    "view.metro.editor", "style.merge_settings"}.intersection(commands)
    finally:
        server._preview_files.cleanup()


def test_json_lines_hello_error_and_close() -> None:
    backend = _Backend()
    input_stream = io.StringIO("".join(json.dumps(frame) + "\n" for frame in (
        {"id": 1, "method": "hello", "params": {"protocolVersion": 1.1}},
        {"id": 2, "method": "hello", "params": {"protocolVersion": 1}},
        {"id": 3, "method": "close", "params": {}},
    )))
    output_stream = io.StringIO()

    assert EngineServer(input_stream, output_stream, backend).run() == 0

    frames = [json.loads(line) for line in output_stream.getvalue().splitlines()]
    assert frames[0] == {"id": 1, "result": {
        "protocolVersion": 1.1, "language": i18n.LANG}}
    assert frames[1]["id"] == 2
    assert frames[1]["error"]["code"] == "ValueError"
    assert frames[2] == {"id": 3, "result": {"closed": True}}
    assert backend.closed


class _ThemeBackend:
    session = None
    theme_stem = "modern"
    split_map_symbols = False
    aa = True
    contrast = "standard"
    font_scale = 1.0

    def __init__(self) -> None:
        self.applied = None
        self.user_themes = {}
        self._legacy_themes = {}
        self._settings = {"values": {}}

    def theme_defaults(self, identity=None):
        return self.current_style_data()

    def theme_data(self, identity):
        return self.current_style_data()

    def theme_choices(self):
        return [{"id": "modern", "name": "Test", "builtin": True, "preview": "modern"}]

    def theme_display(self):
        return "Test"

    def suggest_theme_name(self, value):
        return value

    def _saved_theme_records(self):
        return self.user_themes

    def commit_current_theme(self, data, name):
        self.applied = (data, None)
        return True

    def current_style_data(self) -> dict:
        return {"size_contract": "pixel-v2", "canvas": {"background": "#FFFFFF"}, "name": "Test"}

    def reset_style_preview_regions(self) -> None:
        pass

    def set_aa(self, enabled: bool) -> None:
        self.aa = enabled

    def set_contrast(self, value: str) -> None:
        self.contrast = value

    def set_font_tier(self, value: str) -> None:
        self.font_tier = value

    def _schedule_settings_save(self) -> None:
        pass


def test_theme_draft_rejects_bad_color_before_commit() -> None:
    backend = _ThemeBackend()
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        draft = server.dispatch("getThemeDraft", {})
        assert draft["data"]["canvas"]["background"] == "#FFFFFF"
        assert "sections" not in draft
        with pytest.raises(ValueError, match="canvas[.]background: expected color"):
            server.dispatch("commitThemeDraft", {
                "theme": "modern", "documentEpoch": 0,
                "data": {**draft["data"], "canvas": {"background": "#XYZ"}},
            })
        assert backend.applied is None
        unchanged = server.dispatch("commitThemeDraft", {"theme": "modern", "documentEpoch": 0, "data": draft["data"]})
        assert unchanged["applied"] is False
        assert backend.applied is None
        changed = {**draft["data"], "canvas": {"background": "#ABCDEF"}}
        result = server.dispatch("commitThemeDraft", {
            "theme": "modern", "documentEpoch": 0, "data": changed,
            "settings": {"aa": False, "contrast": "enhanced", "fontTier": "大"},
        })
        assert result["applied"] is True
        assert backend.applied == (changed, None)
        assert backend.aa is True
        assert backend.contrast == "standard"
    finally:
        server._preview_files.cleanup()


def test_theme_draft_exposes_editor_field_metadata() -> None:
    class ThemeBackend(_ThemeBackend):
        def current_style_data(self):
            return pixel_style({
                "canvas": {"background": "#FFFFFF"},
                "roads": {"main": {"line_width": 1.5, "footprint_scale": 1}},
                "terrain": {"elevation_colors": [{"threshold": 0, "color": "#557733"}]},
                "labels": {"font": "Arial"},
            }).data

    server = EngineServer(io.StringIO(), io.StringIO(), ThemeBackend())
    try:
        draft = server.dispatch("getThemeDraft", {})
        assert draft["fields"]["canvas.background"]["label"] != "background"
        width = draft["fields"]["roads.main.line_width"]
        assert width["kind"] == "number" and width["unit"] == "px"
        assert width["step"] > 0
        assert width["label"] not in ("line_width", "gui.style_editor.field.line_width")
        footprint = draft["fields"]["roads.main.footprint_scale"]
        assert footprint["hint"] and len(footprint["hint"]) < 200
        assert not footprint["label"].startswith(("gui.", "style."))
        assert draft["fields"]["terrain.elevation_colors"]["kind"] == "ramp"
        assert draft["fields"]["labels.font"]["kind"] == "font"
        assert "choices" not in draft["fields"]["labels.font"]
        assert draft["data"]["labels"]["font"] in {item["value"] for item in draft["fonts"]}
        assert "sectionNames" not in draft
    finally:
        server._preview_files.cleanup()


@pytest.mark.parametrize("macos", [False, True])
def test_theme_metadata_matches_native_editor(tmp_path, macos):
    backend = _guir_backend(tmp_path)
    backend.split_map_symbols = macos
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        snapshot = server.dispatch("getSnapshot", {})
        draft = server.dispatch("getThemeDraft", {})
        described = server.dispatch("describeThemeDraft", {"data": draft["data"]})
        assert draft["data"] == draft["savedData"] == described["data"]
        assert draft["fields"] == described["fields"]
        assert draft["defaults"]["buildings"]["default"] == draft["data"]["buildings"]["default"]
        assert "alpha" in draft["data"]["land_use"]
        assert "themeLoadError" in snapshot and "migrationIssues" not in draft
        width = draft["fields"]["roads.main.line_width"]
        assert width["unit"] == "px" and width["low"] > 0
        assert draft["fields"]["canvas.background"]["allowAlpha"]
        if macos:
            assert "canvas" in draft["sections"] and draft["sectionNames"]["roads"]
            assert width["supported"] and "optional" in width
            assert "alpha" in draft["fields"]["canvas.background"]
            assert "condition" in width
            assert not {"styleCategories", "canUndoTheme", "canRedoTheme"} & snapshot.keys()
            assert not {"styleCategories", "canUndo", "canRedo"} & draft.keys()
            assert "styleCategories" not in described
        else:
            assert width["pixelLength"] and width["unitLabel"] == "px"
            assert {"canUndoTheme", "canRedoTheme"} <= snapshot.keys()
            assert {"canUndo", "canRedo"} <= draft.keys()
            assert not {"sections", "sectionNames"} & draft.keys()
            for result in (snapshot, draft, described):
                color = result["styleCategories"]["labels.road"]["fields"]["color"]
                assert color["value"] == draft["data"]["labels"]["road"]["color"]
                assert color["resetValue"] == draft["defaults"]["labels"]["road"]["color"]
        omitted = {"defaultSource", "valueKind", "default"}
        omitted.update(("pixelLength", "unitLabel", "step", "hint") if macos else
                       ("condition", "supported", "optional", "alpha"))
        groups = [draft, *(group for result in (snapshot, draft, described)
                           for group in result.get("styleCategories", {}).values())]
        assert all(omitted.isdisjoint(field) for group in groups for field in group["fields"].values())
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_picker_uses_custom_font_family_for_loading(tmp_path, monkeypatch):
    from csmodernmap import fonts

    path = tmp_path / "custom.ttf"
    path.touch()
    monkeypatch.setattr(fonts, "user_fonts_dir", lambda: tmp_path)
    monkeypatch.setattr(fonts, "_custom_font_records", lambda: ({"local family": {False: path}},
                                                               {"local family": ("Local Family", "Local Display")}))
    picker = fonts.FontPicker()
    assert {"value": "Local Family", "label": "Local Display"} in picker.options
    assert fonts.resolve_font_face(picker.select("local family")).path == path


@pytest.mark.parametrize("filename, family", [("msyh.ttc", "Microsoft YaHei"), ("PingFang.ttc", "PingFang SC")])
def test_missing_font_resolved_before_editing(tmp_path, monkeypatch, filename, family):
    from csmodernmap import fonts

    # 仅模拟字体目录，不解析文件或按样本文字判断覆盖范围。
    (tmp_path / filename).touch()
    monkeypatch.setattr(fonts, "_system_families", lambda: {fonts._norm(family): family})
    monkeypatch.setattr(fonts, "_system_match", lambda name, bold: (tmp_path / filename, 0) if name == family else None)
    monkeypatch.setattr(fonts, "user_fonts_dir", lambda: tmp_path / "custom_fonts")
    backend = _guir_backend(tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        style = backend.current_style_data()
        style["labels"]["road"]["font"] = "Missing Font"
        backend.style_overrides[backend.theme_stem] = style
        snapshot = server.snapshot()
        assert snapshot["fields"]["label.font.road"] == family
        assert snapshot["styleCategories"]["labels.road"]["fields"]["font"]["value"] == family
        draft = server.dispatch("getThemeDraft", {})
        assert draft["fonts"] == snapshot["fonts"]
        assert draft["fonts"][0]["value"] == family
        assert all(item["value"] != "Missing Font" for item in draft["fonts"])
        for key in ("data", "defaults", "savedData"):
            assert draft[key]["labels"]["road"]["font"] == family
        settings = server.dispatch("getTextIconSettings", {"target": "normal"})
        for key in ("fields", "defaults"):
            assert settings[key]["label.font.road"] == family
        assert backend.current_style_data()["labels"]["road"]["font"] == "Missing Font"
        result = server.dispatch("commitThemeDraft", {"documentEpoch": 0, "theme": draft["theme"],
                                 "settingsRevision": draft["settingsRevision"], "data": draft["data"]})
        assert not result["applied"]
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_theme_sanitizer_keeps_appearance_and_strips_processing_snapshots():
    raw = {
        "size_contract": "pixel-v2",
        "roads": {"main": {"line_width": 9, "footprint_scale": 1.0, "border_width": 1}},
        "railway": {"train": {"line": "#123456", "dash": "#FFFFFF"}},
        "built_area": {"buffer_meters": 60, "smooth_blur": 2,
                       "contour_upscale": 4},
        "buildings": {
            "color_mode": "uniform", "default": "#123456",
            "commercial": "#ABCDEF",
            "poi_tint": {"contrast": 0.3, "enabled": False,
                          "mix_white": 0.7, "categories": {"shop": "#000000"}},
        },
        "poi_area": {
            "opacity": 0.42, "buffer_meters": 120, "edge_meters": 3,
            "enabled": False, "mix_white": 0.5, "color": "#FFFFFF",
            "categories": {"shop": "#FFFFFF"},
        },
        "poi_icons": {
            "font": "Noto Sans", "active_profile": {"merge_enabled": False},
            "visibility_snapshot": {"icons": {"facility": False}},
            "merge_enabled": False, "hidden_categories": ["shop"],
        },
    }
    cleaned = sanitize_theme_data(raw)
    assert cleaned["buildings"]["color_mode"] == "uniform"
    assert cleaned["buildings"]["default"] == "#123456"
    assert cleaned["buildings"]["poi_tint"] == {"contrast": 0.3}
    assert "poi_area" not in cleaned
    assert cleaned["built_area"] == raw["built_area"]
    assert cleaned["roads"] == raw["roads"]
    assert cleaned["railway"] == raw["railway"]
    assert cleaned["poi_icons"] == {"font": "Noto Sans"}
    # Sanitizing is copy-only so importing a theme cannot mutate the editor's input.
    assert "active_profile" in raw["poi_icons"]


@pytest.mark.parametrize("diameter", [8, 4.5, 28])
def test_get_theme_draft_accepts_positive_pixel_station_diameters(tmp_path, diameter):
    backend = _guir_backend(tmp_path)
    backend.theme_stem = "warm_natural"
    backend.style_overrides["warm_natural"] = {
        "size_contract": "pixel-v2",
        "transports": {"station": {"diameter": diameter}},
    }
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        draft = server.dispatch("getThemeDraft", {})
        assert draft["data"]["transports"]["station"]["diameter"] == diameter
        field = draft["fields"]["transports.station.diameter"]
        assert field["kind"] == "number" and field["unit"] == "px"
        for invalid in (True, "large", 0, -1, {"fixed": 4, "scaled": 8}):
            with pytest.raises(ValueError, match=r"transports\.station\.diameter"):
                server.validate_theme_draft({
                    "size_contract": "pixel-v2",
                    "transports": {"station": {"diameter": invalid}},
                })
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_get_theme_draft_defaults_and_reset_fields_use_builtin_theme_only(tmp_path):
    from csmodernmap import _paths
    from csmodernmap.style import load_style
    from csmodernmap.fonts import FontPicker

    backend = _guir_backend(tmp_path)
    backend.theme_stem = "warm_natural"
    backend.document = object()
    backend.apply_style_override("building.default", "#010203")
    backend.apply_style_override("poi.font", "Test Font")
    backend.layer_visibility["building"] = False
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        server._document_epoch = 7
        draft = server.dispatch("getThemeDraft", {})
        builtin = sanitize_theme_data(load_style(str(
            _paths.resource_dir("styles") / "warm_natural.yaml")).data)
        assert draft["defaults"] == FontPicker().apply(builtin)
        assert builtin['buildings']['category_colors']['police']['color'] == builtin['buildings']['default']
        assert not builtin['buildings']['category_colors']['police']['enabled']
        assert "poi_area" not in draft["defaults"]
        before_font = backend.field_value("poi.font")
        assert before_font == draft["fonts"][0]["value"]
        before_layers = dict(backend.layer_visibility)

        data = {**draft["data"], "buildings": dict(draft["data"]["buildings"])}
        data["buildings"]["default"] = draft["defaults"]["buildings"]["default"]
        server.dispatch("commitThemeDraft", {"documentEpoch": 7, "theme": draft["theme"],
                                          "settingsRevision": draft["settingsRevision"], "data": data})
        assert backend.field_value("building.default") == builtin["buildings"]["default"]
        assert backend.field_value("poi.font") == before_font
        assert backend.layer_visibility == before_layers
        with pytest.raises(ValueError, match="reset target"):
            server.dispatch("resetFields", {"documentEpoch": 7, "keys": ["poi.game_names"]})
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_legacy_poi_fields_are_absent_from_snapshot_and_rejected_for_edits(tmp_path):
    backend = _guir_backend(tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        snapshot = server.dispatch("getSnapshot", {})
        retired = {"poi.names": True, "poi.merge": False, "poi.distance": 20, "poi.density": "full"}
        for section in ("fields", "fieldSchema"):
            assert retired.keys().isdisjoint(snapshot[section])
            assert "poi.game_names" in snapshot[section]
        revision = server.dispatch("getThemeDraft", {})["settingsRevision"]
        for key, value in retired.items():
            with pytest.raises(ValueError, match="Unknown field"):
                server.dispatch("setField", {"key": key, "value": value})
            with pytest.raises(ValueError, match="Unknown field"):
                server.dispatch("resetFields", {"documentEpoch": 0, "settingsRevision": revision,
                                                "keys": [key]})
    finally:
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.parametrize("existing", [False, True])
def test_poi_policy_saves_preserve_but_do_not_create_flat_settings(tmp_path, existing):
    from csmodernmap.settings_store import read_settings, write_settings

    legacy = {
        "poi_names_var": True, "poi_player_names_var": False, "poi_important_names_var": False,
        "poi_building_var": False, "poi_transit_var": False, "guir_poi_density": "full",
        "merge_enabled_var": False, "building_merge_var": False, "transit_merge_var": False,
        "merge_distance_var": "65.00", "building_merge_dist_var": "31.50", "transit_merge_dist_var": "90",
        "facility_child_min_zoom_var": "1.5", "same_facility_merge_var": True,
        "facility_hierarchy_enabled_var": False,
        "poi_merge_overrides_var": {"metro": {"enabled": False, "extension": 1}},
    }
    if existing:
        write_settings(legacy, tmp_path)
    backend = _guir_backend(tmp_path)
    try:
        profile = backend.get_poi_profile("preview")
        assert profile["density_tier"] == ("dense" if existing else "standard")
        if existing:
            assert profile["groups"]["ordinary"] == {"merge_enabled": False, "distance_m": 31.5}
            assert not profile["groups"]["facility"]["merge_enabled"]
        backend.set_poi_profile("preview", {**profile, "density_tier": "sparse"})
        backend.save_settings_now()
    finally:
        backend.close()
    saved = read_settings(tmp_path)["values"]
    assert {key: saved[key] for key in legacy if key in saved} == (legacy if existing else {})
    reloaded = _guir_backend(tmp_path)
    try:
        assert reloaded.get_poi_profile("preview")["density_tier"] == "sparse"
        for target in ("transit_preview", "normal_png", "transit_png"):
            assert reloaded.get_poi_profile(target)["density_tier"] == profile["density_tier"]
    finally:
        reloaded.close()


def test_export_freezes_shared_view_profile_and_ignores_legacy_local_overrides(tmp_path):
    from csmodernmap.cmm import DocumentSession
    from preview_fixtures import facility_document

    backend = _guir_backend(tmp_path)
    backend.document = facility_document()
    backend.session = DocumentSession(backend.document)
    backend.source_file = str(tmp_path / "city.cslmap")
    backend.theme_stem = "warm_natural"
    backend.layer_visibility = {
        "terrain": True, "water": True, "road": True,
        "building": False, "district": True, "zone": True,
        "label": True, "poi": False,
    }
    latest_visibility = {
        "icons": {"transit": False, "facility": True, "ordinary": False},
        "names": {"transit": True, "facility": True, "ordinary": False},
    }
    backend.set_poi_visibility_snapshot(latest_visibility)
    output_profile = backend.get_output_profile("normal_png")
    output_profile.update(size=6144, rotation=90, aa=False)
    backend.set_output_profile("normal_png", output_profile)
    poi_profile = backend.get_poi_profile("normal_png")
    poi_profile["groups"]["ordinary"]["distance_m"] = 333.5
    backend.set_poi_profile("normal_png", poi_profile)
    live_theme = {
        "buildings": {
            "default": "#123456", "residential": "#ABCDEF",
            "poi_tint": {"contrast": 0.41, "enabled": True},
        },
        "poi_area": {"opacity": 0.47, "buffer_meters": 80,
                     "enabled": True, "mix_white": 0.6},
        "poi_icons": {"font": "Test Font",
                      "active_profile": {"merge_enabled": False},
                      "visibility_snapshot": {"icons": {"ordinary": False}}},
    }
    backend.current_style_data = lambda: pixel_style(live_theme).data
    backend.world_rect = lambda: (-1000.0, -1000.0, 1000.0, 1000.0)
    captured = {}
    def render_png(request, _callbacks, **_kwargs):
        captured["request"] = request
        return True
    backend.render_png_export = render_png

    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        local_poi_profile = backend.get_poi_profile("normal_png")
        local_poi_profile["groups"]["ordinary"]["distance_m"] = 275.25
        local_poi_profile["groups"]["facility"]["merge_enabled"] = False
        target = str(tmp_path / "user-selected.png")
        result = server.dispatch("export", {
            "requestId": "png-local-snapshot",
            "documentEpoch": 0,
            "context": "normal", "format": "PNG", "target": target,
            "profileTarget": "normal_png",
            "output": {"size": 8192, "rotation": 90, "aa": False},
            "poiProfile": local_poi_profile,
            # The window's read-only copy can be stale; the engine owns the
            # latest shared visibility and layer snapshot at acceptance time.
            "poiVisibility": {
                "icons": {"transit": True, "facility": False, "ordinary": True},
                "names": {"transit": False, "facility": False, "ordinary": True},
            },
            "region": None,
        })
        assert result == {"started": True}
        request = captured["request"]
        snapshot = request.render_snapshot
        assert request.target == target
        assert request.context.value == "normal"
        assert request.layer_snapshot["building"] is False
        assert request.layer_snapshot["poi"] is True
        assert request.theme_snapshot["data"]["buildings"] == {
            "default": "#123456", "poi_tint": {"contrast": 0.41},
            "color_mode": "poi",
        }
        assert "poi_area" not in request.theme_snapshot["data"]
        assert snapshot["document_epoch"] == 0
        assert snapshot["export_context"] == "normal"
        assert snapshot["export_format"] == "PNG"
        assert snapshot["export_target"] == target
        assert snapshot["output_profile"] == {
            "size": 8192, "elementScale": 4 / 3, "rotation": 90,
            "aa": True, "htmlQuality": "standard"}
        assert snapshot["poi_profile"]["groups"]["ordinary"]["distance_m"] == 333.5
        assert snapshot["poi_profile"]["groups"]["facility"]["merge_enabled"] is True
        assert snapshot["poi_visibility_snapshot"] == {
            "icons": {**latest_visibility["icons"], "area": True},
            "names": {**latest_visibility["names"], "area": True},
        }
        assert snapshot["ui"]["poi_profile"]["target"] == "normal_png"
        assert snapshot["ui"]["poi_visibility_snapshot"] == snapshot["poi_visibility_snapshot"]
        assert "poi_area" not in snapshot["ui"]["style_overrides"]["warm_natural"]
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_html_export_uses_its_own_quality_and_shared_rotation(tmp_path):
    backend = _guir_backend(tmp_path)
    from csmodernmap.cmm import DocumentSession
    from preview_fixtures import facility_document
    backend.document = facility_document()
    backend.session = DocumentSession(backend.document)
    backend.source_file = str(tmp_path / "city.cslmap")
    backend.theme_stem = "warm_natural"
    backend.set_output_profile("normal_png", {
        "size": 6144, "rotation": 270, "aa": False,
    })
    backend.world_rect = lambda: (-1000.0, -1000.0, 1000.0, 1000.0)
    captured = {}

    def export_web(request, _callbacks):
        captured["request"] = request
        return True

    backend.export_web = export_web
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        result = server.dispatch("export", {
            "requestId": "html-rotation-only",
            "documentEpoch": 0,
            "context": "normal", "format": "HTML",
            "target": str(tmp_path / "map.html"),
            "profileTarget": "normal_png",
            # HTML owns its quality; hidden raster size/AA fields are ignored.
            "output": {"size": 8192, "rotation": 90, "aa": True, "htmlQuality": "fine"},
            "region": None,
        })
        assert result == {"started": True}
        request = captured["request"]
        snapshot = request.render_snapshot
        assert snapshot["output_profile"] == {"rotation": 270, "htmlQuality": "fine"}
        assert snapshot["preview_profiles"]["normal"] == backend.get_poi_profile("preview")
        assert snapshot["preview_profiles"]["transit"] == backend.get_poi_profile("transit_preview")
        assert snapshot["document_epoch"] == 0 and snapshot["request_id"] == "html-rotation-only"
        assert snapshot["view"]["mode"] == "map"
        assert not {"ui", "aa", "size", "output_size", "elementScale"}.intersection(snapshot)
        assert "poi_area" not in request.theme_snapshot["data"]
        assert request.target.endswith(".html")
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_poi_master_switch_updates_only_icon_snapshot_and_derives_layer(tmp_path):
    backend = _guir_backend(tmp_path)
    backend.document = object()
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        initial = {
            "icons": {"transit": True, "facility": False, "ordinary": True, "area": True},
            "names": {"transit": False, "facility": True, "ordinary": False, "area": True},
        }
        backend.set_poi_visibility_snapshot(initial)
        assert backend.layer_visibility["poi"] is True

        hidden = server.dispatch("setLayerVisibility", {
            "key": "poi", "enabled": False,
        })
        assert hidden["poiVisibility"] == {
            "icons": {"transit": False, "facility": False, "ordinary": False, "area": False},
            "names": initial["names"],
        }
        assert hidden["layers"]["poi"] is False
        assert backend.layer_visibility["poi"] is False

        shown = server.dispatch("setLayerVisibility", {
            "key": "poi", "enabled": True,
        })
        assert shown["poiVisibility"] == {
            "icons": {"transit": True, "facility": True, "ordinary": True, "area": True},
            "names": initial["names"],
        }
        assert shown["layers"]["poi"] is True
        assert backend.poi_visibility_snapshot() == shown["poiVisibility"]
    finally:
        server._preview_files.cleanup()


def test_reset_profile_fields_changes_only_visible_keys(tmp_path):
    backend = _guir_backend(tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        backend.set_output_profile("normal_png", {
            "size": 6144, "rotation": 90, "aa": False,
        })
        reset_output = server.dispatch("resetProfileFields", {
            "documentEpoch": 0, "kind": "output", "target": "normal_png",
            "keys": ["size"],
        })
        assert reset_output == {
            "kind": "output", "target": "normal_png",
            "profile": {"size": 4096, "elementScale": 1.5, "rotation": 90,
                        "aa": True, "htmlQuality": "standard"},
        }

        profile = backend.get_poi_profile("normal_png")
        profile["groups"]["facility"]["merge_enabled"] = False
        profile["groups"]["ordinary"]["distance_m"] = 333.5
        backend.set_poi_profile("normal_png", profile)
        reset_poi = server.dispatch("setPoiPolicy", {
            "documentEpoch": 0, "side": "png", "view": "normal",
            "changes": {"groups.ordinary.distance_m": 24.0},
        })
        assert reset_poi["profile"]["groups"]["ordinary"]["distance_m"] == 24.0
        assert "distance_m" not in reset_poi["profile"]["groups"]["facility"]
        assert reset_poi["profile"]["groups"]["facility"]["merge_enabled"] is False
    finally:
        server._preview_files.cleanup()


def test_format_capabilities_match_context_and_visible_controls():
    normal = EngineServer._format_capabilities(ContextMode.NORMAL)
    assert list(normal) == ["PNG", "HTML"]
    assert normal["PNG"]["outputFields"] == ["size", "rotation", "elementScale"]
    assert normal["PNG"]["outputProfileTarget"] == "normal_png"
    assert normal["HTML"]["outputFields"] == ["rotation", "htmlQuality"]
    assert normal["HTML"]["outputProfileTarget"] == "normal_png"
    assert normal["PNG"]["showsPoiProfile"] and not normal["HTML"]["showsPoiProfile"]
    for context in (ContextMode.SELECTION, ContextMode.RANDOM_SPOT):
        assert EngineServer._format_capabilities(context) == normal

    transit = EngineServer._format_capabilities(ContextMode.TRANSIT)
    assert list(transit) == ["PNG", "HTML"]
    assert transit["HTML"]["outputFields"] == ["rotation", "htmlQuality"]
    assert transit["HTML"]["outputProfileTarget"] == "transit_png"
    assert transit["PNG"]["outputProfileTarget"] == "transit_png"
    assert transit["PNG"]["showsPoiProfile"] and not transit["HTML"]["showsPoiProfile"]

    metro = EngineServer._format_capabilities(ContextMode.METRO)
    assert list(metro) == ["RMG"]
    assert metro["RMG"]["outputFields"] == []
    assert metro["RMG"]["outputProfileTarget"] is None
    assert metro["RMG"]["targetKind"] == "directory"
    assert not metro["RMG"]["showsRange"]
    assert not metro["RMG"]["showsPoiProfile"]

    growth = EngineServer._format_capabilities(ContextMode.NORMAL, growth=True)
    for formats in (normal, transit, growth, metro):
        assert all("resultImage" not in capability for capability in formats.values())


def test_diagnostics_toggle_persists_across_engine_restarts(tmp_path):
    from csmodernmap.winui_engine import LoopScheduler

    for enabled in (True, False):
        backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
        server = EngineServer(io.StringIO(), io.StringIO(), backend)
        try:
            assert server.dispatch("setDiagnostics", {"enabled": enabled}) == {"enabled": enabled}
            assert server.dispatch("getDiagnostics", {})["enabled"] is enabled
        finally:
            backend.close()
            server._preview_files.cleanup()
        reopened = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
        try:
            assert reopened.performance_diagnostics_enabled is enabled
        finally:
            reopened.close()


def test_theme_preview_only_emits_latest_request() -> None:
    class Image:
        def save(self, path, format):
            path.write_bytes(b"preview")

    class Backend:
        def current_style_data(self):
            return {"size_contract": "pixel-v2"}

        def __init__(self):
            self.session = object()
            self.entered = threading.Event()
            self.release = threading.Event()

        def style_preview_render(self, data, size, scene):
            if data["name"] == "first":
                self.entered.set()
                assert self.release.wait(2)
            return Image()

    backend = Backend()
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    received = []
    ready = threading.Event()

    def on_event(name, payload):
        received.append((name, payload))
        ready.set()

    server.event = on_event
    try:
        assert server.dispatch("renderThemePreview", {
            "requestId": "first", "data": {**backend.current_style_data(), "name": "first"}})["started"]
        assert backend.entered.wait(2)
        assert server.dispatch("renderThemePreview", {
            "requestId": "second", "data": {**backend.current_style_data(), "name": "second"}})["started"]
        backend.release.set()
        assert ready.wait(2)
        assert received == [("themePreviewReady", {
            "requestId": "second", "url": received[0][1]["url"]})]
    finally:
        backend.release.set()
        server._preview_files.cleanup()


def test_rmp_generation_failure_resolves_request_and_releases_backend(monkeypatch, tmp_path):
    from csmodernmap import rmp_generation
    from csmodernmap.winui_engine import LoopScheduler
    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    source = tmp_path / "city.cmm.gz"
    source.write_bytes(b"failure fixture")
    backend.source_file = str(source)
    backend.document = object()
    output = io.StringIO()
    server = EngineServer(io.StringIO(), output, backend)
    def fail(*args, **kwargs):
        raise ValueError("invalid station topology")
    monkeypatch.setattr(rmp_generation, "generate_rmp", fail)
    try:
        assert server.dispatch("prepareRmpProject", {"requestId": "failed-generation"})["started"]
        deadline = time.monotonic() + 5
        while backend.local_render_active and time.monotonic() < deadline:
            scheduler.pump()
            time.sleep(0.01)
        scheduler.pump()
        assert not backend.local_render_active
        frames = [json.loads(line) for line in output.getvalue().splitlines()]
        failures = [frame["payload"] for frame in frames if frame.get("event") == "rmpProjectError"]
        assert len(failures) == 1
        assert failures[0]["requestId"] == "failed-generation"
        assert "invalid station topology" in str(failures[0])
        assert not backend.busy and server._rmp_pending is None
        assert backend.last_rmp_snapshot is None
        assert not any(frame.get("event") == "rmpProjectReady" for frame in frames)
    finally:
        server._preview_files.cleanup()
        backend.close()


def test_interchange_completion_uses_current_document_for_winui_request(tmp_path):
    from csmodernmap.cmm import MapDocument

    backend = _guir_backend(tmp_path)
    backend.document = MapDocument.from_dict({"metadata": {"origin": {"game": "cs1"}}})
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        server._document_epoch = 4
        captured = {}
        def render(callbacks, *, request, target):
            captured.update(callbacks)
            return True
        server.backend.render_interchanges = render
        events = []
        server.event = lambda name, payload: events.append((name, payload))

        def save(path, on_done):
            on_done(path)
            return True

        server.backend.save_png_async = save
        target = "城市 立交.png"
        assert server.dispatch("renderInterchanges", {"target": target, "request": {}}) == {"started": True}
        request_id = server._export.request_id
        assert request_id

        captured["file_done"](target, {})

        assert not any(name == "error" for name, _ in events)
        payload = next(payload for name, payload in events if name == "exportDone")
        assert payload["requestId"] == request_id
        assert payload["documentEpoch"] == 4
        assert payload["format"] == "PNG"
        assert payload["target"] == payload["path"] == target
        assert server._export.request_id is None
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_random_region_without_terrain_uses_entity_bounds():
    from csmodernmap.cmm import DocumentSession, MapDocument, Metadata, NetworkNode, Origin, Terrain, Vec3
    from csmodernmap.guir_backend import GuirBackend

    document = MapDocument(
        metadata=Metadata(Origin("cs1", "test", "Terrain-free")), sea_level=0,
        nodes=[NetworkNode(1, Vec3(2100, 0, 3200)), NetworkNode(2, Vec3(2900, 0, 4100))],
        networks=[], buildings=[], districts=[], stops=[], transit_lines=[], routes=[],
        terrain=Terrain(),
    )
    backend = SimpleNamespace(session=DocumentSession(document))

    bounds = GuirBackend.pick_random_preview_region(backend, scene="overall", seed="674")

    assert bounds == GuirBackend.pick_random_preview_region(backend, scene="overall", seed="674")
    x0, z0, x1, z1 = bounds
    assert 2000 <= x0 < x1 <= 3000
    assert 3100 <= z0 < z1 <= 4200


@pytest.mark.parametrize("label,pixels", [("4K", 3840), ("8K", 7680), ("8K · 8192", 8192),
                                          ("custom (6144)", 6144), ("16K", 16384)])
def test_legacy_size_command_updates_only_normal_profile(tmp_path, label, pixels):
    from csmodernmap.output_profiles import normalize_output_profiles

    assert normalize_output_profiles({"size_var": label})["output_profiles"]["normal_png"]["size"] == pixels
    backend = _guir_backend(tmp_path)
    engine = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        transit = backend.get_output_profile("transit_png")
        result = engine.dispatch("setOutputOption", {"key": "size", "value": label})
        assert result["size"] == backend.get_output_profile("normal_png")["size"] == pixels
        assert backend.get_output_profile("transit_png") == transit
        with pytest.raises(ValueError):
            engine.dispatch("setOutputOption", {"key": "size", "value": "unknown"})
        assert engine.snapshot()["output"]["size"] == pixels
    finally:
        backend.close()
        engine._preview_files.cleanup()
    restored = _guir_backend(tmp_path)
    try:
        assert restored.get_output_profile("normal_png")["size"] == pixels
        assert restored.get_output_profile("transit_png") == transit
    finally:
        restored.close()
