"""交通视图、线路选择与制图草稿的设置命令。"""
from copy import deepcopy

from .transit_data import line_types_by_id
from ..i18n import tr
from ..ribbon_schema import TRANSIT_TYPES
from ..transit import normalize_type
from ..transit_ui_schema import option_schema, validate_option
from ..view_settings import default_view_settings, view_options


def reset_metro_options(options):
    defaults = view_options(default_view_settings()["metro"], True)
    for key in ("merge_enabled", "merge_range", "spacing", "schematic_water",
                "water_smoothing", "facilities_enabled", "schematic_options"):
        options[key] = defaults[key]


def _context(context, draft):
    if context not in ("map", "transit", "metro") or (draft and context != "transit"):
        raise ValueError("Invalid transit settings context")
    return "draft" if draft else context


def _view(params, *, include_draft=True, type_toggle=False, draft_first=False):
    context = params.get("context")
    if isinstance(context, str):
        return _context(context, include_draft and params.get("draft"))

    # 旧宿主以布尔标记选视图，类型开关缺省指向地图，线路和选项写入优先草稿。
    if draft_first and params.get("draft"):
        return "draft"
    if params.get("metro"):
        return "metro"
    if include_draft and params.get("draft"):
        return "draft"
    if type_toggle:
        return "transit" if context else "map"
    return "map" if params.get("map") else "transit"


def _type_key(value):
    key = normalize_type(value) if isinstance(value, str) else None
    if not key:
        raise ValueError(f"unknown transit type: {value}")
    return key


def _option(options, edit):
    key, value = edit["key"], edit["value"]
    if edit.get("child") is not None:
        value = {**options[key], edit["child"]: value}
    return validate_option(options, key, value)


class Transit:
    def __init__(self, backend, draft, snapshot, epoch):
        self.backend = backend
        self.draft = draft
        self.snapshot = snapshot
        self.epoch = epoch

    def commands(self):
        return {
            "getTransitSchema": lambda p: option_schema(self._read(_view(p, include_draft=False))),
            "getTransitLines": self.lines,
            "setTransitLines": self.set_lines,
            "setTransitType": self.set_type,
            "setTransitOption": self.set_option,
            "setTransitSettings": self.settings,
            "resetMetroGenerationOptions": self.reset_metro,
            "saveDraftTransitOptions": self.save_draft,
        }

    def snapshot_fields(self, style):
        draft = self.draft()
        editing = draft is not None and draft.get("job", {}).get("kind") == "transit"
        views = {
            "map": self.backend.map_transit_options(render=True, style=style),
            "transit": self.draft_options() if editing else self.backend.transit_options(style=style),
            "metro": self._read("metro"),
        }
        lines = self.backend.transit_ids_by_type()
        selection = {key: self._summary(lines, opts) for key, opts in views.items()}
        return {
            "transitTypes": [{"key": key, "label": tr(label)} for key, label in TRANSIT_TYPES],
            "mapTransitOptions": views["map"],
            "transitDraftChanged": bool(editing and draft["params"].get("transitChanges")),
            "transitOptions": views["transit"], "metroOptions": views["metro"],
            "lineSelection": selection,
        }

    @staticmethod
    def _summary(lines, options):
        types = set(options["types"])
        ids = options.get("line_ids")
        selected = None if ids is None else set(ids)
        total = count = 0
        kinds = set()
        for kind, members in lines.items():
            if kind not in types:
                continue
            total += len(members)
            matches = len(members) if selected is None else sum(line_id in selected for line_id in members)
            if matches:
                count += matches
                kinds.add(kind)
        return {"selected": count, "total": total,
                "types": [kind for kind, _ in TRANSIT_TYPES if kind in kinds]}

    def _active_draft(self):
        draft = self.draft()
        if draft is None or draft["job"].get("kind") != "transit":
            raise RuntimeError("No public transit draft is active")
        return draft

    def draft_options(self):
        return deepcopy(self._active_draft()["job"]["opts"])

    def _read(self, view):
        if view == "draft":
            return self.draft_options()
        if view == "map":
            return self.backend.map_transit_options()
        return self.backend.transit_options(view == "metro")

    def _write(self, view, changes, options=None):
        if view == "map":
            self.backend.update_map_transit_options(changes)
        elif view == "draft":
            draft = self._active_draft()
            current = draft["job"]["opts"]
            edits = {k: deepcopy(v) for k, v in changes.items() if current.get(k) != v}
            if not edits:
                return
            pending = {**draft["params"].get("transitChanges", {}), **edits}
            prefs = self.backend.artwork_preferences("transit")
            prefs.update(sourceFile=self.backend.source_file, transitChanges=pending)
            self.backend.save_artwork_preferences("transit", prefs)
            draft["params"]["transitChanges"] = pending
            current.update(edits)
        else:
            if options is None:
                options = self._read(view)
            self.backend.update_transit_options(view == "metro", {**options, **changes}, current=options)

    def save_draft(self, params):
        draft = self._active_draft()
        changes = draft["params"].get("transitChanges")
        if changes:
            theme = draft.get("themeId")
            options = self.backend.transit_options(theme=theme)
            self.backend.update_transit_options(False, {**options, **changes}, theme=theme, current=options)
            changes.clear()
            prefs = self.backend.artwork_preferences("transit")
            prefs["transitChanges"] = {}
            self.backend.save_artwork_preferences("transit", prefs)
        return {"saved": True}

    def lines(self, params):
        view = _view(params)
        options = self._read(view)
        style = None
        if view == "draft":
            job = self.draft()["job"]
            style = job["ui"]["style_overrides"][job["style"]]
        lines = self.backend.transit_line_catalog(color_mode=options.get("line_color_mode"), style=style)
        return {"lines": lines, "documentEpoch": self.epoch(), "lineIds": options.get("line_ids")}

    def _line_ids(self, values, metro):
        if values is None:
            return None
        if not isinstance(values, list):
            raise ValueError("lineIds must be an array or null")
        ids = {int(value) for value in values}
        if metro and not ids:
            raise ValueError(tr("ui.winui_engine.dispatch.9c2202a4e4"))
        if ids and not ids <= line_types_by_id(self.backend.document).keys():
            raise ValueError("unknown transit line id")
        return sorted(ids)

    def set_lines(self, params):
        view = _view(params, draft_first=True)
        metro = view == "metro" or (view == "draft" and bool(params.get("metro")))
        ids = self._line_ids(params.get("lineIds"), metro)
        self._write(view, {"line_ids": ids})
        return {"lineIds": ids}

    def set_type(self, params):
        key, enabled = _type_key(params["key"]), bool(params["enabled"])
        view = _view(params, type_toggle=True)
        if view == "map":
            self.backend.set_transit_type_enabled(key, enabled)
            return {"types": list(self.backend.transit_types)}
        options = self._read(view)
        selected = set(options["types"])
        (selected.add if enabled else selected.discard)(key)
        changes = {"types": [name for name, _ in TRANSIT_TYPES if name in selected]}
        self._write(view, changes, options)
        return changes

    def set_option(self, params):
        view = _view(params, draft_first=True)
        options = self._read(view)
        self._write(view, {params["key"]: _option(options, params)}, options)
        return {"options": self._read(view)}

    def settings(self, params):
        view = _context(params["context"], params.get("draft"))
        current = self._read(view)
        # 每次编辑都替换整个字段，嵌套选项由 _option 合并。
        options = current.copy()
        changes, warnings = {}, []
        for edit in params["edits"]:
            key = edit["key"]
            try:
                if key == "reset" and view == "metro":
                    reset_metro_options(options)
                    continue
                if key == "types":
                    values = edit["value"]
                    if not isinstance(values, list):
                        raise ValueError("Unknown transit type selection")
                    selected = {_type_key(item) for item in values}
                    value = [name for name, _ in TRANSIT_TYPES if name in selected]
                elif key == "line_ids":
                    value = self._line_ids(edit["value"], view == "metro")
                else:
                    value = _option(options, edit)
            except (ValueError, TypeError, KeyError, OverflowError) as error:
                label = (tr("gui.sidebar.transit_types_title") if key == "types" else
                         tr("gui.transit.line_select_title") if key == "line_ids" else
                         option_schema(current).get(key, {}).get("label", key))
                warnings.append({"key": key, "label": label, "reason": str(error)})
                continue
            options[key] = value
            changes[key] = value
        if view == "metro":
            changes = options
        self._write(view, changes, current)
        return {**self.snapshot(), "contextWriteWarnings": warnings}

    def reset_metro(self, params):
        options = self._read("metro")
        reset_metro_options(options)
        self.backend.update_transit_options(True, options)
        return {"options": self._read("metro")}
