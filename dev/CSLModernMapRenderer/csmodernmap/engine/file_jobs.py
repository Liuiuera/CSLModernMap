"""后台生成单文件，回到引擎线程后确认取消状态并原子交付。"""
from contextlib import ExitStack
from functools import cached_property
import logging
import os
from pathlib import Path
import tempfile
import threading

from .. import gui_render_worker as worker
from ..i18n import tr
from ..preview_scene import PreviewSceneCompiler
from . import mapping


class FileJob:
    def __init__(self, extension, writer, post, callbacks, stop, finish):
        self.extension = extension
        self.post = post
        self.callbacks = dict(callbacks or {})
        self.stop = stop
        self.finish = finish
        self.resources = ExitStack()
        self.temporary = None
        self.discarded = False
        self.writer = writer

    @cached_property
    def thread(self):
        name = "guir-web" if self.extension == "html" else f"winui-{self.extension}-render"
        return threading.Thread(target=self._run, name=name, daemon=True)

    def stage(self, target):
        self.target = Path(target)
        self.target.parent.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix=f".csl-{self.extension}-", dir=self.target.parent)
        name = self.target.name if self.extension == "html" else f"result.{self.extension}"
        self.output = Path(self.temporary.name) / name

    def start(self):
        try:
            self.thread.start()
        except Exception:
            try:
                self.resources.close()
            finally:
                self._cleanup()
                self.finish()
            raise
        return True

    def check_cancel(self):
        if self.stop.is_set():
            raise RuntimeError(tr("gui.error.export_cancelled"))

    def run_sync(self, *, overwrite):
        """在调用线程写出。目标不存在的约束必须在提交时仍然成立。"""
        try:
            with self.resources:
                result = self.writer(self)
                self.check_cancel()
                size = self.output.stat().st_size
                if overwrite:
                    os.replace(self.output, self.target)
                elif os.name == "nt":
                    os.rename(self.output, self.target)
                else:
                    os.link(self.output, self.target)
                return size, result
        finally:
            self._cleanup()

    def _run(self):
        # 先提交交付回调再释放场景。同步调度器也必须观察到相同顺序。
        with self.resources:
            try:
                self.check_cancel()
                result = self.writer(self)
            except Exception as exc:
                self.post(lambda error=exc: self._deliver(None, error))
            else:
                self.post(lambda: self._deliver(result, None))

    def discard(self):
        # 引擎关闭后调度器不再消费已排队的交付回调。
        self.discarded = True
        self.stop.set()
        self.thread.join()
        self._cleanup()

    def _cleanup(self):
        if self.temporary is not None:
            try:
                self.temporary.cleanup()
            except OSError:
                logging.getLogger(__name__).exception("Cannot clean up %s", self.temporary.name)

    def _deliver(self, result, error):
        if self.discarded:
            return
        web = self.extension == "html"
        if not web:
            self.finish()
        try:
            if self.stop.is_set():
                if cancelled := self.callbacks.get("cancelled"):
                    cancelled()
                return
            if error is None:
                try:
                    os.replace(self.output, self.target)
                except OSError as exc:
                    error = exc
            if error is not None:
                if failed := self.callbacks.get("error"):
                    failed(error)
                else:
                    logging.getLogger(__name__).error("Export failed", exc_info=error)
                return
            # 文件已提交，通知失败不能再发出第二个终态。
            try:
                if not web:
                    self.callbacks["file_done"](str(self.target), result)
                elif report := self.callbacks.get("web_result"):
                    report(str(self.target), result)
                elif done := self.callbacks.get("web_done"):
                    done(str(self.target))
            except Exception:
                logging.getLogger(__name__).exception("Export completed but notification failed: %s", self.target)
        finally:
            self._cleanup()
            if web:
                self.finish()


def image_job(job, target, session, post, callbacks, stop, finish, encode, *, preview):
    gif = job.get("export_format") == "GIF"
    frozen = not preview and "ui" in job
    content = mapping.freeze(job["ui"].get("poi_mapping_override")) if frozen else None

    def write(task):
        def progress(fraction, message, stage=None):
            task.check_cancel()
            if report := task.callbacks.get("progress"):
                post(lambda: report(float(fraction) * 100, message) if not stop.is_set() else None)

        local = job
        if frozen:
            path = task.resources.enter_context(mapping.materialize(content))
            local = {**job, "ui": {**job["ui"], "poi_mapping_override": path}}
        args = dict(session=session, progress=progress, check_cancel=task.check_cancel)
        if gif:
            return worker.write_growth_gif(local, task.output, **args)
        if local.get("kind") == "interchanges":
            result = worker.run_interchanges_task(local, **args)
        elif local.get("kind") == "transit":
            result = worker.run_transit_task(local, session=session, progress=progress)
        else:
            result = worker.run_render_task(local, **args)
        task.check_cancel()
        encode(result["image"], str(task.output))
        return result.get("stats") or {}

    task = FileJob("gif" if gif else "png", write, post, callbacks, stop, finish)
    # 路径不可写时，图像请求在报告已启动前就应失败。
    task.stage(target)
    return task


def web_job(post, callbacks, stop, finish, *, bundle, compile_session, style, options, revision,
            document, region, policy, target, theme, visibility, rotation, view, quality):
    frozen = compile_session is not None and "_poi_mapping_override" in style
    content = mapping.freeze(style["_poi_mapping_override"]) if frozen else None

    def write(task):
        from ..web_export_v2 import export_preview_bundle

        scene = bundle
        if compile_session is not None:
            local = style
            if frozen:
                path = task.resources.enter_context(mapping.materialize(content))
                local = {**style, "_poi_mapping_override": path}
            scene = PreviewSceneCompiler.compile_full(
                compile_session, local, revision, visibility=visibility,
                options={**options, "phase": "full", "check_cancel": task.check_cancel}, previous=bundle)
            if scene is not bundle:
                task.resources.callback(scene.close)
        bounds = region
        if policy:
            from ..cmm.document_view import MapDocumentView
            from ..spots import pick_region_for_policy
            bounds, _ = pick_region_for_policy(MapDocumentView(document), policy)
        task.check_cancel()
        city = getattr(document, "city_name", "") or ""
        task.stage(target(city))
        export_preview_bundle(scene, city, str(task.output), theme=theme, visibility=visibility,
                              region=bounds, rotation=rotation, view=view, navigation_enabled=True,
                              html_quality=quality)
        if task.post is None or task.callbacks.get("web_result"):
            return scene.manifest.get("roadOrder", {})

    task = FileJob("html", write, post, callbacks, stop, finish)
    if hasattr(bundle, "retain"):
        bundle.retain()
        task.resources.callback(bundle.release)
    return task
