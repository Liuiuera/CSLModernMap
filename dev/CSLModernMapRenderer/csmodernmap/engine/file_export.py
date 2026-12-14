"""提交图像与单文件网页导出。兼容预览有独立的取消信号和文件生命周期。"""
from __future__ import annotations

from copy import deepcopy
import threading

from . import file_jobs, render_inputs, tasks
from ..preview_scene import prepare_source_signatures
from ..system_info import automatic_antialias


def submit_image(backend, job, target, callbacks, preview_stop, encode):
    preview = preview_stop is not None
    if backend.session is None or (not preview and (backend.busy or backend.local_render_active)):
        return False
    session = backend.session.for_background_render()
    stop = preview_stop if preview else threading.Event()

    def finish():
        if preview:
            backend._preview_image_jobs.discard(task)
        else:
            tasks.finish_render(backend)

    task = file_jobs.image_job(job, target, session, backend._post, callbacks, stop, finish,
                               encode, preview=preview)
    if preview:
        backend._preview_image_jobs.add(task)
    else:
        tasks.begin_render(backend, task.thread, file_job=task)
    return task.start()


def render_png_export(self, request, callbacks=None, *, transit_options=None, preview_stop=None) -> bool:
    if getattr(request.context, "value", request.context) == "metro":
        raise ValueError("请从 RMP 工程编辑器导出已编辑工程")
    if request.render_snapshot:
        job = deepcopy(request.render_snapshot)
    else:
        job = self.capture_png_export_job(request.context, request.region, transit_options=transit_options)
    if not job.get("file"):
        return False
    theme = request.theme_snapshot
    if theme.get("name"):
        job["style"] = theme["name"]
    if "data" in theme:
        job["ui"]["style_overrides"][job["style"]] = deepcopy(theme["data"])
    if request.layer_snapshot:
        job["layers"] = render_inputs.visible_layers(request.layer_snapshot)
    return self._submit_image_file_job(job, request.target, callbacks, preview_stop)


def interchange_job_inputs(self, request):
    from ..interchanges import InterchangeRequest

    layout = InterchangeRequest.from_mapping(request)
    job = self._build_job(layout.tile_size)
    job.update(kind="interchanges", request=layout, aa=automatic_antialias())
    job["layers"] = [key for key in request.get("layers", job["layers"]) if key != "watermark"]
    self._attach_poi_render_config(job, "normal_png")
    ui = job["ui"]
    if not request.get("poi_names", True):
        visibility = ui["poi_visibility_snapshot"]
        visibility["names"] = dict.fromkeys(visibility["names"], False)
    ui["text_enabled"] = bool(request.get("labels", ui.get("text_enabled", True)))
    return job


def render_interchanges(self, callbacks, *, request, target) -> bool:
    job = interchange_job_inputs(self, request)
    return self._submit_image_file_job(job, target, callbacks)


def _web_scene(backend, request):
    """复用同一会话的完整场景，底图或来源发生变化时独立编译。"""
    bundle = backend._preview_bundle if backend._preview_bundle_session is backend.session else None
    data = request.theme_snapshot["data"]
    frozen = request.render_snapshot
    style = backend._preview_style(data, profiles=frozen["preview_profiles"],
                                   visibility=frozen["poi_visibility_snapshot"])
    bounds = tuple(frozen["region"])
    options = backend._preview_source_options(data, transit_options=frozen["view"]["options"], bounds=bounds)
    symbols = frozen["view"]["mode"] == "map" if backend.split_map_symbols else None
    theme = backend._preview_theme(style, options, symbols)
    compile_full = bundle is None or bundle.manifest.get("completion") == "base"
    if not compile_full:
        prepare_source_signatures(style, options)
        compile_full = bundle.manifest["sourceSignatures"] != options["sourceSignatures"]
    return {
        "bundle": bundle, "revision": bundle.revision if bundle is not None else backend._preview_revision,
        "style": style, "options": options, "theme": theme, "region": bounds,
        "compile_session": backend.session.for_background_render() if compile_full else None,
    }


def web_job_inputs(self, request):
    frozen = request.render_snapshot
    output = frozen["output_profile"]
    return dict(document=self.session.document, target=request.target,
                visibility=request.layer_snapshot, rotation=output["rotation"], view=frozen["view"],
                quality=output["htmlQuality"], **_web_scene(self, request))


def export_web(self, request, callbacks) -> bool:
    if self.session is None or self._busy:
        return False
    task = file_jobs.web_job(
        self._post, callbacks, threading.Event(), lambda: tasks.finish_render(self),
        **web_job_inputs(self, request))
    tasks.begin_render(self, task.thread, file_job=task)
    return task.start()
