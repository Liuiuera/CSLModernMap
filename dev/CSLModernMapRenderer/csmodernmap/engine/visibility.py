"""图层、卫星影像会话及文字图标编辑。"""
import math
import re

from copy import deepcopy

from ..fonts import FontPicker
from ..i18n import tr
from ..map_extent import document_game
from ..poi_profiles import (
    POI_GROUPS, default_poi_profile, default_poi_visibility,
    normalize_poi_visibility_snapshot, policy_target, validate_poi_profile,
)
from ..ribbon_schema import FIELDS, LABEL_KINDS
from ..transit_ui_schema import option_schema, validate_option
from ..view_settings import default_view_settings, view_options
from .poi import current_visibility
from .transit_data import transport_sizes


TEXT_ICON_FIELDS = (
    "label.roads", "label.districts", "road.game_names", "poi.game_names",
    "transport.stations", "transport.station_names", "poi.set", "poi.size", "poi.font",
    "poi.name_size", "poi.name_stroke", "poi.name_stroke_width",
) + tuple(f"label.{attr}.{kind}" for kind in ("road", "district")
          for attr in ("font", "size", "color", "stroke_width", "stroke_color"))
EXTENDED_TEXT_ICON_FIELDS = tuple(dict.fromkeys((*TEXT_ICON_FIELDS, *(
    f"label.{attr}.{kind}" for kind in LABEL_KINDS
    for attr in ("font", "size", "color", "outline", "stroke_width", "stroke_color")))))
_TRANSIT_FIELDS = tuple(key for key in TEXT_ICON_FIELDS if key.startswith("poi."))
_STATION_OPTIONS = ("stations", "facilities_enabled", "station_name_placement", "station_name_size")
_CHILDREN = {
    "transit_icon_text": ("names", "transit"),
    "road_text": ("field", "label.roads"),
    "district_text": ("field", "label.districts"),
    "area_icon": ("icons", "area"),
    "area_icon_text": ("names", "area"),
    "transit_icon": ("icons", "transit"),
    "facility_icon": ("icons", "facility"),
    "facility_icon_text": ("names", "facility"),
    "ordinary_icon": ("icons", "ordinary"),
    "ordinary_icon_text": ("names", "ordinary"),
}


_SYMBOL_CHANNELS = {"poi_text": "names", "poi": "icons"}


def _editor_visibility(target, values, current):
    # 公交图只编辑设施和普通地点。重置和保存旧草稿时都保留普通地图专属开关。
    if target == "transit":
        for channel, groups in current.items():
            for group in ("transit", "area"):
                values[channel][group] = groups[group]
    return values


def map_symbol_visibility(backend):
    saved = backend._setting("map_symbol_visibility", {}) if backend.split_map_symbols else {}
    if not isinstance(saved, dict):
        saved = {}
    return {key: saved.get(key) is not False for key in _SYMBOL_CHANNELS}


def set_map_symbol_visibility(backend, changes):
    current = backend.map_symbol_visibility()
    updated = {**current, **changes}
    if current != updated:
        backend._settings["values"]["map_symbol_visibility"] = updated
        backend._schedule_settings_save()


def apply_map_symbol_visibility(backend, visibility):
    switches = backend.map_symbol_visibility()
    text_only = switches["poi_text"] and not switches["poi"] and backend.layer_visibility["label"]
    if not switches["poi_text"]:
        visibility["names"] = dict.fromkeys(visibility["names"], False)
    if not switches["poi"] and not text_only:
        visibility["icons"] = dict.fromkeys(visibility["icons"], False)
    return text_only


def map_layer_visibility(backend):
    layers = backend.layer_visibility.copy()
    if backend.has_document and document_game(backend.document) != "cs1":
        layers.pop("natural_landscape", None)
    # 关闭总开关只影响显示，不改变各个类别的选择。
    layers["poi"] = layers["label"] and backend.map_symbol_visibility()["poi"] and any(
        backend._settings["values"]["poi_visibility"]["icons"].values())
    return layers


def set_layer_visibility(backend, key, enabled):
    if key not in backend.layer_visibility or backend.layer_visibility[key] == bool(enabled):
        return
    if key == "satellite" and enabled:
        from ..satellite_image import ensure_satellite
        ensure_satellite(backend.document, progress=lambda pct, msg: backend._emit("progress", pct, msg))
    backend.layer_visibility[key] = bool(enabled)
    if key != "satellite":
        backend._schedule_settings_save()


def satellite_display_settings(backend):
    # 影像按会话切换，POI 总开关由图标类别推导。
    settings = {k: v for k, v in backend.layer_visibility.items() if k not in ("satellite", "poi")}
    icons = backend._settings["values"]["poi_visibility"]["icons"]
    settings.update({f"icon.{key}": value for key, value in icons.items()})
    if backend.split_map_symbols:
        settings.update({f"symbol.{key}": value for key, value in backend.map_symbol_visibility().items()})
    settings["theme"] = backend.theme_stem
    return settings


def apply_satellite_display_settings(backend, settings):
    if "theme" in settings and not backend.set_theme(settings["theme"]):
        raise ValueError(f"Unknown theme: {settings['theme']}")
    icons = {key.removeprefix("icon."): value for key, value in settings.items() if key.startswith("icon.")}
    if icons:
        visibility = backend.poi_visibility_snapshot()
        visibility["icons"].update(icons)
        backend.set_poi_visibility_snapshot(visibility)
    switches = {key.removeprefix("symbol."): value for key, value in settings.items() if key.startswith("symbol.")}
    if switches:
        backend.set_map_symbol_visibility(switches)
    for key in settings.keys() & backend.layer_visibility.keys():
        backend.set_layer_visibility(key, settings[key])


def apply_satellite_recommendations(backend, eligible=None):
    from ..satellite_image import COVERING_LAYERS, ensure_satellite
    if backend.document is None or backend.document._satellite_info is None:
        raise ValueError(tr("gui.satellite.unavailable"))
    ensure_satellite(backend.document)
    if eligible is None:
        eligible = backend.satellite_display_settings()
    recommended = dict.fromkeys(COVERING_LAYERS, False)
    recommended.update(road=True, label=True, theme="satellite")
    recommended.update({key: True for key in eligible if key.startswith(("icon.", "symbol."))})
    changes = {key: value for key, value in recommended.items() if key in eligible and value != eligible[key]}
    backend.apply_satellite_display_settings(changes)
    backend.layer_visibility["satellite"] = True
    return changes


class _SatelliteSession:
    def __init__(self, settings):
        self.before = settings
        self.expected = settings.copy()

    def observe(self, current):
        # 手动改过的项即使调回推荐值也不再自动恢复。
        self.expected = {k: v for k, v in self.expected.items() if current[k] == v}

    def restore_values(self):
        return {k: self.before[k] for k, v in self.expected.items() if self.before[k] != v}


def _valid_field(key, value, split):
    field = FIELDS[key]
    if field.kind == "toggle":
        return isinstance(value, bool)
    if field.kind == "number":
        scalable = key.startswith(("label.size.", "label.stroke_width.")) or key in {"poi.size", "poi.name_size"}
        if split and scalable and isinstance(value, dict):
            if not value or not value.keys() <= {"fixed", "scaled"}:
                return False
            parts = value.values()
        else:
            parts = (value,)
        return (all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in parts)
                and field.low <= sum(parts) <= field.high)
    if field.kind == "color":
        return isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", value)
    if field.kind == "font":
        return isinstance(value, str) and 0 < len(value) <= 256
    return value in field.choices


class Visibility:
    def __init__(self, backend, snapshot, progress, export_busy):
        self.backend = backend
        self.snapshot = snapshot
        self.progress = progress
        self.export_busy = export_busy
        self.session = None

    def commands(self):
        return {
            "setLayerVisibility": self.set_layer,
            "applySatelliteRecommendations": self.recommend,
            "setLabelChild": self.set_child,
            "getTextIconSettings": self.get_text_icons,
            "setTextIconSettings": self.set_text_icons,
        }

    def observe(self):
        if self.session is not None:
            self.session.observe(self.backend.satellite_display_settings())

    def _check_texture(self, style, limit):
        from ..satellite_filter import expected_size, satellite_image
        document = self.backend.document
        if document is None or document._satellite_info is None:
            raise ValueError(tr("gui.satellite.unavailable"))
        if limit is not None and (type(limit) is not int or limit <= 0):
            raise ValueError("Invalid texture size limit")
        if limit is not None and (edge := max(expected_size(document, style))) > limit:
            raise ValueError(tr("satellite_texture_limit", size=edge, limit=limit))
        satellite_image(document, style, progress=self.progress)

    def recommend(self, params):
        backend = self.backend
        remember = self.session is not None or params.get("rememberSatelliteSettings") is True
        if remember and self.export_busy():
            raise RuntimeError("An export is in progress")
        session = self.session or _SatelliteSession(backend.satellite_display_settings())
        theme = "satellite" if "theme" in session.expected else backend.theme_stem
        self._check_texture(backend.theme_data(theme), params.get("maxTextureSize"))
        session.expected.update(backend.apply_satellite_recommendations(session.expected))
        if remember:
            self.session = session
        return {"snapshot": self.snapshot(), "mapLayers": backend.map_layer_visibility()}

    def _enter(self, params):
        backend = self.backend
        self._check_texture(backend.current_style_data(), params.get("maxTextureSize"))
        remember = params.get("rememberSatelliteSettings") is True
        session = _SatelliteSession(backend.satellite_display_settings()) if remember else None
        backend.set_layer_visibility("satellite", True)
        if session and session.before["terrain"]:
            backend.set_layer_visibility("terrain", False)
            session.expected["terrain"] = False
        self.session = session

    def _exit(self, restore, theme):
        if restore is not None and not isinstance(restore, bool):
            raise ValueError("restoreSatellite must be a boolean or null")
        if theme is not None and not isinstance(theme, str):
            raise ValueError("exitTheme must be a theme name or null")
        changes = self.session.restore_values() if self.session else {}
        if theme is not None:
            changes.pop("theme", None)
        if changes and restore is None:
            return False
        settings = changes if restore else {}
        if theme is not None:
            settings["theme"] = theme
        self.backend.apply_satellite_display_settings(settings)
        self.backend.set_layer_visibility("satellite", False)
        self.session = None
        return True

    def set_layer(self, params):
        backend = self.backend
        key = str(params["key"])
        if key not in backend.layer_visibility or (
            key == "natural_landscape" and document_game(backend.document) != "cs1"
        ):
            raise ValueError(f"unknown layer: {key}")
        enabled = bool(params["enabled"])
        if key == "satellite":
            if enabled and not backend.layer_visibility[key]:
                self._enter(params)
            elif not enabled and not self._exit(params.get("restoreSatellite"), params.get("exitTheme")):
                return {"needsSatelliteExitChoice": True}
        elif key != "poi":
            if key == "terrain" and enabled and backend.layer_visibility["satellite"]:
                raise ValueError("Terrain visibility is locked while satellite imagery is visible")
            backend.set_layer_visibility(key, enabled)
        visibility = current_visibility(backend)
        if key == "poi":
            visibility["icons"] = dict.fromkeys(POI_GROUPS, enabled)
            visibility = backend.set_poi_visibility_snapshot(visibility)
        return {**self._layers(visibility), "mapLayers": backend.map_layer_visibility()}

    def _layers(self, visibility):
        layers = {**self.backend.layer_visibility, "poi": any(visibility["icons"].values())}
        if document_game(self.backend.document) != "cs1":
            layers.pop("natural_landscape", None)
        return {"layers": layers, "poiVisibility": visibility}

    def snapshot_fields(self, fields):
        backend = self.backend
        visibility = current_visibility(backend)
        result = {
            **self._layers(visibility), "showDecorativePois": backend.show_decorative_pois,
            "labelChildren": self.label_children(fields, visibility),
        }
        if backend.split_map_symbols:
            result["mapSymbolVisibility"] = backend.map_symbol_visibility()
            display = deepcopy(visibility)
            display["textOnly"] = backend.apply_map_symbol_visibility(display)
            result["mapPoiDisplay"] = display
        return result

    @staticmethod
    def label_children(fields, poi_visibility):
        return {key: bool(fields[target] if channel == "field" else poi_visibility[channel][target])
                for key, (channel, target) in _CHILDREN.items()}

    def set_child(self, params):
        backend = self.backend
        key = str(params["key"])
        if backend.split_map_symbols and key in backend.map_symbol_visibility():
            enabled = params["enabled"]
            if type(enabled) is not bool:
                raise ValueError("Map symbol visibility must be a boolean")
            backend.set_map_symbol_visibility({key: enabled})
        else:
            if key not in _CHILDREN:
                raise ValueError(f"unknown label child: {key}")
            channel, target = _CHILDREN[key]
            enabled = bool(params["enabled"])
            if channel == "field":
                backend.apply_style_override(target, enabled)
            else:
                visibility = current_visibility(backend)
                visibility[channel][target] = enabled
                backend.set_poi_visibility_snapshot(visibility)
        return {"enabled": enabled, "poiVisible": backend.map_layer_visibility()["poi"]}

    def _fields(self, target):
        if target == "normal":
            return EXTENDED_TEXT_ICON_FIELDS if self.backend.split_map_symbols else TEXT_ICON_FIELDS
        if target == "transit":
            return _TRANSIT_FIELDS
        raise ValueError(f"Unknown text/icon target: {target}")

    def get_text_icons(self, params):
        backend = self.backend
        target = params["target"]
        fields = self._fields(target)
        defaults = backend.theme_reset_defaults()
        style = backend.current_style_data()
        picker = FontPicker()
        visibility = backend.poi_visibility_snapshot()
        model = {
            "theme": backend.theme_stem,
            "fields": picker.fields({k: backend.field_value(k, FIELDS[k].default, style_data=style) for k in fields}),
            "defaults": picker.fields({k: backend.theme_default_field_value(k, FIELDS[k].default, style_data=defaults)
                                       for k in fields}),
            "visibility": visibility,
            "visibilityDefaults": _editor_visibility(target, default_poi_visibility(), visibility),
        }
        if backend.split_map_symbols:
            profile = policy_target("preview", target)
            model["profile"] = backend.get_poi_profile(profile)
            model["profileDefaults"] = default_poi_profile(profile)
        if target == "normal":
            if backend.split_map_symbols:
                model["mapSymbolVisibility"] = backend.map_symbol_visibility()
            else:
                model["enabled"] = bool(backend.layer_visibility["label"])
        else:
            current = backend.transit_options(False, style=style)
            options = {k: current[k] for k in _STATION_OPTIONS}
            projected = {**transport_sizes(defaults), **view_options(default_view_settings()["transit"], False)}
            model["options"] = options
            model["optionDefaults"] = {k: projected[k] for k in _STATION_OPTIONS}
            # WinUI 仅站名字号使用动态表单，其余三项由原生控件直接处理。
            model["optionSchema"] = option_schema(options if backend.split_map_symbols else {
                "station_name_size": options["station_name_size"]})
        return model

    def set_text_icons(self, params):
        backend = self.backend
        if params.get("theme") != backend.theme_stem:
            raise ValueError(tr("ui.winui_engine.dispatch.7ddd21b8bf"))
        target = params["target"]
        allowed_fields = self._fields(target)
        visibility = normalize_poi_visibility_snapshot(params["visibility"])
        if "enabled" in params and (
            target != "normal" or backend.split_map_symbols or not isinstance(params["enabled"], bool)
        ):
            raise ValueError(tr("ui.winui_engine.dispatch.96b57316e5"))
        fields = params["fields"]
        if not isinstance(fields, dict) or not fields.keys() <= set(allowed_fields):
            raise ValueError(tr("ui.winui_engine.dispatch.c9a482b2c3"))
        for key, value in fields.items():
            if not _valid_field(key, value, backend.split_map_symbols):
                raise ValueError(tr("ui.winui_engine.dispatch.f7297a7ae6", p0=FIELDS[key].label))
        options = params.get("options", {})
        if not isinstance(options, dict) or not options.keys() <= set(_STATION_OPTIONS if target == "transit" else ()):
            raise ValueError(tr("ui.winui_engine.dispatch.dd98f132f7"))
        if options:
            current = backend.transit_options(False)
            for key, value in options.items():
                validate_option(current, key, value)
        symbols = params.get("mapSymbolVisibility", {})
        if not isinstance(symbols, dict) or any(
            target != "normal" or not backend.split_map_symbols
            or k not in backend.map_symbol_visibility() or type(v) is not bool for k, v in symbols.items()
        ):
            raise ValueError("Invalid map symbol visibility")
        if "profile" in params:
            if not backend.split_map_symbols:
                raise ValueError("Unexpected text/icon profile")
            profile = policy_target("preview", target)
            checked_profile = validate_poi_profile(params["profile"], profile)

        # 整份草稿通过校验后再写主题和视图。
        data = backend.current_style_data()
        for key, value in fields.items():
            if not backend.is_view_field(key):
                backend.edit_style_field(data, key, value)
        backend.commit_current_theme(data)
        for key, value in fields.items():
            if backend.is_view_field(key):
                backend.apply_view_field(key, value)
        if "profile" in params:
            backend.set_poi_profile(profile, checked_profile)
        backend.commit_poi_visibility(_editor_visibility(target, visibility, backend.poi_visibility_snapshot()))
        if "enabled" in params:
            backend.set_layer_visibility("label", params["enabled"])
        if symbols:
            backend.set_map_symbol_visibility(symbols)
        if options:
            backend.update_transit_options(False, options)
        return {"applied": True}
