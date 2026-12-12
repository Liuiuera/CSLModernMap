"""Windows 和 macOS 共用的逐行 JSON 引擎。标准输出仅用于协议帧。"""

from __future__ import annotations

from . import i18n

from .engine import protocol
from .engine.artwork_editor import ArtworkEditor
from .engine.artwork_queue import LayoutJob
from .engine.poi import Poi
from .engine.selection import Selection
from .engine.transit import Transit, reset_metro_options
from .engine.visibility import Visibility, TEXT_ICON_FIELDS, EXTENDED_TEXT_ICON_FIELDS
from .engine.protocol import LoopScheduler, PROTOCOL_VERSION
import sys
import tempfile
from .task_error import error_payload
from pathlib import Path
from typing import Any

from .guir_backend import GuirBackend
from .engine.preview import Preview
from .engine.growth import Growth
from .fonts import available_font_options
from .engine.editing import Editing
from .engine.samples import Samples
from .engine.themes import Themes, theme_update_notice, validate_theme_draft
from .engine.output import Output, format_capabilities
from .engine.external import External
from .engine.exports import (Exports, ExportState, result_warnings,
                             settings_warnings, source_warnings)
from .i18n import tr
from .services.poi.direct_mapping import document_warnings
from .ui_contracts import ContextMode
from .theme_contract import sanitize_theme_data

_OPEN_CITY = {
    "getBuildingCatalog", "getBuildingSelection", "getBuildingHighlight", "setTextIconSettings",
    "setPoiVisibility", "setDecorativePoiVisibility", "setFacilitySelection",
}
_REQUIRED_EPOCH = _OPEN_CITY | {
    "getPoiPolicy", "setPoiPolicy", "applySatelliteRecommendations",
    "setTransitSettings", "saveDraftTransitOptions",
    "getObjectInspector", "undoEdit", "redoEdit", "deleteTheme",
    "acknowledgeThemeUpdate", "renderThemeTextSample",
    "export", "openBrowserPreview",
    "renderCompatibilityPreview", "setPreviewOutsideTerrain", "setPreviewSettings",
    "getCityGrowth", "prepareCityGrowth", "cityGrowthProgress", "cancelCityGrowth",
    "getCityArtworkGeometry", "getCityArtworkCloseup", "getArtworkPreferences",
    "getCityArtworkState", "getCityArtworkSnapshot", "beginCityArtwork",
    "refreshCityArtwork", "updateCityArtwork", "previewCityArtworkTheme",
    "setDraftPoiPolicy", "commitCityArtwork", "restoreCityArtworkPreview",
    "leaveCityArtwork", "artworkPresented", "exportCityArtwork",
}
_OPTIONAL_EPOCH = {
    "setRegionSelection", "setLayerVisibility", "setLabelChild",
    "setTransitLines", "setTransitType", "setTransitOption",
    "renderThemePreview", "renderInterchanges", "prepareRmpProject",
    "setPreviewEnabled",
}


class EngineServer:
    def __init__(self, input_stream=None, output_stream=None, backend=None) -> None:
        self.scheduler = LoopScheduler()
        self.transport = protocol.JsonLines(input_stream or sys.stdin, output_stream or sys.stdout, self.scheduler)
        self._document_epoch = 0
        self._preview_files = tempfile.TemporaryDirectory(prefix="cslmm-winui-")
        self.backend = backend or GuirBackend(self.scheduler)
        self.callbacks = {
            "progress": self._render_progress,
            "busy": lambda value: self.event("busy", {"value": bool(value)}),
            "meta": self._map_meta,
            "error": self._backend_error,
            "scene_error": lambda error: self.event("sceneError", error_payload(error, operation="preview", stage="preview", documentEpoch=self._document_epoch)),
            "scene_detail_error": lambda base, error: self.event("sceneDetailError", error_payload(
                error, operation="preview", stage="enrichment", documentEpoch=self._document_epoch,
                sceneId=base.scene_id, revision=base.revision, notice=tr("gui.file.preview_details_skipped"))),
            "scene_ready": self._scene_ready,
            "scene_compiled": lambda bundle: self.event("sceneCompiled", {
                "sceneId": bundle.scene_id, "revision": bundle.revision,
                "documentEpoch": self._document_epoch}),
            "rmp_done": self._rmp_done,
            "web_done": lambda path: self.event("exportDone", {"path": str(path)}),
            "web_result": lambda path, report: self.event("exportDone", {
                "path": str(path), "warnings": self._render_warnings(road_order=report)}),
        }

    @property
    def backend(self):
        return self._backend

    @backend.setter
    def backend(self, backend):
        if hasattr(self, "samples"):
            self.samples.close()
            self.external.close()
            self.preview.close()
            self.artwork.close()
        self._backend = backend
        backend.preview_enabled = False
        folder = Path(self._preview_files.name)

        def epoch():
            return self._document_epoch

        def export_busy():
            return bool(self._export.request_id and self._export.format in {"RMG", "HTML"})

        self.selection = Selection(backend, folder)
        self.poi = Poi(backend, folder, epoch)
        self.transit = Transit(backend, lambda: self._city_draft, self.snapshot, epoch)
        self.visibility = Visibility(backend, self.snapshot, self._render_progress, export_busy)

        def publish(name, payload):
            self.event(name, payload)

        self.output_settings = Output(backend, epoch, self._require_document_epoch)
        self.external = External(backend, self.scheduler, epoch, publish,
                                 lambda: self.callbacks, lambda: self._render_warnings())
        self.exports = Exports(backend, epoch, folder, self.output_settings, self.external,
                               publish, self._check_export_target)
        self.samples = Samples(backend, folder, epoch, publish)
        self.themes = Themes(backend, epoch, lambda: self._city_draft, self.snapshot, self._check_export_target,
                             self.samples, lambda redo: self.editing.can_edit(redo))
        self.editing = Editing(backend, epoch, self.themes, self.samples)
        self.preview = Preview(backend, folder, epoch, publish, lambda: self.callbacks, self.output_settings)
        self.growth = Growth(backend)
        self.artwork = ArtworkEditor(
            backend, lambda: self.scheduler, epoch, self.output_settings, publish, lambda: self._render_warnings(),
            start=lambda *args: self._start_city_draft(*args), restore_scene=self._scene_ready,
            dispatch=self.dispatch, check_target=self._check_export_target,
            rmg_busy=lambda: self._export.format == "RMG")
        self.commands = {
            "hello": protocol.hello,
            "close": self._close,
            "getUiMetadata": lambda _: protocol.ui_metadata(),
            "setLanguage": self._language,
            "getDiagnostics": lambda _: {"details": self.backend.last_diagnostics,
                                         "enabled": self.backend.performance_diagnostics_enabled},
            "setDiagnostics": self._diagnostics,
            "clearCache": self._clear_cache,
            "openDocument": self._open_document,
            "cancelDocumentOpen": lambda _: {"cancelled": self.backend.cancel_document_open()},
            "getSnapshot": lambda _: self.snapshot(),
            "getMapStatistics": self._statistics,
            "cancel": self._cancel,
        }
        for feature in (self.selection, self.poi, self.transit, self.visibility,
                        self.themes, self.samples, self.editing, self.output_settings, self.exports, self.external,
                        self.preview, self.growth, self.artwork):
            commands = feature.commands()
            duplicates = self.commands.keys() & commands.keys()
            if duplicates:
                raise ValueError(f"duplicate engine commands: {sorted(duplicates)}")
            self.commands.update(commands)

    @property
    def _satellite_session(self):
        return self.visibility.session

    _reset_metro_options = staticmethod(reset_metro_options)

    @property
    def running(self):
        return not self.transport.closed

    def event(self, name: str, payload: dict) -> None:
        self.transport.event(name, payload)

    def _language(self, params):
        if not self.backend.set_language(params["language"]):
            raise RuntimeError(i18n.tr("ui.winui_workflows.dispatch.2712805913"))
        i18n.set_lang(params["language"])
        return protocol.ui_metadata()

    def _diagnostics(self, params):
        self.backend.set_performance_diagnostics(bool(params["enabled"]))
        return {"enabled": self.backend.performance_diagnostics_enabled}

    def _clear_cache(self, params):
        self.backend.clear_cache()
        return {"cleared": True}

    def _open_document(self, params):
        path = str(params["path"])
        self._begin_document_replacement()
        try:
            started = self.backend.open_file(path, self.callbacks, on_read_error=self._document_read_failed)
        except Exception as exc:
            self._document_read_failed(exc)
            started = False
        return {"started": started}

    def _statistics(self, params):
        epoch = self._document_epoch
        return self.backend.request_statistics(
            lambda stats: self.event("mapStatistics", {"documentEpoch": epoch, "stats": stats}))

    def _close(self, params):
        self.samples.close()
        self.external.close()
        self.cancel_artwork()
        self.preview.close()
        self.transport.stop()
        return {"closed": True}

    def _require_document_epoch(self, params: dict) -> None:
        epoch = params.get("documentEpoch")
        if type(epoch) is not int or epoch != self._document_epoch:
            raise RuntimeError(i18n.tr('ui.winui_engine._require_document_epoch.8e11490207'))

    def _map_meta(self, info, source):
        payload = {"info": info, "source": source, "documentEpoch": self._document_epoch}
        if source == "open":
            payload["warnings"] = info.get("fileWarnings", []) + document_warnings(self.backend.document)
        self.event("meta", payload)

    def _begin_document_replacement(self) -> None:
        self.samples.reset()
        self.themes.import_ticket = None
        self.visibility.session = None
        self.external.reset()
        self.preview.reset()
        self.backend.leave_document()
        self.artwork.reset()
        self._document_epoch += 1
        self.artwork_state.set_document(self._document_epoch)
        self.event("documentOpening", {"documentEpoch": self._document_epoch})
        self.selection.catalog = None
        self.poi.ticket = None

    def _document_read_failed(self, error) -> None:
        self.event("documentOpenFailed", error_payload(
            error, operation="open", stage="openDocument", documentEpoch=self._document_epoch))

    def _scene_ready(self, bundle, manifest_url: str) -> None:
        self._artwork_scene = (self._document_epoch, bundle)
        warnings = self.backend.city_info.get("fileWarnings", []) + self._render_warnings(
            road_order=bundle.manifest.get("roadOrder", {}),
            bus_corridors=bundle.manifest.get("busCorridors", {}), include_read_info=False)
        self.event("sceneReady", {"manifestUrl": manifest_url, "documentEpoch": self._document_epoch,
                                  "growthStage": bundle.manifest.get("growthStage", 100),
                                  "sceneId": bundle.scene_id, "revision": bundle.revision,
                                  "completion": bundle.manifest.get("completion", "complete"),
                                  "warnings": warnings,
                                  "theme": self.backend.preview_theme(),
                                  "layers": self.backend.map_layer_visibility()})
        self.artwork.scene_ready()

    @property
    def _compatibility_files(self):
        return self.preview.files

    def _backend_error(self, error) -> None:
        if self.external.failed(error):
            return
        self.event("error", error_payload(error, operation="preview", stage="preview",
                                          documentEpoch=self._document_epoch))

    @property
    def _export(self):
        return self.exports.active

    def _clear_export(self):
        self.exports.active = ExportState()

    def _file_export_callbacks(self):
        return self.exports.callbacks()

    def _render_progress(self, percent, message) -> None:
        self.event("progress", {"percent": percent, "message": str(message),
                                "documentEpoch": self._document_epoch})

    @property
    def _rmp_pending(self):
        return self.external.pending

    def _rmp_context(self):
        return self.external.context()

    def _rmp_draft(self, key, job):
        return self.external.draft(key, job)

    def _rmp_done(self):
        self.external.done()

    def _render_warnings(self, *, road_order=None, bus_corridors=None,
                         include_read_info=True, document=None, stats=None):
        if stats is None:
            stats = self.backend.last_diagnostics.get("stats", {})
        if document is None:
            document = getattr(self.backend, "document", None)
        return (result_warnings(stats, road_order, bus_corridors)
                + settings_warnings(self.backend) + source_warnings(document, include_read_info))

    def snapshot(self) -> dict:
        backend = self.backend
        style = backend.current_style_data()
        theme = self.themes.snapshot_fields(style)
        fields = theme["fields"]
        return {
            "fonts": [{"value": value, "label": label} for value, label in available_font_options()],
            **backend.document_snapshot(),
            **theme,
            **self.visibility.snapshot_fields(fields),
            **self.transit.snapshot_fields(fields, style),
            "documentEpoch": self._document_epoch,
            "merge": self.poi.merge_snapshot(fields),
            "outputDir": backend.output_dir, "output": self.output_settings.settings(),
            "diagnostics": dict(backend.last_diagnostics),
            "busy": backend.busy or self._export.format == "RMG",
        }

    def transit_options(self) -> dict:
        return self.backend.transit_options(False)

    def _draft_transit_options(self):
        return self.transit.draft_options()

    def metro_options(self) -> dict:
        return self.backend.transit_options(True)

    def theme_update_notice(self, *, include_handled=False, identity=None):
        return theme_update_notice(self.backend, include_handled=include_handled, identity=identity)

    def theme_revision(self, current=None):
        return self.themes.revision(current)

    def theme_draft(self, **kwargs):
        return self.themes.draft(**kwargs)

    validate_theme_draft = staticmethod(validate_theme_draft)

    @property
    def _theme_thumbnail_thread(self):
        return self.samples.thumbnail_thread

    def queue_theme_thumbnail(self, identity):
        self.samples.thumbnail(identity)

    def range_profile(self):
        return self.selection.profile()

    _format_capabilities = staticmethod(format_capabilities)

    def _capture_output_snapshot(self, *args, **kwargs):
        return self.output_settings.capture(*args, **kwargs)

    @property
    def artwork_state(self):
        return self.artwork.state

    @property
    def artwork_diagnostics(self):
        return self.artwork.delivery.details

    @property
    def _artwork_active(self):
        return self.artwork.queue.active

    @property
    def _artwork_started(self):
        return self.artwork.queue.started

    @property
    def _artwork_jobs(self):
        return [("layout" if isinstance(task, LayoutJob) else "export", task.identity)
                for task in self.artwork.queue.pending]

    @property
    def _city_draft(self):
        return self.artwork.draft

    @_city_draft.setter
    def _city_draft(self, value):
        self.artwork.draft = value

    @property
    def _artwork_scene(self):
        return self.artwork.scene

    @_artwork_scene.setter
    def _artwork_scene(self, value):
        self.artwork.scene = value

    @property
    def _city_edit_timer(self):
        return self.artwork.timer

    @property
    def _city_waiting_drafts(self):
        return self.artwork.waiting

    def submit_artwork(self, job, **options):
        return self.artwork.queue.submit(job, **options)

    def _city_draft_job(self, params, previous=None):
        return self.artwork.config.build(params, previous)

    def _city_draft_state(self):
        return self.artwork.status()

    def _city_base_needs_rebuild(self, bundle, required, config=None):
        return self.artwork.config.needs_rebuild(bundle, required, self._city_draft if config is None else config)

    def _start_city_draft(self, config=None):
        return self.artwork.prepare(self._city_draft if config is None else config,
                                    self.callbacks, self._city_base_needs_rebuild)

    def _check_export_target(self, target):
        source = self.backend.source_file
        if source:
            path, source_path = Path(target).resolve(), Path(source).resolve()
            if path == source_path or (path.is_file() and source_path.is_file() and path.samefile(source_path)):
                raise ValueError(f'The open map is read-only. Choose another export file: {source_path}')

    def export_artwork(self, target, *, long_edge=None, aa=1):
        return self.artwork.export(target, long_edge=long_edge, aa=aa)

    def cancel_artwork(self):
        self.artwork.cancel()

    def dispatch(self, method: str, params: dict) -> Any:
        if method == "commitThemeDraft":
            self._require_document_epoch(params)
        return self.editing.dispatch(method, params, self._dispatch)

    def _dispatch(self, method: str, params: dict) -> Any:
        # 卫星推荐只恢复未被后续手动编辑的选项。
        self.visibility.observe()
        handler = self.commands.get(method)
        if handler is None:
            raise ValueError(f"unknown method: {method}")
        if method in _REQUIRED_EPOCH or (method in _OPTIONAL_EPOCH and "documentEpoch" in params):
            self._require_document_epoch(params)
        if method in _OPEN_CITY and not self.backend.has_document:
            raise RuntimeError(tr("ui.winui_engine.dispatch.ae3f8c8a07"))
        return handler(params)

    def _cancel(self, params):
        if params.get("preview"):
            return self.preview.cancel()
        if "rmpRequestId" in params:
            return {"cancelled": self.external.cancel_rmp(params["rmpRequestId"])}
        requested = {"cancelled": False, "cancelRequested": True}
        if params.get("artwork") or (self._artwork_active and "exportRequestId" not in params):
            self.cancel_artwork()
            return requested
        if self.exports.cancel(params.get("exportRequestId", self._export.request_id)):
            return requested
        if "exportRequestId" in params:
            return {"cancelled": False}
        if not self.external.cancel_rmp():
            self.backend.cancel()
        return {"cancelled": True}

    def handle(self, frame: dict) -> None:
        self.transport.handle(frame, self.dispatch, lambda: self._document_epoch)

    def run(self) -> int:
        try:
            return self.transport.serve(self.handle)
        finally:
            self.samples.close()
            self.preview.close()
            self.external.close()
            self.transport.stop()
            self.artwork.close()
            self.backend.close()
            self._preview_files.cleanup()


def main() -> int:
    with protocol.worker_stdin():
        return EngineServer().run()


if __name__ == "__main__":
    raise SystemExit(main())
