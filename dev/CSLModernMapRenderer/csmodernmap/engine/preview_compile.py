"""预览场景的分阶段编译、发布和首帧追踪。"""
from copy import deepcopy
import logging
from pathlib import Path
import threading

from . import preview_inputs
from .. import preview_scene
from ..i18n import tr
from ..performance import PerformanceRecorder, default_log_path, perf_span


def invalidate(backend):
    revision = backend._preview_revision
    backend._preview_revision += 1
    task, backend._preview_build = backend._preview_build, None
    if task is not None:
        task.retire()
    finish_trace(backend, revision, "stale")


def suspend(backend, callbacks=None):
    backend._suspended_artwork_session = backend.session
    thread = backend._preview_compile_thread
    task = backend._preview_build
    if task is not None:
        invalidate(backend)
        if backend.preview_enabled:
            backend._pending_preview = (task.handlers, task.draft, True, None, False)
    return thread


def resume(backend):
    owner, backend._suspended_artwork_session = backend._suspended_artwork_session, None
    pending, backend._pending_preview = backend._pending_preview, None
    if pending is None or owner is None or owner is not backend.session:
        return False
    callbacks, style, force, diagnostics, opening = pending
    return backend.compile_preview_scene(callbacks, style, force=force, _diagnostics=diagnostics, _opening=opening)


def _write(recorder, path):
    try:
        recorder.write_json(path)
    except OSError:
        logging.getLogger(__name__).warning("Cannot write preview diagnostics: %s", path, exc_info=True)


def _begin_trace(backend, diagnostics, signatures, previous, force):
    if diagnostics is None:
        if not backend.performance_diagnostics_enabled:
            return None
        archive = str(Path(backend.source_file).resolve()) if backend.source_file else ""
        recorder = PerformanceRecorder(label="gui-webgl-preview",
                                       metadata={"kind": "source-rebuild", "archive": archive})
        diagnostics = recorder, default_log_path("gui-webgl-preview")
    recorder, path = diagnostics
    prior = previous.manifest.get("sourceSignatures", {}) if previous is not None else {}
    changed = sorted(key for key, value in signatures.items() if key not in prior or prior[key] != value)
    recorder.update_metadata(revision=backend._preview_revision, force=bool(force), changed_sources=changed)
    recorder.set_counter("preview.sources_changed", len(changed))
    recorder.set_counter("preview.sources_reused", len(signatures) - len(changed))
    recorder.set_counter("preview.stale_tasks_before", backend._preview_stale_tasks)
    backend._preview_diagnostics[backend._preview_revision] = recorder, path
    return recorder


def finish_trace(backend, revision, outcome, *, browser=None, error=""):
    item = backend._preview_diagnostics.pop(int(revision), None)
    if item is None:
        return False
    recorder, path = item
    recorder.update_metadata(outcome=str(outcome), error=str(error or ""))
    recorder.set_counter("preview.stale_tasks_total", backend._preview_stale_tasks)
    if isinstance(browser, dict):
        recorder.merge_browser(browser)
        for phase in ("manifest", "resources", "apply", "presentation", "total"):
            span = f"viewer.{phase}"
            milliseconds = browser.get(phase + "Ms")
            if span not in recorder.spans and milliseconds is not None:
                try:
                    seconds = float(milliseconds) / 1000
                except (TypeError, ValueError):
                    continue
                recorder.record_duration(span, seconds)
    _write(recorder, path)
    return True


def presented(backend, revision, browser=None):
    outcome = "timeout" if (browser or {}).get("completion") == "timeout" else "presented"
    finish_trace(backend, revision, outcome, browser=browser)


def discard(backend, revision, *, outcome="stale", error="", browser=None):
    if outcome == "stale" and int(revision) in backend._preview_diagnostics:
        backend._preview_stale_tasks += 1
    finish_trace(backend, revision, outcome, error=error, browser=browser)


def _retire_superseded(backend, signatures):
    # 设置或 POI 映射已撤回时，后台仍可能在编译撤回前的版本。
    pending = backend._preview_compile_signatures
    if pending is not None and pending != signatures:
        invalidate(backend)
        backend._preview_compile_signatures = None


def submit(backend, callbacks=None, style_data=None, *, force=False, _diagnostics=None, _opening=False, _refresh=None):
    if not backend.preview_enabled or backend.session is None:
        return False
    previous = backend._preview_bundle if backend._preview_bundle_session is backend.session else None
    reusable = previous.manifest["sourceSignatures"] if previous is not None and not force else None
    if _refresh is not None and _refresh[1]["sourceSignatures"] == reusable:
        _retire_superseded(backend, reusable)
        return False
    if backend._suspended_artwork_session is backend.session:
        backend._pending_preview = (callbacks, deepcopy(style_data), force, _diagnostics, _opening)
        return True
    style, options = _refresh or preview_inputs.prepare(backend, style_data)
    signatures = options["sourceSignatures"]
    handlers = callbacks or backend._callbacks or {}
    if _refresh is None and signatures == reusable:
        _retire_superseded(backend, reusable)
        if ready := handlers.get("scene_ready"):
            ready(previous, backend._preview_server.manifest_url)
        return True

    invalidate(backend)
    recorder = _begin_trace(backend, _diagnostics, signatures, previous, force)
    backend._preview_compile_signatures = signatures
    task = _Build(backend, handlers, style, options, previous, recorder, force, _opening)
    task.draft = deepcopy(style_data)
    backend._preview_build = task
    thread = threading.Thread(target=task.run, name=f"preview-scene-{task.revision}", daemon=True)
    backend._preview_compile_thread = thread
    if previous is not None:
        previous.retain()
    try:
        thread.start()
    except Exception as error:
        if previous is not None:
            previous.release()
        backend._preview_build = backend._preview_compile_thread = None
        finish_trace(backend, task.revision, "error", error=str(error))
        raise
    return True


class _Cancelled(Exception):
    pass


class _Build:
    def __init__(self, backend, handlers, style, options, previous, recorder, force, opening):
        self.backend = backend
        self.session = backend.session
        self.revision = backend._preview_revision
        self.handlers = handlers
        self.style = style
        self.options = {**options, "force": bool(force), "performance": recorder}
        self.visibility = backend.map_layer_visibility()
        self.previous = previous
        self.recorder = recorder
        self.start, self.split = (30, 55) if opening else (0, 35)
        self.lock = threading.Lock()
        self.pending = {}

    def current(self):
        return self.session is self.backend.session and self.revision == self.backend._preview_revision

    def check_cancel(self):
        if not self.current():
            raise _Cancelled

    def emit(self, name, *args):
        if self.current() and (callback := self.handlers.get(name)):
            callback(*args)

    def retire(self):
        # 关闭时主线程不再派发排队的发布回调，未交给服务器的包由这里回收。
        with self.lock:
            pending, self.pending = self.pending, {}
        self.backend._preview_stale_tasks += len(pending)
        for bundle in pending.values():
            bundle.close()

    def enqueue(self, bundle, phase):
        with self.lock:
            if not self.current():
                bundle.close()
                raise _Cancelled
            self.pending[phase] = bundle
        self.backend._post(lambda: self.publish(phase))

    def publish(self, phase):
        with self.lock:
            bundle = self.pending.pop(phase, None)
        if bundle is None:
            return
        backend = self.backend
        if not self.current():
            bundle.close()
            backend._preview_stale_tasks += 1
            finish_trace(backend, self.revision, "stale")
            return
        try:
            with perf_span(self.recorder, "preview.publish"):
                backend._preview_server.replace_bundle(bundle)
            if trace := backend._preview_diagnostics.get(self.revision):
                self.recorder.update_metadata(outcome="awaiting_viewer")
                _write(*trace)
            backend._preview_bundle = bundle
            backend._preview_bundle_session = self.session
            # scene_ready 可同步启动草稿并暂停预览，已发布的完整场景无需重新编译。
            if phase == "full" and backend._preview_build is self:
                backend._preview_build = None
            self.emit("scene_ready", bundle, backend._preview_server.manifest_url)
        except Exception as error:
            bundle.close()
            finish_trace(backend, self.revision, "error", error=str(error))
            backend.invalidate_preview_compile()
            if failed := self.handlers.get("scene_error"):
                failed(error)

    def fail(self, base, error):
        if not self.current():
            return
        self.backend._preview_build = None
        finish_trace(self.backend, self.revision, "error", error=str(error))
        if base is not None and self.backend._preview_bundle is base and "scene_detail_error" in self.handlers:
            self.emit("scene_detail_error", base, error)
        else:
            self.emit("scene_error", error)

    def compile(self, phase, previous, start, end):
        def progress(percent, message):
            value = start + (end - start) * percent / 100
            self.backend._post(lambda: self.emit("progress", value, message))

        self.check_cancel()
        progress(0, tr("gui.progress.preview"))
        span = "preview.compile.base" if phase == "base" else "preview.compile.enrichment"
        with perf_span(self.recorder, span):
            bundle = preview_scene.PreviewSceneCompiler.compile_full(
                self.session, self.style, self.revision, visibility=self.visibility, previous=previous,
                options={**self.options, "phase": phase, "check_cancel": self.check_cancel, "progress": progress})
        progress(100, tr("gui.progress.preview" if phase == "base" else "gui.progress.scene.ready"))
        return bundle

    def run(self):
        base = None
        try:
            with perf_span(self.recorder, "preview.compile"):
                if self.previous is None:
                    base = self.compile("base", None, self.start, self.split)
                    # 发布基础包后仍要读取其资源，直到增强阶段结束。
                    base.retain()
                    self.enqueue(base, "base")
                full = self.compile("full", base or self.previous, self.split if base else self.start, 95)
            self.backend._post(lambda: self.emit("scene_compiled", full))
            self.enqueue(full, "full")
        except _Cancelled:
            return
        except Exception as error:
            logging.getLogger(__name__).exception("Preview compilation failed")
            self.backend._post(lambda exc=error: self.fail(base, exc))
        finally:
            if base is not None:
                base.release()
            if self.previous is not None:
                self.previous.release()
