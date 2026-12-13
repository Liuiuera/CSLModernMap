"""交互预览的编译和呈现协议，以及互相替换的图片预览。"""
from copy import deepcopy
from pathlib import Path
from threading import Event
from uuid import uuid4

from . import preview_inputs
from ..i18n import tr
from ..task_error import error_payload
from ..ui_contracts import ContextMode, ExportRequest


class Preview:
    def __init__(self, backend, folder, epoch, publish, callbacks, output):
        self.backend = backend
        self.folder = folder
        self.epoch = epoch
        self.publish = publish
        self.callbacks = callbacks
        self.output = output
        self.files = {}
        self._retired = set()
        self._stop = Event()

    def commands(self):
        return {
            "startPreview": lambda _: {"viewerUrl": self.backend.start_preview_server()},
            "setPreviewEnabled": self.enable,
            "setPreviewOutsideTerrain": self.outside_terrain,
            "getPreviewTheme": lambda p: self.backend.preview_theme(map_symbols=p.get("map")),
            "getPreviewSettings": lambda _: {"documentEpoch": self.epoch(),
                                             "performanceDiagnostics": self.backend.performance_diagnostics_enabled},
            "setPreviewSettings": self.settings,
            "compilePreview": self.compile,
            "refreshPreview": self.refresh,
            "previewPresented": self.presented,
            "renderCompatibilityPreview": self.image,
            "releaseCompatibilityPreview": self.release,
        }

    def enable(self, params):
        enabled = params["enabled"]
        if type(enabled) is not bool:
            raise ValueError("preview enabled must be a boolean")
        self.backend.preview_enabled = enabled
        if not enabled:
            self.cancel()
        return {"enabled": enabled, "hasDocument": self.backend.has_document}

    def cancel(self):
        self.backend.invalidate_preview_compile()
        self.backend._pending_preview = None
        return {"cancelled": True, "previewRevision": self.backend._preview_revision}

    def outside_terrain(self, params):
        enabled = params["enabled"]
        if type(enabled) is not bool or not self.backend.can_preview_outside_terrain():
            raise ValueError("Changing outside terrain requires a CS2 map with outer terrain and a boolean value")
        self.backend.preview_outside_terrain = enabled
        return {"enabled": enabled}

    def settings(self, params):
        enabled = params.get("performanceDiagnostics")
        if type(enabled) is not bool:
            raise ValueError(tr("ui.winui_engine.dispatch.115c909476"))
        self.backend.set_performance_diagnostics(enabled)
        return {"performanceDiagnostics": enabled}

    def compile(self, params):
        started = self.backend.compile_preview_scene(self.callbacks(), force=bool(params.get("force")))
        return {"started": started}

    def refresh(self, params):
        backend = self.backend
        if "map" in params:
            backend._preview_map_transport = bool(params["map"])
        if not backend.has_document:
            return {"started": False}
        if not backend.preview_enabled or backend.session is None:
            return {"started": False, "theme": backend.preview_theme()}
        if params.get("force") and backend._suspended_artwork_session is backend.session:
            # 强制刷新等到恢复编译后才读取地图范围。
            return {**self.compile(params), "theme": backend.preview_theme()}
        style, options = preview_inputs.prepare(backend)
        started = backend.compile_preview_scene(self.callbacks(), force=params.get("force", False),
                                                _refresh=(style, options))
        theme = backend._preview_theme(style, options, None)
        # 部分嵌套样式仍指向编译输入，不能交给调用者修改。
        return {"started": started, "theme": deepcopy(theme) if started else theme}

    def presented(self, params):
        backend = self.backend
        name = str(params["bundleId"])
        if backend._preview_server.acknowledge_bundle(name):
            revision = int(params["revision"])
            if params.get("completion") == "complete":
                backend.complete_preview_diagnostics(revision, params.get("performance"))
            elif revision in backend._preview_diagnostics:
                recorder, _ = backend._preview_diagnostics[revision]
                recorder.update_metadata(base_viewer=params.get("performance"))
        return {}

    def image(self, params):
        if not self.backend.has_document:
            raise RuntimeError("No map is loaded")
        request_id = params.get("requestId")
        if not isinstance(request_id, str) or not request_id:
            raise ValueError("A preview requestId is required")
        context = ContextMode(params.get("context", "normal"))
        if context not in (ContextMode.NORMAL, ContextMode.TRANSIT):
            raise ValueError("Image preview supports normal and transit maps")
        settings = {"output": {"size": 2048}, "quickPng": True}
        if self.backend.preview_outside_terrain:
            settings["region"] = {"bounds": self.backend.world_rect(), "source": "custom"}
        job, _, _ = self.output.capture(context, "PNG", settings, preview=True)
        path = self.folder / f"map-{uuid4().hex}.png"
        request = ExportRequest(context=context, target=str(path), render_snapshot=job)
        metadata = {"requestId": request_id, "documentEpoch": self.epoch()}

        def done(saved, _stats):
            previous = self.files.get(request_id)
            self.files[request_id] = Path(saved)
            if previous is not None:
                self._retired.add(previous)
                self._cleanup()
            self.publish("compatibilityPreviewReady", {**metadata, "url": path.as_uri()})

        def failed(error):
            self.publish("compatibilityPreviewFailed", error_payload(
                error, operation="preview", stage="imagePreview", **metadata))

        callbacks = {"file_done": done, "error": failed,
                     "cancelled": lambda: self.publish("compatibilityPreviewCancelled", metadata)}
        self._stop.set()
        self._stop = Event()
        started = self.backend.render_png_export(request, callbacks, file_result=True, preview_stop=self._stop)
        return {"started": started}

    def release(self, params):
        request_id = params.get("requestId")
        if not isinstance(request_id, str):
            raise ValueError("A preview requestId is required")
        path = self.files.pop(request_id, None)
        if path is not None:
            self._retired.add(path)
        self._cleanup()
        return {"released": path is not None}

    def _cleanup(self):
        for path in tuple(self._retired):
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                # Windows 上切图时客户端可能还在解码，等客户端释放或临时目录关闭再清理。
                continue
            self._retired.remove(path)

    def reset(self):
        self._stop.set()
        self._retired.update(self.files.values())
        self.files.clear()
        self._cleanup()

    close = reset
