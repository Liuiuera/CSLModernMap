"""提交图像与单文件网页导出。兼容预览有独立的取消信号和文件生命周期。"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import threading

from . import file_jobs, render_inputs, tasks
from ..preview_scene import PreviewSceneBundle, prepare_source_signatures
from ..render_jobs import RegionPolicy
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


def png_job_inputs(self, request, transit_options=None):
    if getattr(request.context, "value", request.context) == "metro":
        raise ValueError("请从 RMP 工程编辑器导出已编辑工程")
    if request.render_snapshot:
        job = deepcopy(request.render_snapshot)
    else:
        job = self.capture_png_export_job(request.context, request.region, transit_options=transit_options)
    theme = request.theme_snapshot
    if theme.get("name"):
        job["style"] = theme["name"]
    if "data" in theme:
        job["ui"]["style_overrides"][job["style"]] = deepcopy(theme["data"])
    if request.layer_snapshot:
        job["layers"] = render_inputs.visible_layers(request.layer_snapshot)
        job["ui"]["text_enabled"] = bool(request.layer_snapshot.get("label"))
    return job


def render_png_export(self, request, callbacks=None, *, transit_options=None,
                      in_engine=False, file_result=False, preview_stop=None) -> bool:
    job = png_job_inputs(self, request, transit_options)
    if not job.get("file"):
        return False
    return self._submit_image_file_job(job, request.target, callbacks, preview_stop)


def interchange_job_inputs(self, request):
    from ..interchanges import InterchangeRequest

    layout = InterchangeRequest.from_mapping(request)
    job = self._build_job(layout.tile_size)
    job.update(kind="interchanges", request=layout, aa=automatic_antialias())
    job["layers"] = [key for key in request.get("layers", job["layers"]) if key != "watermark"]
    self._attach_poi_render_config(job, "normal_png")
    ui = job["ui"]
    ui["poi_names"] = bool(request.get("poi_names", ui.get("poi_names", True)))
    ui["text_enabled"] = bool(request.get("labels", ui.get("text_enabled", True)))
    return job


def render_interchanges(self, callbacks, *, request, target) -> bool:
    job = interchange_job_inputs(self, request)
    return self._submit_image_file_job(job, target, callbacks)


def unique_output_path(path) -> Path:
    target = candidate = Path(path)
    index = 2
    while candidate.exists():
        candidate = target.with_name(f"{target.stem}-{index}{target.suffix}")
        index += 1
    return candidate


def _web_destination(folder, city):
    name = city.strip() or "map"
    safe = "".join("_" if ch in '<>:"/\\|?*' else ch for ch in name)
    return unique_output_path(Path(folder) / f"{safe}_map.html")


def _web_range(backend, frozen, region):
    policy = frozen.get("region_policy")
    if "region" in frozen or policy:
        bounds = frozen.get("region")
    elif region is not None:
        bounds = tuple(getattr(region, "bounds", region))
    elif hasattr(backend, "range_n"):
        bounds, _, policy = backend._resolve_range()
    else:
        bounds = None
    return bounds, RegionPolicy.from_dict(policy) if policy else None


def _web_scene(backend, request, frozen, bounds, view):
    """复用同一会话的完整场景，底图或来源发生变化时独立编译。"""
    bundle = getattr(backend, "_preview_bundle", None)
    if getattr(backend, "_preview_bundle_session", None) is not backend.session:
        bundle = None
    data = request.theme_snapshot.get("data") if request else None
    style = options = None
    compile_full = bundle is None or getattr(bundle, "manifest", {}).get("completion") == "base"
    if bundle is None or isinstance(bundle, PreviewSceneBundle):
        style = backend._preview_style(data, profiles=frozen.get("preview_profiles"),
                                       visibility=frozen.get("poi_visibility_snapshot"))
        options = backend._preview_source_options(data, transit_options=view["options"] if view else None,
                                                  bounds=bounds or backend.world_rect())
        symbols = (not request or request.context.value != "transit") if backend.split_map_symbols else None
        theme = backend._preview_theme(style, options, symbols)
        if not compile_full:
            prepare_source_signatures(style, options)
            compile_full = bundle.manifest["sourceSignatures"] != options["sourceSignatures"]
    else:
        theme = backend.preview_theme(data) if request else backend.preview_theme()
    return {
        "bundle": bundle, "revision": bundle.revision if bundle is not None else backend._preview_revision,
        "style": style, "options": options, "theme": theme,
        "compile_session": backend.session.for_background_render() if compile_full else None,
    }


def web_job_inputs(self, request, region=None):
    frozen = request.render_snapshot if request else {}
    ui = frozen.get("ui", {})
    bounds, policy = _web_range(self, frozen, region)
    visibility = dict(request.layer_snapshot) if request and request.layer_snapshot else self.map_layer_visibility()
    if request and request.context.value == "transit":
        view = {"mode": "transit", "options": deepcopy(frozen["opts"])}
    elif "map_transport" in ui:
        view = {"mode": "map", "options": deepcopy(ui["map_transport"])}
    else:
        view = None

    return dict(
        document=getattr(self.session, "document", self.document), region=bounds, policy=policy,
        visibility=visibility, rotation=ui.get("rotation", getattr(self, "rotation", 0)), view=view,
        quality=frozen.get("output_profile", {}).get("htmlQuality", "standard"),
        **_web_scene(self, request, frozen, bounds, view))


def export_web(self, out_dir: str | None = None, callbacks: dict | None = None, *, region=None,
               target: str | Path | None = None, request=None) -> bool:
    if self.session is None or self._busy:
        return False
    folder = out_dir or self._output_dir
    handlers = dict(callbacks if callbacks is not None else self._callbacks or {})
    handlers.setdefault("error", lambda error: self._emit("error", error))
    task = file_jobs.web_job(
        self._post, handlers, threading.Event(), lambda: tasks.finish_render(self),
        target=lambda city: target or _web_destination(folder, city),
        **web_job_inputs(self, request, region))
    tasks.begin_render(self, task.thread, file_job=task)
    return task.start()
