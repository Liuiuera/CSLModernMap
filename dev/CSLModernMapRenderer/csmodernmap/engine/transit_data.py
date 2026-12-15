"""线路目录及地图、交通和地铁视图的偏好。"""
from collections import defaultdict
import copy
import math
import time

from ..i18n import tr
from ..ribbon_schema import FIELDS
from ..transit import TYPE_REGISTRY, normalize_type, type_def
from ..transit_ui_schema import STYLE_FIELDS
from ..view_settings import apply_view_options, default_view_settings, view_options


def build_line_catalog(session, progress=None, check_cancel=None) -> list[dict]:
    """按完整线路几何计算长度，保留可取消的后台进度。"""
    from ..services.transit.geometry import resolve_route_geometry
    from ..services.transit.native import cs2_document, source_transports
    from ..transit import line_display_color

    if check_cancel:
        check_cancel()
    if progress:
        progress(0, tr("gui.progress.convert_data"))
    mapdata = session._legacy_view()
    document = cs2_document(mapdata)
    lines = source_transports(document) if document is not None else (getattr(mapdata, "transports", ()) or ())
    total = len(lines)
    last_report = time.monotonic()

    def report_lines(done):
        if progress:
            progress(50 + 50 * done / total if total else 100,
                     tr("gui.progress.transit_catalog", done=done, total=total))

    if check_cancel:
        check_cancel()
    report_lines(0)
    geometry_cache = {}
    result = []
    for index, source_line in enumerate(lines):
        if check_cancel:
            check_cancel()
        now = time.monotonic()
        if now - last_report >= 0.3:
            report_lines(index)
            last_report = now
        type_key = normalize_type(getattr(source_line, "type", ""))
        if type_key not in TYPE_REGISTRY:
            continue
        geometry = resolve_route_geometry(
            mapdata, source_line, type_key, cache=geometry_cache)
        parts = geometry.parts or (geometry.points,)
        length_m = sum(
            math.hypot(float(right.x) - float(left.x),
                       float(right.z) - float(left.z))
            for points in parts
            for left, right in zip(points, points[1:])
        )
        rgb = line_display_color(source_line)
        color = ("#%02X%02X%02X" % tuple(rgb)) if rgb else "#8A8F99"
        stop_ids = {int(stop.node_id)
                    for stop in (getattr(source_line, "stops", ()) or ())}
        line_id = int(source_line.id)
        result.append({
            "id": line_id,
            "type": type_key,
            "name": (str(getattr(source_line, "name", "") or "").strip()
                     or f"{type_key} {line_id}"),
            "color": color,
            "stops": len(stop_ids),
            "length_m": float(length_m),
        })
    order = {key: index for index, key in enumerate(TYPE_REGISTRY)}
    result.sort(key=lambda item: (
        order.get(item["type"], len(order)),
        item["name"].casefold(), item["id"]))
    if check_cancel:
        check_cancel()
    if total:
        report_lines(total)
    return result


def supported_lines(document):
    for line in getattr(document, "transit_lines", ()):
        kind = normalize_type(str(line.kind))
        if kind in TYPE_REGISTRY:
            yield line, kind


def transit_ids_by_type(backend):
    """同一快照的三种选择共享分组，保留重复 ID 和原始行数。"""
    groups = defaultdict(list)
    for line, kind in supported_lines(backend.document):
        groups[kind].append(line.id)
    return groups


def transit_line_catalog(backend, build, *, color_mode=None, style=None):
    """几何统计按文档缓存，显示颜色按视图重算。"""
    if backend.document is None or backend.session is None:
        return []
    if backend._transit_line_catalog_cache is None:
        backend._transit_line_catalog_cache = build(backend.session)
    rows = [dict(item) for item in backend._transit_line_catalog_cache]
    if color_mode is not None:
        from ..services.transit.color import type_color, view_line_colors
        colors = view_line_colors(backend.document.transit_lines, color_mode)
        types = (style or backend.current_style_data())["transports"]["types"]
        for row in rows:
            kind = row["type"]
            row["color"] = colors.get(row["id"]) or type_color(types.get(kind, {}), type_def(kind).style)
    return rows


def transport_sizes(data, city=False):
    from ..transit_label_styles import badge_layout_options

    transport = data.get("transports", {})
    label = transport.get("label", {})
    station = transport.get("station", {})
    badge = badge_layout_options(transport.get("transit_view", {}))
    return dict(line_width=transport.get("width", 3),
                station_diameter=station.get("diameter", 8),
                station_name_size=station.get("names", {}).get("size", 12),
                line_label_size=label.get("size", 12) if city else badge["size"],
                line_label_interval=label.get("repeat_interval", 800) if city else badge["repeat_interval"],
                facility_icon_size=data.get("poi_icons", {}).get("transit", {}).get("icon_size",
                    data.get("poi_icons", {}).get("icon_size", 24)))


def map_options(style, saved, types, line_ids, names, icons, symbols, poi_names=True):
    options = view_options(default_view_settings()["transit"], False)
    for key in ("transit_mask", "base_water", "base_road", "base_district", "ordinary_pois"):
        del options[key]
    transport = style.get("transports", {})
    station = transport.get("station", {})
    placement = "station" if station.get("names", {}).get("enabled") else "icon" if names else "hidden"
    options.update(transport_sizes(style, city=True))
    options.update(line_label_enabled=transport.get("label", {}).get("enabled", True),
                   stations=station.get("enabled", FIELDS["transport.stations"].default),
                   station_name_placement=placement,
                   facilities_enabled=icons)
    options.update(copy.deepcopy(saved))
    options.update(types=list(types), line_ids=copy.deepcopy(line_ids))
    if symbols is not None:
        if not symbols["poi_text"]:
            options["station_name_placement"] = "hidden"
        if not symbols["poi"] or not icons:
            options["facilities_enabled"] = False
        if options["station_name_placement"] == "icon" and not poi_names:
            options["station_name_placement"] = "hidden"
    return options


def saved_map_transit_options(backend):
    saved = backend._view_settings.get("map_transport", {})
    return {**saved.get("options", {}), **saved.get("themes", {}).get(backend.theme_stem, {})}


def map_transit_options(backend, *, render=False, style=None):
    if style is None:
        style = backend.current_style_data()
    return map_options(style, backend._saved_map_transit_options(),
                       backend.transit_types, backend._map_line_ids, backend.transport_names,
                       backend._settings["values"]["poi_visibility"]["icons"]["transit"],
                       backend.map_symbol_visibility() if render else None,
                       backend._settings["values"]["poi_visibility"]["names"]["transit"] if backend.split_map_symbols else True)


def set_transit_type_enabled(backend, type_key, enabled):
    if type_key not in TYPE_REGISTRY:
        return False
    selected = set(backend.transit_types)
    (selected.add if enabled else selected.discard)(type_key)
    backend.transit_types = [key for key in TYPE_REGISTRY if key in selected]
    backend._schedule_settings_save()
    return True


def update_map_transit_options(backend, changes):
    section = backend._view_settings.setdefault("map_transport", {})
    # 地图的线路选择只属于当前文档，类型开关随通用设置保存。
    for key, value in changes.items():
        if key == "types":
            backend.transit_types = list(value)
            backend._schedule_settings_save()
        elif key == "line_ids":
            backend._map_line_ids = value
        elif key in STYLE_FIELDS:
            section.setdefault("themes", {}).setdefault(backend.theme_stem, {})[key] = copy.deepcopy(value)
        else:
            section.setdefault("options", {})[key] = copy.deepcopy(value)
    if changes.keys() - {"types", "line_ids"}:
        backend._save_view_settings()


def _saved_ids(values):
    # 旧的地铁视图可能把编号写成浮点数或字符串。
    if not isinstance(values, list):
        return []
    ids = []
    for value in values:
        try:
            ids.append(int(float(str(value))))
        except (TypeError, ValueError, OverflowError):
            continue
    return ids


def options_for_view(section, *, metro, theme=None, style=None, line_ids=None):
    options = view_options(section, metro)
    options["types"] = [kind for kind in options["types"] if kind in TYPE_REGISTRY]
    if metro:
        saved = options.pop("line_ids", None)
        if saved is not None:
            options["line_ids"] = _saved_ids(saved)
    else:
        if line_ids is not None:
            options["line_ids"] = list(line_ids)
        options.update(transport_sizes(style))
        options.update(section.get("themes", {}).get(theme, {}))
    return options


def transit_options(backend, metro=False, *, theme=None, style=None):
    section = backend._view_section(metro)
    if metro:
        return options_for_view(section, metro=True)
    theme = theme or backend.theme_stem
    if style is None:
        style = backend.current_style_data() if theme == backend.theme_stem else backend.theme_data(theme)
    return options_for_view(section, metro=False, theme=theme, style=style, line_ids=backend._transit_line_ids)


def update_transit_options(backend, metro, opts, *, theme=None):
    section = backend._view_section(metro)
    if not metro:
        theme = theme or backend.theme_stem
        current = backend.transit_options(theme=theme)
        sizes = {key: opts[key] for key in STYLE_FIELDS if key in opts and opts[key] != current[key]}
        if sizes:
            section.setdefault("themes", {}).setdefault(theme, {}).update(sizes)
        if "line_ids" in opts:
            backend._transit_line_ids = copy.deepcopy(opts["line_ids"])
    mode = "metro" if metro else "transit"
    backend._view_settings[mode] = apply_view_options(section, opts, metro)
    backend._save_view_settings()
