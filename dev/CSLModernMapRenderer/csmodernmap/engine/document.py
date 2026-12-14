"""城市会话的读取、交接、离开与地图统计。"""
from __future__ import annotations

import json
import math
from pathlib import Path
import threading
import traceback

from . import tasks
from ..cmm.file_format import file_warnings
from ..cmm.session import DocumentSession
from ..i18n import tr
from ..performance import PerformanceRecorder, default_log_path, perf_span
from ..task_error import TaskFailure, capture_error


def document_snapshot(self):
    from ..map_extent import document_game

    return {
        "hasDocument": self.has_document,
        "outsideTerrainAvailable": self.can_preview_outside_terrain(),
        "previewOutsideTerrain": self.preview_outside_terrain,
        "satelliteAvailable": getattr(self.document, "_satellite_info", None) is not None,
        "sourceGame": document_game(self.document),
        "sourceFile": self.source_file,
        "cityInfo": dict(self.city_info),
        "stats": dict(self.statistics.result),
        "recentFiles": list(self._recent_files),
    }


def city_info(document):
    from ..traffic import ensure_snapshot

    metadata = getattr(document, "metadata", None)
    try:
        counters = dict(getattr(metadata, "counters", None) or {})
    except (TypeError, ValueError):
        counters = {}

    def count(key):
        return len(getattr(document, key, ()) or ()) or int(counters.get(key) or 0)

    traffic = ensure_snapshot(getattr(document, "traffic", None))
    name = (getattr(document, "city_name", "") or "").strip()
    return {
        "name": name or tr("ui.guir_backend._extract_city_info.ec7227d6cd"),
        "fileWarnings": file_warnings(document),
        "generated": getattr(metadata, "exported_at", "") or "—",
        "buildings": count("buildings"), "districts": count("districts"),
        "transports": count("transit_lines"), "segments": count("networks"),
        "nodes": count("nodes"), "parks": int(counters.get("parks") or 0),
        "forests": len(getattr(document, "forests", ()) or ()),
        "traffic": len(traffic.segments) if traffic and getattr(traffic, "segments", None) else -1,
    }


def open_diagnostics(path):
    recorder = PerformanceRecorder(label="gui-webgl-preview", metadata={
        "kind": "open-to-first-frame", "archive": str(Path(path).resolve())})
    return recorder, default_log_path("gui-webgl-preview-open")


def _read_failure(error, path, diagnostics):
    if diagnostics:
        recorder, target = diagnostics
        recorder.update_metadata(outcome="error", error=str(error))
        try:
            recorder.write_json(target)
        except OSError:
            traceback.print_exc()
    if isinstance(error, json.JSONDecodeError):
        data = capture_error(error, stage="readCityFile")
        data.update(category="city_json", inputSource=path, line=error.lineno,
                    column=error.colno, position=error.pos)
    else:
        data = capture_error(error, stage="openDocument")
    data.setdefault("operation", "open")
    return TaskFailure(data)


class _Superseded(Exception):
    pass


class ReadTask(threading.Thread):
    """取消同时阻止正在解析的任务和已排队的结果。"""

    def __init__(self, path, loader, post, progress, finish, diagnostics):
        super().__init__(name="guir-open", daemon=True)
        self.path = path
        self.loader = loader
        self.post = post
        self.progress = progress
        self.finish = finish
        self.diagnostics = diagnostics
        self.cancelled = threading.Event()

    def _deliver(self, callback, *args):
        if self.cancelled.is_set():
            raise _Superseded
        if callback:
            def deliver():
                if not self.cancelled.is_set():
                    callback(*args)
            self.post(deliver)

    def _progress(self, fraction, message):
        self._deliver(self.progress, fraction * 20, tr("gui.status.parsing", msg=message))

    def run(self):
        try:
            with perf_span(self.diagnostics[0] if self.diagnostics else None, "preview.load.document"):
                document = self.loader(self.path, progress=self._progress, validate=False)
            self._deliver(self.progress, 20, tr("gui.progress.convert_data"))
            session = DocumentSession(document=document)
            info = city_info(document)
        except _Superseded:
            return
        except Exception as exc:
            if self.cancelled.is_set():
                return
            traceback.print_exc()
            result = (None, None, _read_failure(exc, self.path, self.diagnostics))
        else:
            result = (session, info, None)
        self.post(lambda: self.finish(*result) if not self.cancelled.is_set() else None)


def open_file(self, path, callbacks, *, loader, before_replace, on_read_error) -> bool:
    path = str(path)
    if callbacks is not None:
        self._callbacks = callbacks
    handlers = dict(self._callbacks or {})
    failed = handlers.get("error") if on_read_error is None else on_read_error
    diagnostics = open_diagnostics(path) if self.performance_diagnostics_enabled else None
    self.invalidate_preview_compile()
    self.cancel_document_open()

    def finish(session, info, error):
        self._open_thread = None
        if error is not None:
            if failed:
                failed(error)
            return
        try:
            if before_replace:
                before_replace()
            self._install_document(path, session, info)
            if meta := handlers.get("meta"):
                meta(dict(info), "open")
        except Exception as exc:
            if not failed:
                raise
            failed(exc)
            return

        # 城市已经可用，预览失败只通知场景回调。
        try:
            self.compile_preview_scene(handlers, _diagnostics=diagnostics, _opening=True)
        except Exception as exc:
            report = handlers.get("scene_error", handlers.get("error"))
            if not report:
                raise
            report(exc)

    self._open_thread = ReadTask(path, loader, self._post, handlers.get("progress"),
                                 finish, diagnostics)
    self._open_thread.start()
    return True


def cancel_document_open(self) -> bool:
    task = self._open_thread
    if task is None:
        return False
    task.cancelled.set()
    self._open_thread = None
    return True


def set_session(backend, path, session, info):
    backend.source_file = path
    backend.session = session
    backend.document = session.document if session is not None else None
    backend.city_info = info
    backend.statistics = Statistics()
    backend._transit_line_catalog_cache = None


def install_document(self, path, session, info):
    self.cancel_rmp_generation()
    try:
        self._switch_settings_dir_for_city(path)
        self._record_recent(path)
    except (OSError, ValueError, TypeError, KeyError) as error:
        info.setdefault("fileWarnings", []).append(str(error))
    self._output_dir = str(Path(path).resolve().parent)
    set_session(self, path, session, info)
    self.preview_outside_terrain = self.layer_visibility["satellite"] = False
    self._style_editor_regions = {}
    self.reset_region_selection()


def leave_document(self) -> None:
    self.cancel_document_open()
    if self._preview_build is not None:
        self.invalidate_preview_compile()
    else:
        self._finish_preview_diagnostics(self._preview_revision, "stale")
    self._suspended_artwork_session = self._pending_preview = None

    tasks.cancel_render(self)

    self._preview_bundle = self._preview_bundle_session = None
    self._preview_server.clear_bundles()
    set_session(self, None, None, {})
    self._map_line_ids = self._transit_line_ids = None
    self._preview_map_transport = True
    self.last_rmp_snapshot = None
    self.last_diagnostics = {}


def _edges(points, *, closed=False):
    iterator = iter(points)
    first = previous = next(iterator, None)
    for point in iterator:
        yield previous, point
        previous = point
    if closed and first is not None:
        yield previous, first


def map_statistics(document, info, catalog):
    networks = getattr(document, "networks", ()) or ()
    buildings = getattr(document, "buildings", ()) or ()
    road = sum(math.hypot(float(b.x) - float(a.x), float(b.z) - float(a.z))
               for segment in networks if getattr(segment, "is_road", False)
               for a, b in _edges(segment.geometry.points))
    area = sum(abs(sum(float(a.x) * float(b.z) - float(b.x) * float(a.z)
                       for a, b in _edges(building.footprint.points, closed=True))) / 2
               for building in buildings if getattr(building, "parent_id", None) is None)
    return {
        "available": True, "name": str(info.get("name") or ""),
        "buildings": int(info.get("buildings") or len(buildings)),
        "roadMeters": road, "builtArea": area,
        "transitMeters": sum(float(row.get("length_m") or 0) for row in catalog),
        "districts": int(info.get("districts") or len(getattr(document, "districts", ()) or ())),
        "regions": int(info.get("parks") or 0),
    }


class Statistics:
    def __init__(self):
        self.result = {"available": False}
        self.pending = False

    def request(self, session, info, build_catalog, current, post, publish):
        if session is None or self.pending or self.result["available"]:
            return self.result

        def check():
            if session is not current():
                raise InterruptedError

        def commit(stats, catalog):
            self.pending = False
            if session is current():
                self.result = stats
                publish(stats, catalog)

        def calculate():
            try:
                catalog = build_catalog(session.for_background_render(), check_cancel=check)
                check()
                stats = map_statistics(session.document, info, catalog)
            except InterruptedError:
                return
            except Exception:
                traceback.print_exc()
                post(lambda: setattr(self, "pending", False))
            else:
                post(lambda: commit(stats, catalog))

        self.pending = True
        threading.Thread(target=calculate, name="map-statistics", daemon=True).start()
        return self.result


def request_statistics(self, publish, build_catalog):
    def ready(stats, catalog):
        self._transit_line_catalog_cache = catalog
        publish(stats)

    return self.statistics.request(self.session, dict(self.city_info or {}), build_catalog,
                                   lambda: self.session, self._post, ready)
