"""地铁工程草稿和 Rail Map Generator 目录导出。"""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import NamedTuple

from .. import __version__
from .._paths import writable_dir
from ..external_edit import ExternalExportRequest, ExportSnapshot, export_rmg
from ..i18n import tr
from ..task_error import error_payload
from ..theme_contract import sanitize_theme_data
from ..view_settings import DEFAULT_VIEW_SETTINGS

_ANY_REQUEST = object()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class _Draft(NamedTuple):
    key: str
    job: dict
    request_id: str
    epoch: int

    def metadata(self):
        return {"requestId": self.request_id, "documentEpoch": self.epoch}


def _publish(directory, parent):
    candidate = parent / directory.name
    suffix = 2
    while os.path.lexists(candidate):
        candidate = parent / f"{directory.name}-{suffix}"
        suffix += 1
    return directory.rename(candidate)


class External:
    def __init__(self, backend, scheduler, epoch, event, callbacks, warnings):
        self.backend = backend
        self.scheduler = scheduler
        self.epoch = epoch
        self.event = event
        self.callbacks = callbacks
        self.warnings = warnings
        self.pending = None
        self._worker = None
        self._temporary = None
        self._stop = threading.Event()

    @property
    def busy(self):
        return self._worker is not None

    def commands(self):
        return {"prepareRmpProject": self.prepare, "renderMetro": self.retired}

    @staticmethod
    def retired(params):
        raise ValueError("原生地铁 PNG 已退役，请使用 RMP 工程编辑器生成与输出")

    def context(self):
        from ..external_edit.rmp_graph import RMP_GRAPH_VERSION
        saved = self.backend.transit_options(True)
        keys = ("types", "line_ids", "merge_enabled", "merge_range", "spacing",
                "schematic_water", "water_smoothing", "facilities_enabled", "metro_edits")
        options = {k: deepcopy(saved[k]) for k in keys if k in saved}
        diagram = {**DEFAULT_VIEW_SETTINGS["metro"]["diagram"], **saved.get("schematic_options", {})}
        options["schematic_options"] = {
            k: diagram[k] for k in ("adaptive_scale", "adaptive_strength", "bend_mode")}
        job = {"file": self.backend.source_file, "opts": options}
        return _digest({"rmpGraphVersion": RMP_GRAPH_VERSION, "job": job}), job

    def draft(self, key, job):
        from ..external_edit.rmp_graph import build_editor_draft, RMP_COMMIT, RMP_GRAPH_VERSION
        backend = self.backend
        if backend.last_rmp_snapshot is None:
            raise ValueError("尚未生成 RMP 工程草稿")
        warnings = self.warnings()
        project = build_editor_draft(backend.last_rmp_snapshot, warnings=warnings)
        source = Path(job["file"]).resolve()
        with source.open("rb") as stream:
            fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
        target = writable_dir() / "rmp_projects" / fingerprint / (key + ".rmp.json")
        stats = backend.last_diagnostics.get("stats", {}).get("transit_layout", {})
        metadata = {
            "cityName": backend.city_info.get("name", "map"), "warnings": warnings,
            "sourceFingerprint": fingerprint, "settingsFingerprint": key,
            "rmpCommit": RMP_COMMIT, "sourceFile": str(source),
            "generatorVersion": f"{__version__}/rmp-{RMP_GRAPH_VERSION}",
            "needsVisualAdjustment": bool(stats.get("needs_visual_adjustment", False)),
            "layoutFingerprint": _digest(project["cmmDraft"]),
        }
        return {"projectId": key, "sourceFile": str(source), "defaultPath": str(target),
                "project": project, "metadata": metadata}

    def prepare(self, params):
        backend = self.backend
        if not backend.has_document:
            raise ValueError("请先打开地图")
        if self.pending or self.busy or backend.busy or backend.local_render_active:
            raise ValueError("当前正在生成地图，请稍后打开编辑器")
        task = _Draft(*self.context(), str(params["requestId"]), self.epoch())
        self.pending = task
        # 后端完成时回调仍可能在调度队列里。重试即使复用请求编号也只接收自己的结果。
        callbacks = self._draft_callbacks = dict(self.callbacks())
        callbacks["rmp_done"] = lambda: self.done() if self.pending is task else None
        callbacks["error"] = lambda exc: self.failed(exc) if self.pending is task else None
        try:
            if not backend.generate_rmp_in_engine(task.job, callbacks):
                raise ValueError("无法启动地铁编辑快照生成")
        except Exception:
            self._take()
            raise
        return {"started": True}

    def _take(self):
        task, self.pending = self.pending, None
        if task:
            # 后端继续用这份回调字典，恢复非工程任务的错误处理。已入队的回调仍绑定原任务。
            self._draft_callbacks.update(self.callbacks())
        return task

    def failed(self, error):
        task = self._take()
        if not task:
            return False
        self.event("rmpProjectError", error_payload(error, operation="metro", stage="rmp", **task.metadata()))
        return True

    def done(self):
        task = self._take()
        if not task:
            return
        if task.epoch != self.epoch():
            self.event("rmpProjectError", {**task.metadata(), "category": "stale",
                                           "message": "源地图已改变，请重新打开编辑器"})
            return
        try:
            draft = self.draft(task.key, task.job)
        except Exception as exc:
            self.event("rmpProjectError", error_payload(exc, operation="metro", stage="rmpDraft", **task.metadata()))
        else:
            self.event("rmpProjectReady", {**task.metadata(), "draft": draft})

    def cancel_rmp(self, request_id=_ANY_REQUEST):
        task = self.pending
        if not task or (request_id is not _ANY_REQUEST and (task.request_id != request_id or task.epoch != self.epoch())):
            return False
        self._take()
        self.backend.cancel_rmp_generation()
        self.event("rmpProjectError", {**task.metadata(), "cancelled": True,
                                       "category": "cancelled", "message": "已取消编辑工程生成"})
        return True

    def start(self, request, state, callbacks, finish):
        if request.format != "RMG" or request.context.value != "metro":
            raise ValueError("请从 RMP 工程编辑器导出已编辑工程")
        backend = self.backend
        if backend.session is None:
            raise RuntimeError(tr("ui.winui_engine._start_external_project_export.ae3f8c8a07"))
        root = Path(request.target or request.output_dir)
        snapshot = ExportSnapshot.capture(backend.session)
        project = ExternalExportRequest(root, theme_id=backend.theme_stem,
                                        theme=sanitize_theme_data(backend.current_style_data()),
                                        line_ids=backend.transit_options(True).get("line_ids"))
        stop = self._stop = threading.Event()

        def write():
            try:
                root.mkdir(parents=True, exist_ok=True)
                self._temporary = tempfile.TemporaryDirectory(prefix=".csl-rmg-", dir=root)
                staged = replace(project, output_root=Path(self._temporary.name))
                result = export_rmg(snapshot, staged, check_cancel=stop.is_set)
            except Exception as exc:
                self.scheduler.call_soon(lambda error=exc: publish(error=error))
            else:
                self.scheduler.call_soon(lambda: publish(result))

        def publish(result=None, error=None):
            if self._worker is not worker:
                return
            cancelled = stop.is_set() or state.document_epoch != self.epoch()
            try:
                try:
                    if not cancelled and error is None:
                        directory = _publish(result.directory, root)
                finally:
                    self._release()
            except OSError as exc:
                error = exc
            if cancelled:
                callbacks["cancelled"]()
            elif error is not None:
                callbacks["error"](error)
            else:
                try:
                    self.event("externalExportDone", {
                        **state.metadata(), "directory": str(directory), "kind": "rmg",
                        "warnings": list(result.warnings), "skippedLineCount": result.skipped_line_count,
                        "exportedLineCount": sum(p.name.endswith(".rmg.json") for p in result.files),
                    })
                finally:
                    finish(state)

        worker = threading.Thread(target=write, daemon=True, name="external-rmg")
        self._worker = worker
        try:
            worker.start()
        except RuntimeError:
            self._worker = None
            raise
        self.event("busy", {"value": True})
        callbacks["progress"](10, tr("gui.external.preparing"))
        callbacks["progress"](35, tr("gui.external.writing"))
        return True

    def _release(self):
        self._worker = None
        temporary, self._temporary = self._temporary, None
        if temporary is not None:
            temporary.cleanup()

    def cancel_rmg(self):
        self._stop.set()

    def reset(self):
        self.cancel_rmg()
        self.cancel_rmp()

    def close(self):
        self.pending = None
        self.cancel_rmg()
        if self._worker is not None:
            self._worker.join()
            self._release()
