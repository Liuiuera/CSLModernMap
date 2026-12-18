"""输出面板设置及预览、制图、导出共用的作业快照。"""
from copy import deepcopy
from dataclasses import replace

from ..export_region import clip_bounds
from ..i18n import tr
from ..map_extent import document_city_bounds
from ..output_profiles import (OUTPUT_PROFILE_TARGETS, OutputProfileValidationError,
                               default_output_profile, legacy_pixels, update_output_profile)
from ..poi_profiles import canonical_profile_target, default_poi_profile, policy_target
from ..theme_contract import sanitize_theme_data
from ..ui_contracts import ContextMode, RenderRegion
from .render_inputs import export_bounds


def format_capabilities(context, *, growth=False):
    if context == ContextMode.METRO:
        # 编辑器直接保存工程和图像。引擎只从城市线路生成 RMG 目录。
        return {"RMG": dict(targetKind="directory", outputProfileTarget=None, outputFields=[],
                            showsRange=False, showsPoiProfile=False)}
    target = "transit_png" if context == ContextMode.TRANSIT else "normal_png"
    png = dict(targetKind="file", outputProfileTarget=target,
               outputFields=["size", "rotation", "elementScale"],
               showsRange=True, showsPoiProfile=True)
    if context == ContextMode.NORMAL and growth:
        from ..city_growth import GROWTH_GIF_DEFAULT_SIZE, GROWTH_GIF_SIZES
        gif = dict(png, outputFields=["size", "rotation"], sizePresets=GROWTH_GIF_SIZES,
                   defaultSize=GROWTH_GIF_DEFAULT_SIZE)
        return {"PNG": png, "GIF": gif}
    html = dict(png, outputFields=["rotation", "htmlQuality"], showsPoiProfile=False)
    return {"PNG": png, "HTML": html}


def _profile_target(value):
    target = str(value)
    if target not in OUTPUT_PROFILE_TARGETS:
        raise ValueError(f"unknown output profile target: {target!r}")
    return target


class GrowthUnavailable(ValueError):
    """当前地图或视图不支持城市发展导出。"""


class Output:
    def __init__(self, backend, epoch, require_epoch):
        self.backend = backend
        self.epoch = epoch
        self.require_epoch = require_epoch

    def commands(self):
        return {"getExportProfile": self.profile, "resetProfileFields": self.reset_fields,
                "setOutputOption": self.set_option}

    def settings(self):
        profile = self.backend.get_output_profile("normal_png")
        return {key: profile[key] for key in ("size", "rotation", "aa")}

    def reset_fields(self, params):
        self.require_epoch(params)
        kind = str(params.get("kind", ""))
        keys = params.get("keys")
        if not isinstance(keys, list) or any(not isinstance(key, str) for key in keys):
            raise ValueError("profile reset keys must be an array of field paths")
        if kind != "output":
            raise ValueError("profile reset kind must be 'output'")
        target = _profile_target(params.get("target", ""))
        defaults = default_output_profile(target)
        if not set(keys) <= defaults.keys():
            raise ValueError("reset keys include fields outside the visible profile")
        # 重置尺寸时保留未选中的元素倍率，传整份配置以免触发同比缩放。
        updated = self.backend.get_output_profile(target)
        updated.update((key, defaults[key]) for key in keys)
        profile = self.backend.set_output_profile(target, updated)
        return {"kind": kind, "target": target, "profile": profile}

    def set_option(self, params):
        backend = self.backend
        key, value = str(params["key"]), params["value"]
        if "profileTarget" in params:
            self.require_epoch(params)
            if not backend.has_document:
                raise RuntimeError(tr("ui.winui_engine.dispatch.ae3f8c8a07"))
            target = _profile_target(params["profileTarget"])
            if key not in {"size", "rotation", "htmlQuality", "elementScale"}:
                raise ValueError(f"unknown output profile field: {key}")
            changes = {key: value}
            if key == "size" and params.get("elementScale") is not None:
                changes["elementScale"] = params["elementScale"]
            profile = backend.set_output_profile(target, changes)
            return {"profileTarget": target, "profile": profile}

        if key == "size":
            backend.set_output_profile("normal_png", {"size": legacy_pixels(value)})
        elif key == "rotation":
            backend.set_rotation(value)
        elif key == "rotationDelta":
            if "documentEpoch" in params:
                self.require_epoch(params)
            backend.set_rotation((backend.rotation + value) % 360)
        else:
            raise ValueError(f"unknown output option: {key}")
        return self.settings()

    def profile(self, params):
        backend = self.backend
        context = ContextMode(params.get("context", "normal"))
        stage = params.get("growthStage")
        formats = format_capabilities(context, growth=stage is not None)
        profile = {
            "formats": list(formats), "formatCapabilities": formats,
            "context": context.value, "cityName": backend.city_info.get("name", "map"),
            "documentEpoch": self.epoch(), "outputDir": backend.output_dir,
        }
        if context == ContextMode.METRO:
            return profile

        target = formats["PNG"]["outputProfileTarget"]
        if params.get("profileTarget", target) != target:
            raise ValueError("Export profile target does not match the selected context")
        if stage is not None:
            from ..city_growth import validate_stage
            validate_stage(stage)
        if backend.has_document:
            output = backend.get_output_profile(target)
            profile["poiProfile"] = backend.get_poi_profile(target)
        else:
            output = default_output_profile(target)
            profile["poiProfile"] = default_poi_profile(target)
        profile["output"] = {"format": "PNG", **output,
                             "bounds": list(document_city_bounds(backend.document)), "rangeSource": "city"}
        return profile

    def normalize_region(self, raw_region):
        if raw_region is None:
            return None
        region = raw_region if isinstance(raw_region, RenderRegion) else RenderRegion.from_dict(raw_region)
        source = "city" if region.source in ("map", "full_city") else region.source
        if source not in ("city", "selection", "random_spot", "custom"):
            raise ValueError(f"unknown export region source: {source!r}")
        bounds = clip_bounds(region.bounds, self.backend.world_rect())
        if source == region.source and bounds == region.bounds:
            return region
        return RenderRegion(bounds, source, region.output_size)

    def _output_settings(self, params, capability, output_format, draft_rotation):
        target = capability["outputProfileTarget"]
        raw = params.get("output") or {}
        if not isinstance(raw, dict):
            raise ValueError("output snapshot must be an object")
        if params.get("profileTarget", target) != target:
            raise ValueError("export profile target does not match the selected context")
        changes = {key: raw[key] for key in capability["outputFields"] if key != "rotation" and key in raw}
        if output_format == "GIF":
            size = raw.get("size", capability["defaultSize"])
            if type(size) is not int or size not in capability["sizePresets"]:
                raise OutputProfileValidationError("GIF size must match a supported preset")
            changes["size"] = size
        output = update_output_profile(self.backend.get_output_profile(target), changes, target)
        quick = params.get("quickPng", False)
        if type(quick) is not bool or quick and output_format != "PNG":
            raise ValueError("quickPng requires a PNG export and a boolean value")
        if quick:
            output["aa"] = False
        # 普通导出沿用地图方向，草稿有独立画布方向。
        output["rotation"] = self.backend.rotation if draft_rotation is None else draft_rotation
        return output

    def capture_request(self, request, params, *, capability=None, request_id=None, prepare_satellite=True):
        job, theme, layers = self.capture(request.context, request.format, {**params, "region": request.region},
                                          capability=capability, prepare_satellite=prepare_satellite)
        job.update(export_context=request.context.value, export_format=request.format,
                   export_target=request.target, request_id=request_id)
        return replace(request, layer_snapshot=layers, render_snapshot=job,
                       theme_snapshot={"name": self.backend.theme_stem, "data": theme})

    def capture(self, context, output_format, params, *, preview=False, frozen_profile=None,
                capability=None, draft_rotation=None, prepare_satellite=True):
        if context == ContextMode.METRO:
            raise ValueError("请从 RMP 工程编辑器导出已编辑工程")
        backend = self.backend
        raw_stage = params.get("growthStage")
        growth = raw_stage is not None or output_format == "GIF"
        if capability is None:
            capability = format_capabilities(context, growth=growth)[output_format]
        output = self._output_settings(params, capability, output_format, draft_rotation)
        stage = 100
        if growth:
            from ..city_growth import GrowthIndex, stage_visibility, validate_playback, validate_stage
            if raw_stage is not None:
                stage = validate_stage(raw_stage)
            if output_format == "GIF":
                playback = validate_playback(params.get("growthPlayback"))
                stage = playback[0]
            if (context != ContextMode.NORMAL or output_format not in ("PNG", "GIF")
                    or not GrowthIndex.for_session(backend.session).available):
                raise GrowthUnavailable("City growth export requires a city map with construction order data")
        region = params.get("region") if capability["showsRange"] else None
        if region is not None and not isinstance(region, RenderRegion):
            region = self.normalize_region(region)

        visibility = backend.poi_visibility_snapshot()
        if context == ContextMode.TRANSIT:
            layers = {**backend.layer_visibility, "poi": any(visibility["icons"].values())}
        else:
            layers = backend.map_layer_visibility()
        target = capability["outputProfileTarget"]
        view = canonical_profile_target(target)
        if "previewSizing" in params:
            raise ValueError("previewSizing is retired; use elementScale")
        if output_format == "HTML":
            # 网页沿用两个预览视图的策略，方向和画质在提交时固定。
            style = backend.current_style_data()
            transit = context == ContextMode.TRANSIT
            options = (backend.transit_options(style=style) if transit
                       else backend.map_transit_options(render=True, style=style))
            profiles = {key: backend.get_poi_profile(policy_target("preview", key))
                        for key in ("normal", "transit")}
            if frozen_profile is not None:
                profiles[view] = deepcopy(frozen_profile)
            return {
                "region": export_bounds(backend.document, region),
                "output_profile": {"rotation": output["rotation"], "htmlQuality": output["htmlQuality"]},
                "view": {"mode": "transit" if transit else "map", "options": deepcopy(options)},
                "preview_profiles": profiles, "poi_visibility_snapshot": visibility,
                "document_epoch": self.epoch(),
            }, sanitize_theme_data(style), layers

        poi_target = policy_target("preview" if preview else "png", view)
        job = backend.build_png_export_job(
            target, region, output,
            poi_profile=frozen_profile, poi_visibility_snapshot=visibility, poi_profile_target=poi_target,
            include_satellite=stage == 100 and prepare_satellite and output_format != "HTML")
        job.update(output_profile=output, poi_visibility_snapshot=visibility,
                   profile_target=target, poi_profile_target=poi_target)

        identity = backend.theme_stem
        job["style"] = identity
        overrides = job["ui"].setdefault("style_overrides", {})
        theme = sanitize_theme_data(overrides.get(identity) or backend.current_style_data())
        overrides[identity] = theme if draft_rotation is not None else deepcopy(theme)
        if growth:
            from .render_inputs import visible_layers
            layers = stage_visibility(layers, stage)
            job["layers"] = visible_layers(layers)
            job["growthStage"] = stage
        if output_format == "GIF":
            job["growthPlayback"] = playback
        job["document_epoch"] = self.epoch()
        return job, theme, layers
