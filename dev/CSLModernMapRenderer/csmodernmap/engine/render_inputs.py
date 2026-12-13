"""从桌面设置生成普通地图和交通地图的渲染输入。"""
from __future__ import annotations

from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile

from . import selection
from ..export_region import dimensions_from_spans, document_bounds, normalize_bounds, oriented_spans, output_rotation
from ..i18n import tr
from ..layers.registry import layer_directory
from ..map_extent import document_city_bounds, document_tile_grid
from ..output_profiles import (
    OUTPUT_PROFILE_SETTING_KEY, OUTPUT_PROFILE_TARGETS, OUTPUT_SIZE_MAX, OUTPUT_SIZE_MIN,
    update_output_profile, validate_output_profile,
)
from ..poi_profiles import canonical_profile_target, profile_side
from ..terrain import terrain_ui_state

PREVIEW_SIZE = 1024
_LEGACY_SIZES = {"4k": 3840, "8k": 7680, "16k": 16384, "32k": 32768}


def resolution_to_pixels(val: str) -> int:
    """兼容旧下拉项中的括号、分隔点和 K 单位。"""
    text = (val or "").strip().lower()
    if "(" in text and ")" in text:
        try:
            return int(text[text.index("(") + 1:text.index(")")])
        except ValueError:
            pass
    if text in _LEGACY_SIZES:
        return _LEGACY_SIZES[text]
    try:
        if "·" in text:
            pixels = int(text.rsplit("·", 1)[1])
        elif text.endswith("k"):
            pixels = int(float(text[:-1]) * 1024)
        else:
            pixels = int(text)
    except ValueError:
        return PREVIEW_SIZE
    return max(OUTPUT_SIZE_MIN, min(OUTPUT_SIZE_MAX, pixels))


def get_output_profile(self, target: str) -> dict:
    if target not in OUTPUT_PROFILE_TARGETS:
        raise ValueError(f"unknown output profile target: {target!r}")
    return self._settings["values"][OUTPUT_PROFILE_SETTING_KEY][target].copy()


def set_output_profile(self, target: str, profile) -> dict:
    previous = self.get_output_profile(target)
    updated = update_output_profile(previous, profile, target)
    if updated == previous and updated["rotation"] == self.rotation:
        return updated
    self._settings["values"][OUTPUT_PROFILE_SETTING_KEY][target] = updated
    if updated["rotation"] != self.rotation:
        self._apply_rotation(updated["rotation"])
    self._schedule_settings_save()
    return updated.copy()


def _set_output_value(backend, name, value, persist):
    if getattr(backend, name) != value:
        setattr(backend, name, value)
        if persist:
            backend._schedule_settings_save()


def set_size(self, value, persist: bool = True) -> None:
    pixels = resolution_to_pixels(str(value))
    if pixels:
        _set_output_value(self, "size", pixels, persist)


def set_rotation(self, value, persist: bool = True) -> None:
    try:
        rotation = output_rotation(int(str(value).strip().rstrip("°")))
    except (TypeError, ValueError) as exc:
        if persist:
            raise ValueError("rotation must be 0/90/180/270") from exc
        return
    if rotation == self.rotation:
        return
    self._apply_rotation(rotation)
    if persist:
        self._schedule_settings_save()


def apply_rotation(self, rotation: int) -> None:
    self.rotation = rotation
    values = self._settings["values"]
    values["rotation_var"] = f"{rotation}°"
    for target in OUTPUT_PROFILE_TARGETS:
        values[OUTPUT_PROFILE_SETTING_KEY][target]["rotation"] = rotation


def set_aa(self, enabled: bool) -> None:
    self.aa = bool(enabled)
    self._schedule_settings_save()


def set_range_n(self, value, persist: bool = True) -> None:
    try:
        n = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(tr("gui.error.range_n_number")) from exc
    if not selection.RANGE_N_MIN <= n <= selection.RANGE_N_MAX:
        raise ValueError(tr("gui.error.range_n_range", min=selection.RANGE_N_MIN, max=selection.RANGE_N_MAX))
    _set_output_value(self, "range_n", n, persist)


def set_range_anchor(self, value, persist: bool = True) -> None:
    anchor = str(value or "").strip().casefold()
    if anchor not in selection.RANGE_ANCHORS:
        raise ValueError(f"unknown range anchor: {value!r}")
    _set_output_value(self, "range_anchor", anchor, persist)


def world_rect(self) -> tuple[float, float, float, float]:
    return document_bounds(self.document)


def range_tile_grid(self):
    return document_tile_grid(self.document)


def has_outside_terrain(self) -> bool:
    grid = self.range_tile_grid()
    if grid is None or grid.game != "cs2":
        return False
    terrain = self.document.terrain
    return min(terrain.cols, terrain.rows) * terrain.cell > grid.tile_m * grid.grid * 1.01


def can_preview_outside_terrain(self) -> bool:
    return self.has_outside_terrain() and self.document.terrain.height.values is not None


def tile_range_selection(self) -> dict | None:
    grid = self.range_tile_grid()
    if grid is None:
        return None
    return selection.tile_selection(self.tile_ranges, grid, self.world_rect())


def set_tile_range(self, tiles: int, anchor: str, persist: bool = True, *, bounds=None) -> None:
    grid = self.range_tile_grid()
    record = selection.tile_record(grid, self.world_rect(), tiles, anchor, bounds)
    if self.tile_ranges.get(grid.game) == record:
        return
    self.tile_ranges[grid.game] = record
    if persist:
        self._schedule_settings_save()


def resolved_range(self) -> tuple:
    return selection.resolve_range(self.document, self.world_rect(), self.range_tile_grid(),
                                   self.tile_range_selection(), self.range_n, self.range_anchor)


def visible_layers(visibility):
    # POI 文字和图标分别受通道控制，图层始终参与渲染。
    return [item.settings_key for item in layer_directory()
            if item.settings_key == "poi" or visibility.get(item.settings_key)]


def enabled_layers(self) -> list[str]:
    return visible_layers(self.layer_visibility)


_SWITCHES = (
    "accurate_intersections", "poi_names", "poi_game_names", "road_game_names", "transport_names",
    "poi_player_names", "poi_important_names", "poi_building", "poi_transit", "merge_enabled",
    "same_facility_merge", "facility_hierarchy_enabled", "building_merge_enabled", "transit_merge_enabled",
    "road_names", "road_player_names", "district_names",
)


def capture_ui_state(self) -> dict:
    style = self.current_style_data()
    ui = {name: bool(getattr(self, name)) for name in _SWITCHES}
    ui.update(
        style_overrides={self.theme_stem: style},
        rotation=self.rotation,
        terrain=terrain_ui_state(style.get("terrain", {})),
        text_enabled=bool(self.layer_visibility.get("label", False)),
        poi_hidden_categories=sorted(self.poi_hidden_categories),
        show_decorative_pois=self.show_decorative_pois,
        poi_density=self.poi_density,
        merge_distance=float(self.merge_distance),
        merge_overrides=deepcopy(self.merge_overrides),
        facility_poi_overrides=dict(self.facility_poi_overrides),
        facility_child_min_zoom=float(self.facility_child_min_zoom),
        block_gap_m=float(self.block_gap_m),
        hub_core_m=float(self.hub_core_m),
        transit_types=list(self.transit_types),
        map_transport=self.map_transit_options(render=True, style=style),
        transit_line_ids=deepcopy(self._map_line_ids),
        district_ids=None if self.district_ids is None else sorted(self.district_ids),
        park_ids=None if self.park_ids is None else sorted(self.park_ids),
        road_asset_names=False,
        watermark_text=(self.watermark_text or "").strip() or None,
        poi_mapping_override=str(self.poi_mapping_override),
    )
    if self.split_map_symbols:
        ui["park_names"] = self.map_symbol_visibility()["poi_text"]
    return ui


def attach_poi_render_config(self, job: dict, target: str, profile=None, visibility_snapshot=None,
                             *, map_symbols=False) -> dict:
    profile = self.get_poi_profile(target) if profile is None else deepcopy(profile)
    view = canonical_profile_target(target)
    render_target = "preview" if profile_side(target) == "preview" else view + "_png"
    visibility = self.poi_visibility_snapshot() if visibility_snapshot is None else visibility_snapshot.copy()
    if map_symbols or target in {"normal", "normal_png"}:
        job["ui"]["poi_text_only"] = self.apply_map_symbol_visibility(visibility)
    job["ui"]["poi_profile"] = {**profile, "target": render_target, "view": view}
    job["ui"]["poi_visibility_snapshot"] = visibility
    return profile


def base_job(self, size: int) -> dict:
    return {"file": self.source_file, "style": self.theme_stem, "layers": self._enabled_layers(),
            "size": int(size), "sel_size": self.size, "ui": self._capture_ui_state()}


def build_job(self, size: int) -> dict:
    return {**self._base_job(size), "aa": bool(self.aa), "job_kind": "normal"}


def build_transit_job(self, opts=None) -> dict:
    job = self._base_job(self.size)
    if opts:
        stations = self._view_section(False)["stations"]
        options = {"merge_enabled": stations["merge"], "merge_range": stations["merge_range"], **opts}
    else:
        options = self.transit_options(style=job["ui"]["style_overrides"][job["style"]])
    job.update(kind="transit", types=list(options.get("types") or []), opts=options,
               aa=2 if self._settings["values"][OUTPUT_PROFILE_SETTING_KEY]["transit_png"]["aa"] else 1,
               watermark_text=job["ui"]["watermark_text"])
    return job


def use_saved_range(self, job):
    job["region"], _, job["region_policy"] = self._resolve_range()


def _set_region(backend, job, region, full_city_default):
    if region is not None:
        job.update(region=region.bounds, region_source=region.source, region_policy=None, auto_size=False)
    elif full_city_default:
        job.update(region=document_city_bounds(backend.document), region_source="city", region_policy=None)
    else:
        backend._use_saved_range(job)
    if job["region"] is not None:
        spans = oriented_spans(job["region"], job["ui"]["rotation"])
        job["output_size"] = dimensions_from_spans(spans, job["size"])


def _attach_satellite(backend, job):
    from ..satellite_filter import image_key, satellite_image
    from ..satellite_image import ensure_satellite

    def original():
        directory = tempfile.TemporaryDirectory(prefix="cmm-satellite-")
        Path(directory.name, "satellite.png").write_bytes(ensure_satellite(backend.document))
        return directory

    directory = backend.session.service_cache.get_or_compute("satellite.export", {}, original)
    job["satellite_composite_path"] = str(Path(directory.name, "satellite.png"))
    style = job["ui"]["style_overrides"][job["style"]]
    key = image_key(style)
    if key == ("original", 0, "original"):
        return
    name = hashlib.sha256(repr(key).encode()).hexdigest()[:16] + ".png"
    path = Path(directory.name, name)
    if not path.exists():
        path.write_bytes(satellite_image(backend.document, style))
    job.update(satellite_filtered_path=str(path), satellite_filter_key=key)


def capture_png_export_job(self, context, region=None, *, output_profile=None, **options) -> dict:
    """直接调用时先解析外部传入的选区和输出配置。"""
    context = getattr(context, "value", context)
    if context == "metro":
        raise ValueError("请从 RMP 工程编辑器导出已编辑工程")
    target = "transit_png" if context == "transit" else "normal_png"
    profile = (self.get_output_profile(target) if output_profile is None
               else validate_output_profile(output_profile, target))
    if region is not None:
        from ..ui_contracts import RenderRegion
        region = RenderRegion(normalize_bounds(region, self.world_rect()), getattr(region, "source", "map"))
    return self.build_png_export_job(target, region, profile, **options)


def build_png_export_job(self, profile_target, region, profile, *, transit_options=None,
                         poi_profile=None, poi_visibility_snapshot=None, poi_profile_target=None,
                         full_city_default=False, include_satellite=True) -> dict:
    transit = profile_target == "transit_png"
    size = profile["size"]
    job = (self._build_transit_job(transit_options) if transit
           else self._build_job(size))
    job.update(size=size, sel_size=size, elementScale=profile["elementScale"],
               aa=(2 if profile["aa"] else 1) if transit else profile["aa"])
    ui = job["ui"]
    ui.update(rotation=profile["rotation"], elementScale=profile["elementScale"])
    _set_region(self, job, region, full_city_default)

    target = profile_target if poi_profile_target is None else poi_profile_target
    job["poi_profile"] = self._attach_poi_render_config(
        job, target, profile=poi_profile, visibility_snapshot=poi_visibility_snapshot, map_symbols=not transit)
    if not transit and not ui["text_enabled"]:
        visibility = ui["poi_visibility_snapshot"]
        visibility["icons"] = dict.fromkeys(visibility["icons"], False)
    if not transit and include_satellite and self.layer_visibility.get("satellite"):
        _attach_satellite(self, job)
    return deepcopy(job)
