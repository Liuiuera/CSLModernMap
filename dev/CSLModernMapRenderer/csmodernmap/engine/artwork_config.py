"""制图草稿的画布、主题、底图依赖及编辑器偏好。"""
from copy import deepcopy
import logging

from .transit_data import transport_sizes
from ..artwork import MAX_EDGE
from ..export_region import OUTPUT_ROTATIONS, dimensions_from_spans, oriented_spans
from ..i18n import tr
from ..map_extent import document_city_bounds
from ..pixel_sizes import is_pixel_theme, number, resolve
from ..poi_profiles import patch_poi_profile, policy_target
from ..preview_scene import preview_source_signatures
from ..render_jobs import artwork_from_canvas
from ..ui_contracts import ContextMode


_DENSITY = ("density_enabled", "density_tier")


def artwork_preferences(backend, kind):
    saved = backend._setting("artwork_preferences", {})
    prefs = deepcopy(saved.get(kind, {}))
    if backend.source_file and prefs.get("sourceFile") == backend.source_file:
        return prefs
    # 画布参数可跨图复用，选区与线路编号只对原图有效。
    if "region" in prefs:
        prefs["region"] = None
    prefs.get("transitChanges", {}).pop("line_ids", None)
    return prefs


def save_artwork_preferences(backend, kind, preferences):
    values = backend._settings["values"].copy()
    values["artwork_preferences"] = {**values.get("artwork_preferences", {}), kind: deepcopy(preferences)}
    # 写入失败时仍保留本次编辑，下次保存草稿时重试。
    backend._settings["values"] = values
    detail = ""
    try:
        if not backend._theme_migration_aborted and backend._write_settings(values):
            backend.artwork_preferences_warning = ""
            return True
    except OSError as error:
        detail = f" ({error})"
    message = tr("gui.artwork.preferences_not_saved")
    if backend.artwork_preferences_warning != message:
        logging.getLogger(__name__).warning("%s%s", message, detail)
    backend.artwork_preferences_warning = message
    return False


def _canvas(config, rotation):
    output = config["output"]
    return {"longEdge": output["size"], "rotation": rotation, "elementScale": output["elementScale"]}


class Config:
    def __init__(self, backend, epoch, output):
        self.backend = backend
        self.epoch = epoch
        self.output = output

    def geometry(self, params):
        rotation = params["rotation"]
        pixels, previous = params["pixels"], params["previousEdge"]
        axis = params["axis"]
        if (type(rotation) is not int or rotation not in OUTPUT_ROTATIONS
                or axis not in ("width", "height", "longEdge")
                or any(type(n) is not int or not 1 <= n <= MAX_EDGE for n in (pixels, previous))):
            raise ValueError("Invalid artwork canvas dimensions")
        region = self.output.normalize_region(params.get("region"))
        bounds = region.bounds if region else document_city_bounds(self.backend.document)
        spans = oriented_spans(bounds, rotation)
        edge = pixels
        if axis != "longEdge":
            span = spans[0] if axis == "width" else spans[1]
            edge = round(pixels / (span / max(spans)))
            if edge > MAX_EDGE:
                raise ValueError("Invalid artwork base long edge")
        scale = number(params["elementScale"], "elementScale", positive=True) * (edge / previous)
        return {"longEdge": edge, "elementScale": number(scale, "elementScale", positive=True),
                "size": dimensions_from_spans(spans, edge),
                "presets": [{"edge": value, "size": dimensions_from_spans(spans, value)}
                            for value in (2048, 4096, 8192)]}

    def closeup(self, params, draft):
        epoch = self.epoch()
        if (draft is None or draft["epoch"] != epoch
                or self.backend.document is None or self.backend.session is None):
            raise RuntimeError("No city draft is active")
        if not isinstance(params.get("section"), str):
            raise ValueError("Invalid closeup section")
        for key in ("roadLevel", "labelType"):
            if params.get(key) is not None and not isinstance(params[key], str):
                raise ValueError(f"Invalid closeup {key}")
        from ..city_artwork_closeup import city_artwork_closeup
        bounds = city_artwork_closeup(self.backend.session, draft["job"], params["section"],
                                      road_level=params.get("roadLevel"), label_type=params.get("labelType"))
        return {"documentEpoch": epoch, "bounds": list(bounds) if bounds is not None else None}

    def build(self, params, previous=None):
        if previous is None:
            kind = params.get("kind", "normal")
            prefs = self.backend.artwork_preferences(kind)
            if not self.backend.split_map_symbols:
                prefs.pop("poiDensity", None)
            params = {**prefs, **params}
            config = {"output": {"size": 4096}, "region": None, "transitChanges": prefs.get("transitChanges", {})}
        else:
            kind = previous["job"]["kind"]
            prior = previous["params"]
            config = {**prior, "output": prior["output"].copy(),
                      "transitChanges": prior.get("transitChanges", {}).copy()}

        output = config["output"]
        old_edge = output["size"]
        edge = params.get("longEdge", old_edge)
        if "longEdge" in params and (type(edge) is not int or not 1 <= edge <= MAX_EDGE):
            raise ValueError("Invalid artwork base long edge")
        scale = edge / 4096
        if previous is not None:
            scale = output.get("elementScale", old_edge / 4096) * edge / old_edge
        output.update(size=edge, elementScale=params.get("elementScale", scale))
        config["region"] = params.get("region", config["region"])
        rotation = params.get("rotation", previous["rotation"] if previous else self.backend.rotation)
        if type(rotation) is not int or rotation not in OUTPUT_ROTATIONS:
            raise ValueError("Invalid artwork rotation")
        if kind not in ("normal", "transit"):
            raise ValueError("Invalid geographic draft kind")

        profile = self._profile(kind, params, previous)
        job, _, _ = self.output.capture(ContextMode(kind), "PNG", config,
                                        frozen_profile=profile, draft_rotation=rotation)
        job["kind"] = kind
        output["elementScale"] = job["elementScale"]
        self._apply_theme(job, params, previous, config["transitChanges"])
        layout = artwork_from_canvas(kind, job["region"], rotation, job["elementScale"], job["output_size"])
        # 固定已解析范围，后续浏览范围变更不影响活动草稿。
        source = config["region"].get("source", "selection") if config["region"] else "city"
        config["region"] = {"bounds": list(job["region"]), "source": source}
        return config, rotation, job, layout

    def _profile(self, kind, params, previous):
        profile = previous["job"]["poi_profile"] if previous else None
        if "poiDensity" not in params:
            return profile
        # macOS 画布编辑器仍会随画布设置提交密度。
        if not self.backend.split_map_symbols:
            raise ValueError("Artwork POI policy is edited in PNG export settings")
        density = params["poiDensity"]
        if not isinstance(density, dict) or set(density) != set(_DENSITY):
            raise ValueError("Invalid artwork POI density")
        if profile is None:
            profile = self.backend.get_poi_profile(policy_target("png", kind))
        return patch_poi_profile(profile.copy(), density)

    def _apply_theme(self, job, params, previous, transit_changes):
        identity = params.get("theme", previous.get("themeId") if previous else None)
        overrides = job["ui"]["style_overrides"]
        if identity is not None:
            if identity not in {choice["id"] for choice in self.backend.theme_choices()}:
                raise ValueError("Unknown editor theme")
            job["style"] = identity
        edited = previous.get("themeData") if previous else None
        transit = job["kind"] == "transit"
        if identity is None and edited is None and "data" not in params and not transit:
            return
        stem = job["style"]
        saved = self.backend.theme_data(stem)
        if "data" in params:
            from .themes import validate_theme_draft
            overrides[stem] = validate_theme_draft(params["data"], saved)
        elif edited is not None:
            overrides[stem] = deepcopy(edited)
        elif identity is not None:
            overrides[stem] = saved
            if not transit:
                return

        # 草稿改过的尺寸覆盖已保存设置，交通草稿的显式选项优先级最高。
        sizes = transport_sizes(overrides[stem], city=not transit)
        baseline = transport_sizes(saved, city=not transit)
        changes = {key: value for key, value in sizes.items() if value != baseline[key]}
        if not transit:
            for key, value in changes.items():
                job["ui"]["map_transport"][key] = value
            return
        scoped = self.backend._view_section(False).get("themes", {}).get(stem, {})
        options = job["opts"]
        options.update({key: scoped.get(key, value) for key, value in baseline.items()})
        options.update(changes)
        options.update(transit_changes)
        job["types"] = list(options["types"])
        if options.get("abstract") or options.get("pure"):
            raise ValueError("Artwork requires a geographic transit job")

    def _density(self, job):
        if not self.backend.split_map_symbols:
            return {}
        return {"poiDensity": {key: job["poi_profile"][key] for key in _DENSITY}}

    def save(self, config, rotation, job):
        kind = job.get("kind", "normal")
        region = config["region"]
        preferences = {**_canvas(config, rotation), **self._density(job),
                       "sourceFile": self.backend.source_file,
                       "region": None if region["source"] == "city" else region}
        if kind == "transit":
            preferences["transitChanges"] = config.get("transitChanges", {})
        if preferences != self.backend.artwork_preferences(kind) or self.backend.artwork_preferences_warning:
            self.backend.save_artwork_preferences(kind, preferences)

    def state(self, draft, artwork_state, warnings):
        if draft is None:
            return {"active": False, "documentEpoch": self.epoch()}
        job, params = draft["job"], draft["params"]
        config = {"kind": job.get("kind", "normal"), "region": deepcopy(params["region"]),
                  **_canvas(params, draft["rotation"]), "poiProfile": deepcopy(job["poi_profile"]),
                  **self._density(job), **draft["layout"].canvas}
        return {"active": True, "documentEpoch": self.epoch(), "warnings": warnings(),
                "revision": draft["revision"], "status": "preparing" if draft["waiting"] else artwork_state.status,
                "config": config}

    def needs_rebuild(self, bundle, required, config):
        style = self.render_theme(config) if config else None
        signatures = preview_source_signatures(self.backend._preview_style(style),
                                               self.backend._preview_source_options(style))
        previous = bundle.manifest.get("sourceSignatures", {})
        return any(previous.get(key) != signatures.get(key) for key in required)

    def render_theme(self, config):
        job = config["job"]
        data = job["ui"]["style_overrides"].get(job["style"])
        if data is None:
            data = self.backend.theme_data(job["style"])
        return resolve(data, job["elementScale"])[0] if is_pixel_theme(data) else data
