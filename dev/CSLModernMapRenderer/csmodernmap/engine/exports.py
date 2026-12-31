"""导出入口和任务回执。回调绑定提交时的请求，迟到的回执不能结束后续任务。"""
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from ..i18n import tr
from ..task_error import error_payload
from ..ui_contracts import ExportRequest
from .output import format_capabilities


def settings_warnings(backend):
    messages = list(getattr(backend, "poi_profile_warnings", lambda: [])())
    if preference := getattr(backend, "artwork_preferences_warning", ""):
        messages.append(preference)
    return messages


def source_warnings(document, include_read_info=True):
    from ..cmm.file_format import read_information
    from ..services.poi.direct_mapping import document_warnings

    messages = document_warnings(document)
    if include_read_info and document is not None:
        messages.extend(read_information(document))
    return messages


def result_warnings(stats, road_order=None, bus_corridors=None):
    from ..schematic_water import water_warning
    from ..carrier.bus_corridors import bus_warning

    water = water_warning(stats.get("transit_layout", {}).get("water", {}))
    report = stats.get("road_order", {}) if road_order is None else road_order
    roads = None
    if report:
        from ..preview_road_order import road_warning
        roads = road_warning(report)
    bus = bus_warning(stats.get("bus_corridors", {}) if bus_corridors is None else bus_corridors)
    return [message for message in (water, roads, bus) if message]


@dataclass(slots=True)
class ExportState:
    request_id: str | None = None
    document_epoch: int | None = None
    context: str | None = None
    format: str | None = None
    requested_target: str | None = None
    document: object = None
    warnings: tuple = ()
    finished: bool = False
    desktop_html: ExportRequest | None = None

    def metadata(self):
        return {"requestId": self.request_id, "documentEpoch": self.document_epoch,
                "context": self.context, "format": self.format, "target": self.requested_target}


class Exports:
    def __init__(self, backend, epoch, folder, output, external, event, check_target):
        self.backend = backend
        self.epoch = epoch
        self.folder = folder
        self.output = output
        self.external = external
        self.event = event
        self.check_target = check_target
        self.active = ExportState()
        self.last_html = None
        self.desktop_html = None
        self.phone = None

    def commands(self):
        return {
            "export": self.submit,
            "openPhoneShare": self.open_phone,
            "startPhoneShare": self.start_phone,
            "phoneShareStatus": self.phone_status,
            "stopPhoneShare": self.stop_phone,
            "openBrowserPreview": self.browser,
            "preparePhoneHtml": self.prepare_phone,
            "renderInterchanges": self.interchanges,
        }

    def open_phone(self, params):
        from .._paths import bundle_root, is_bundled
        from .phone_share import PHONE_PORT, PhoneShare
        root = bundle_root()
        variant = "debug/app-debug.apk" if params.get("debugApk") else "release/CMM.apk"
        apk = (root / "CMM.apk" if is_bundled() else
               root.parent / "CSLModernMapAndroid/app/build/outputs/apk" / variant)
        self.stop_phone()
        self.phone = PhoneShare.open(params["address"], prefix=params.get("prefix"), apk=apk)
        return {"qr": self.phone.qr, "url": self.phone.url, "address": self.phone.host,
                "fallback": self.phone.server_port != PHONE_PORT}

    def start_phone(self, params):
        if self.last_html is None or self.last_html[0] != params["path"] or self.last_html[2] != self.epoch():
            raise ValueError("Export the current map as HTML first.")
        if self.phone is None:
            raise ValueError("Open the phone window first.")
        path, name, _, summary = self.last_html
        self.phone.publish(Path(path), name, summary=summary)
        return self.phone.status()

    def phone_status(self, params):
        return self.phone.status() if self.phone else {"state": "cancelled"}

    def stop_phone(self, params=None):
        if self.phone is not None:
            self.phone.cancel()
            self.phone = None
        return {"state": "cancelled"}

    def _available(self):
        return self.backend.has_document and not self.backend.busy and not self.active.request_id

    def _begin(self, params, context, kind, target):
        warnings = () if kind == "RMG" else tuple(settings_warnings(self.backend))
        self.active = ExportState(str(params.get("requestId") or uuid4().hex), self.epoch(),
                                  context, kind, str(target), self.backend.document, warnings)
        return self.active

    def finish(self, state):
        state.finished = True
        if state is self.active:
            self.active = ExportState()
            self.event("busy", {"value": bool(self.backend.busy)})

    def callbacks(self):
        state = self.active
        metadata = state.metadata()

        def progress(percent, message):
            if state is self.active:
                self.event("progress", {**metadata, "percent": percent, "message": str(message)})

        def terminal(name, payload):
            if state.finished:
                return
            try:
                self.event(name, payload)
            finally:
                self.finish(state)

        def completed(path, stats):
            if state.finished:
                return
            try:
                warnings = result_warnings(stats or {}) + list(state.warnings)
                warnings.extend(source_warnings(state.document))
                if state.format == "HTML":
                    if state.desktop_html is not None:
                        self.desktop_html = state.desktop_html
                    self.last_html = (str(path), stats["city"], state.document_epoch, stats["summary"])
                self.event("exportDone", {**metadata, "path": str(path), "warnings": warnings})
            finally:
                self.finish(state)

        return {
            "progress": progress,
            "cancelled": lambda: terminal("exportCancelled", metadata),
            "error": lambda exc: terminal("error", error_payload(exc, operation="export", stage="export", **metadata)),
            "file_done": completed,
        }

    def cancel(self, request_id):
        if not self.active.request_id or request_id != self.active.request_id:
            return False
        if self.active.format == "RMG":
            self.external.cancel_rmg()
        else:
            self.backend.cancel_export()
        return True

    def interchanges(self, params):
        from ..interchanges import InterchangeRequest
        if not self._available():
            return {"started": False}
        options = dict(params.get("request") or {})
        count = int(options.get("top_count", options.get("max_count", InterchangeRequest.top_count)))
        size = int(options.get("tile_size", options.get("size", InterchangeRequest.tile_size)))
        cols = options.get("cols")
        if not (1 <= count <= 24 and 256 <= size <= 4096 and (cols is None or 1 <= int(cols) <= 24)):
            raise ValueError(tr("ui.winui_workflows.dispatch.155590bba2"))
        target = str(params["target"])
        self.check_target(target)
        state = self._begin(params, "normal", "PNG", target)
        return self._start(state, lambda callbacks: self.backend.render_interchanges(
            callbacks, request=options, target=target))

    def prepare_phone(self, params):
        return self.browser(params, phone=True)

    def browser(self, params, *, phone=False):
        phone = phone or self.phone is not None
        context = params.get("context", "normal")
        if context not in {"normal", "transit"}:
            raise ValueError("Browser preview supports normal and transit maps")
        target = str(self.folder / f"map-{uuid4().hex}.html")
        if phone and params.get("sourcePath"):
            # 从导出结果发送时保留已导出的区域、图层和主题，另写临时文件。
            source = self.desktop_html
            if (source is None or source.target != params["sourcePath"]
                    or source.render_snapshot["document_epoch"] != self.epoch()):
                raise ValueError("Export the current map as HTML first.")
            if not self._available():
                return {"started": False}
            self.check_target(target)
            state = self._begin(params, source.context.value, "HTML", target)
            request = replace(source, target=target, render_snapshot={
                **source.render_snapshot, "export_target": target, "request_id": state.request_id})
            return self._start(state, lambda callbacks: self._web(request, callbacks, preview=True, phone=True))
        return self.submit({"context": context, "format": "HTML", "requestId": params.get("requestId"),
                            "target": target}, preview=True, phone=phone)

    def submit(self, params, *, preview=False, phone=False):
        request = ExportRequest.from_dict(params)
        formats = format_capabilities(request.context, growth=params.get("growthStage") is not None)
        if request.format not in formats:
            raise ValueError("unsupported export format")
        if not self._available():
            return {"started": False}
        target = request.target or request.output_dir
        if not target:
            if request.format == "RMG":
                raise ValueError(tr("ui.winui_engine.dispatch.fd1e2dca12"))
            target = str(Path(self.backend.output_dir) / f"map.{request.format.lower()}")
        self.check_target(target)
        path = Path(target).resolve()
        if request.format == "GIF" and path.suffix.lower() != ".gif":
            raise ValueError("GIF export requires a .gif target")
        if not preview:
            self.backend.output_dir = str(path if request.format == "RMG" else path.parent)
        request = replace(request, target=str(target))
        state = self._begin(params, request.context.value, request.format, target)
        if request.format == "RMG":
            return self._start(state, lambda callbacks: self.external.start(request, state, callbacks, self.finish))
        return self._start(state, lambda callbacks: self._render(request, params, formats[request.format], callbacks,
                                                                 preview=preview, phone=phone))

    def _start(self, state, launch):
        started = False
        try:
            started = launch(self.callbacks())
            return {"started": started}
        finally:
            if not started and state is self.active:
                state.finished = True
                self.active = ExportState()

    def _render(self, request, params, capability, callbacks, *, preview=False, phone=False):
        region = self.output.normalize_region(request.region)
        request = self.output.capture_request(replace(request, region=region), params, capability=capability,
                                              request_id=self.active.request_id)
        if request.format == "HTML":
            return self._web(request, callbacks, preview=preview, phone=phone)
        return self.backend.render_png_export(request, callbacks)

    def _web(self, request, callbacks, *, preview, phone=False):
        if phone:
            snapshot = request.render_snapshot
            request = replace(request, render_snapshot={
                **snapshot, "output_profile": {**snapshot["output_profile"], "htmlQuality": "smooth"}})
            metadata = self.active.metadata()
            callbacks["packing"] = lambda: self.event("phonePacking", metadata)
        elif not preview:
            self.active.desktop_html = request
        return self.backend.export_web(request, callbacks, include_paired_theme=not preview or phone)
