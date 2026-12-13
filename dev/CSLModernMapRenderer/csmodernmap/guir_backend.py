"""桌面共享后端，持有当前城市、偏好和后台任务，向宿主发布事件。"""
from __future__ import annotations

import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

from ._paths import (app_support_dir, application_settings_dir, poi_mapping_override_path,
                     resource_dir, user_data_dir, writable_dir)
from .cmm import load_document
from .engine import (appearance, artwork_config, artwork_queue, document as documents, file_export, poi,
                     preview_compile, preview_inputs, render_inputs, samples, selection,
                     settings as preferences, tasks, theme_catalog, transit_data, visibility)
from .engine.appearance import STYLE_FIELD_PATHS, road_level_read, road_level_style_key
from .engine.document import city_info as _extract_city_info
from .engine.render_inputs import PREVIEW_SIZE, resolution_to_pixels as _resolution_to_pixels
from .engine.selection import RANGE_ANCHORS, RANGE_N_MAX, RANGE_N_MIN, range_from_legacy as _range_from_legacy
from .engine.settings import RECENT_MAX
from .engine.theme_catalog import THEME_CHOICES, _LEGACY_THEME_NAMES, _theme_stem_for
from .engine.transit_data import build_line_catalog as _build_transit_line_catalog
from .export import export_png
from .output_profiles import normalize_output_profiles
from .performance import PerformanceRecorder, debug_performance_enabled
from .preview_scene import PreviewSceneServer
from .regions import closeup_region
from .settings_store import load_settings, save_settings, write_atomic, write_settings
from .style import load_style
from .terrain import terrain_ui_state
from .transit import TYPE_REGISTRY

def _open_with_system_viewer(path) -> None:
    """用系统默认查看器打开文件（跨平台）。"""
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif sys.platform.startswith("linux"):
        subprocess.Popen(["xdg-open", str(path)])
    else:
        os.startfile(str(path))

class GuirBackend:
    """一个共享引擎进程对应一个后端实例。"""

    def __init__(self, scheduler, scale: float = 1.0, settings_dir=None, *, persistent=True):
        self.scheduler = scheduler
        self.scale = scale

        # 设置与最近文件
        if persistent:
            self._settings_dir, self._settings_dir_explicit, self._macos_shared_settings = (
                preferences.locations(settings_dir, user_data_dir, app_support_dir))
            self.poi_mapping_override = poi_mapping_override_path(self._settings_dir)
        else:
            from .services.poi.direct_mapping import bundled_path
            self._settings_dir = None
            self.poi_mapping_override = bundled_path()
        self.split_map_symbols = persistent and os.environ.get("CSLMM_SPLIT_MAP_SYMBOLS") == "1"
        self._pending_save = preferences.PendingSave(scheduler)
        self.artwork_preferences_warning = ""
        self._output_dir = str(writable_dir()) if persistent else ""
        self.performance_diagnostics_enabled = debug_performance_enabled()

        documents.set_session(self, None, None, {})
        self.preview_outside_terrain = False

        # 样式状态（主题 / 覆盖 / 字体 / 画质）
        self.theme_stem = "modern"
        self.style_overrides: dict[str, dict] = {}
        self._style_dirty: set[str] = set()
        self.theme_migration_issues: list[str] = []
        self.theme_load_error = ""
        self._preset_updates = None
        self.size = 4096
        self.watermark_text = ""
        self.facility_poi_overrides: dict[str, dict] = {}
        self._map_line_ids = None
        self._transit_line_ids = None
        self._preview_map_transport = True
        self.transit_types = list(TYPE_REGISTRY)
        # 区域筛选仅属于当前城市会话，不持久化跨城市无意义的区划标识。
        self.district_ids: set[int] | None = None
        self.park_ids: set[int] | None = None

        self.layer_visibility = {}

        tasks.initialize(self)
        self._pending_preview = self._suspended_artwork_session = None
        self._callbacks = {}
        self._last_progress_at = 0.0
        self.last_rmp_snapshot = None
        self.last_diagnostics = {}

        self._style_editor_regions: dict = {}

        self._open_thread = None

        # 中央 WebGL Preview Scene。revision 只增不减，编译线程提交前再次
        # 比对会话与 revision，避免旧地图或旧宽度结果覆盖新场景。
        self._preview_revision = 0
        self._preview_build = self._preview_compile_signatures = None
        self._preview_bundle = self._preview_bundle_session = None
        self._preview_compile_thread = None
        self.preview_enabled = True
        self._preview_diagnostics: dict[int, tuple[PerformanceRecorder, Path]] = {}
        self._preview_stale_tasks = 0
        self._preview_server = PreviewSceneServer(
            resource_dir("viewer") / "dist")

        self._load_persisted_state()

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def has_document(self) -> bool:
        return self.document is not None

    document_snapshot = documents.document_snapshot
    _install_document = documents.install_document
    leave_document = documents.leave_document
    cancel_document_open = documents.cancel_document_open

    def open_file(self, path, callbacks=None, *, before_replace=None, on_read_error=None):
        return documents.open_file(self, path, callbacks, loader=load_document,
                                   before_replace=before_replace, on_read_error=on_read_error)

    def request_statistics(self, publish):
        return documents.request_statistics(self, publish, _build_transit_line_catalog)

    def _emit(self, name: str, *args) -> None:
        """把回调调度到主线程执行（跨线程安全）。"""
        cb = self._callbacks or {}
        fn = cb.get(name)
        if fn is None:
            return
        if name == "progress" and args:
            now = time.time()
            pct = args[0]
            if now - self._last_progress_at < 0.05 and pct < 100:
                return
            self._last_progress_at = now

        self.scheduler.call_soon(lambda: fn(*args))

    def _post(self, fn) -> None:
        self.scheduler.call_soon(fn)

    _record_recent = preferences.record_recent
    remove_recent = preferences.remove_recent
    _load_persisted_state = preferences.load_persisted_state
    _save_view_settings = preferences.save_view_settings
    _view_section = preferences.view_section
    _setting = preferences.setting
    _collect_settings_values = preferences.collect_settings_values
    _schedule_settings_save = preferences.schedule_settings_save
    save_settings_now = preferences.save_settings_now
    flush_settings = preferences.flush_settings
    set_setting = preferences.set_setting
    artwork_preferences = artwork_config.artwork_preferences
    save_artwork_preferences = artwork_config.save_artwork_preferences

    def _write_settings(self, values):
        return save_settings(values, self._settings_dir, self._settings["version"])

    def _switch_settings_dir_for_city(self, path):
        preferences.switch_settings_dir_for_city(self, path, app_support_dir)

    def set_language(self, language):
        return preferences.set_language(self, language, application_settings_dir, load_settings, save_settings)

    @property
    def output_dir(self) -> str:
        return str(self._setting("output_dir", self._output_dir))

    @output_dir.setter
    def output_dir(self, path: str) -> None:
        self._output_dir = str(path)
        self.set_setting("output_dir", self._output_dir)

    _load_poi_settings = poi.load_poi_settings
    set_poi_profile = poi.set_poi_profile
    poi_visibility_snapshot = poi.poi_visibility_snapshot
    set_poi_visibility_snapshot = poi.set_poi_visibility_snapshot
    commit_poi_visibility = poi.commit_poi_visibility
    set_poi_category_enabled = poi.set_poi_category_enabled
    poi_type_visible = poi.poi_type_visible
    set_decorative_poi_visibility = poi.set_decorative_poi_visibility
    set_poi_type_visible = poi.set_poi_type_visible
    facility_poi_catalog = poi.facility_poi_catalog
    set_merge_options = poi.set_merge_options
    set_merge_override = poi.set_merge_override

    def poi_profile_warnings(self):
        return self._profiles.warnings()

    def get_poi_profile(self, target):
        return self._profiles.get(target)

    map_symbol_visibility = visibility.map_symbol_visibility
    set_map_symbol_visibility = visibility.set_map_symbol_visibility
    apply_map_symbol_visibility = visibility.apply_map_symbol_visibility
    set_layer_visibility = visibility.set_layer_visibility
    satellite_display_settings = visibility.satellite_display_settings
    apply_satellite_display_settings = visibility.apply_satellite_display_settings
    apply_satellite_recommendations = visibility.apply_satellite_recommendations
    map_layer_visibility = visibility.map_layer_visibility
    set_label_filter = visibility.set_label_filter

    _region_renderable = staticmethod(selection.region_renderable)
    reset_region_selection = selection.reset_region_selection
    set_region_selection = selection.set_region_selection

    def region_catalog(self):
        return selection.region_catalog(self.document)

    set_transit_type_enabled = transit_data.set_transit_type_enabled
    transit_ids_by_type = transit_data.transit_ids_by_type
    _saved_map_transit_options = transit_data.saved_map_transit_options
    map_transit_options = transit_data.map_transit_options
    update_map_transit_options = transit_data.update_map_transit_options
    transit_options = transit_data.transit_options
    update_transit_options = transit_data.update_transit_options

    def set_map_transit_option(self, key, value):
        self.update_map_transit_options({key: value})

    def transit_line_catalog(self, *, color_mode=None, style=None):
        return transit_data.transit_line_catalog(self, _build_transit_line_catalog,
                                                 color_mode=color_mode, style=style)

    poi_mapping_saved = poi.mapping_saved

    @property
    def terrain(self) -> dict:
        """主窗口状态直接读取当前主题，不另外保存一套光照和模式。"""
        return terrain_ui_state(self.current_style_data().get("terrain", {}))

    set_theme = theme_catalog.set_theme
    theme_choices = theme_catalog.theme_choices
    theme_display = theme_catalog.theme_display
    theme_data = theme_catalog.theme_data
    theme_preset_origin = theme_catalog.theme_preset_origin
    theme_reset_defaults = theme_catalog.theme_reset_defaults
    current_style_data = theme_catalog.current_style_data
    imported_theme = theme_catalog.imported_theme
    suggest_theme_name = theme_catalog.suggest_theme_name
    _personal_record = theme_catalog.personal_record
    _style_data_mut = theme_catalog.style_data_mut
    _saved_theme_records = theme_catalog.saved_theme_records
    _save_theme_library = theme_catalog.save_theme_library
    save_personal_theme = theme_catalog.save_personal_theme
    delete_personal_theme = theme_catalog.delete_personal_theme
    commit_current_theme = theme_catalog.commit_current_theme
    _theme_migration_issue = theme_catalog.theme_migration_issue
    pending_preset_update = theme_catalog.pending_preset_update

    def theme_defaults(self, identity=None):
        return theme_catalog.theme_defaults(self, identity, load_style)

    def _backup_theme(self, name, raw):
        theme_catalog.backup_theme(self, name, raw, write_atomic)

    def acknowledge_theme_update(self, apply, identity, revision, source_digest):
        theme_catalog.acknowledge_theme_update(self, apply, identity, revision, source_digest, write_settings)

    apply_style_override = appearance.apply_style_override
    is_view_field = appearance.is_view_field
    apply_view_field = appearance.apply_view_field
    edit_style_field = appearance.edit_style_field
    field_value = appearance.field_value
    theme_default_field_value = appearance.theme_default_field_value

    style_preview_render = samples.style_preview_render
    reset_style_preview_regions = samples.reset_style_preview_regions
    _style_editor_region = samples.style_editor_region

    def pick_random_preview_region(self, *, scene="overall", seed=None,
                                   require_features=False) -> tuple[float, float, float, float] | None:
        """只选择一次局部范围，让 WebGL 和导出共用相同边界。"""
        if self.session is None:
            return None
        return closeup_region(self.session._legacy_view(), scene, rng=random.Random(seed),
                              require_features=require_features)

    def quick_preview(self, callbacks: dict | None = None) -> bool:
        """兼容旧调用名：中央预览现在重新编译完整 Scene。"""
        return self.compile_preview_scene(callbacks)

    def start_preview_server(self) -> str:
        """启动仅监听 loopback 的 Viewer/Scene 同源服务。"""
        return self._preview_server.start()


    def preview_theme(self, style_data: dict | None = None, *, map_symbols=None, profiles=None, visibility=None) -> dict:
        style = self._preview_style(style_data, profiles=profiles, visibility=visibility)
        return self._preview_theme(style, preview_inputs.display_options(self, style), map_symbols)

    _preview_theme = preview_inputs.theme
    _preview_style = preview_inputs.style
    _preview_source_options = preview_inputs.source_options

    invalidate_preview_compile = preview_compile.invalidate
    suspend_preview_compile = _suspend_preview_compile = preview_compile.suspend
    resume_preview_compile = preview_compile.resume
    compile_preview_scene = preview_compile.submit
    _finish_preview_diagnostics = preview_compile.finish_trace
    complete_preview_diagnostics = preview_compile.presented
    discard_preview_diagnostics = preview_compile.discard

    get_output_profile = render_inputs.get_output_profile
    set_output_profile = render_inputs.set_output_profile
    set_size = render_inputs.set_size
    set_rotation = render_inputs.set_rotation
    _apply_rotation = render_inputs.apply_rotation
    set_aa = render_inputs.set_aa
    set_range_n = render_inputs.set_range_n
    set_range_anchor = render_inputs.set_range_anchor
    world_rect = render_inputs.world_rect
    range_tile_grid = render_inputs.range_tile_grid
    has_outside_terrain = render_inputs.has_outside_terrain
    can_preview_outside_terrain = render_inputs.can_preview_outside_terrain
    tile_range_selection = render_inputs.tile_range_selection
    set_tile_range = render_inputs.set_tile_range
    resolved_range = _resolve_range = render_inputs.resolved_range
    _enabled_layers = render_inputs.enabled_layers
    _capture_ui_state = render_inputs.capture_ui_state
    _attach_poi_render_config = render_inputs.attach_poi_render_config
    _base_job = render_inputs.base_job
    _build_job = render_inputs.build_job
    _use_saved_range = render_inputs.use_saved_range
    _build_transit_job = render_inputs.build_transit_job
    capture_png_export_job = render_inputs.capture_png_export_job
    build_png_export_job = render_inputs.build_png_export_job

    render_png_export = file_export.render_png_export
    render_interchanges = file_export.render_interchanges
    export_web = file_export.export_web

    def _submit_image_file_job(self, job, target, callbacks, preview_stop=None):
        return file_export.submit_image(self, job, target, callbacks, preview_stop, export_png)

    local_render_active = property(tasks.local_render_active)
    generate_rmp_in_engine = tasks.generate_rmp_in_engine
    cancel_rmp_generation = tasks.cancel_rmp_generation
    cancel = tasks.cancel
    cancel_export = tasks.cancel_export
    close = tasks.close

    def set_performance_diagnostics(self, enabled: bool) -> None:
        """为后续界面预览启用结构化诊断。"""
        self.performance_diagnostics_enabled = bool(enabled)
        self._schedule_settings_save()

    @staticmethod
    def performance_log_dir() -> Path:
        return writable_dir() / "performance_logs"

    def open_performance_log_dir(self) -> tuple[bool, str]:
        """创建并打开性能日志目录。"""
        target = self.performance_log_dir()
        try:
            target.mkdir(parents=True, exist_ok=True)
            _open_with_system_viewer(target)
            return True, str(target)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    def clear_cache(self):
        """释放当前地图可重建的几何和布局，不删除正在使用的卫星图文件。"""
        if self.session is not None:
            self.session.clear_road_cache()
            cache = self.session.service_cache
            for service in ("water_geometry", "ground_distance",
                            "hillshade", "preview.raster_session"):
                cache.invalidate(service)
            artwork_queue.invalidate_artwork_cache(self.session)
